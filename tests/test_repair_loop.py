import json
from pathlib import Path

from dvl.agents.repair_agent import resolve_current_model
from dvl.agents.repair_login import build_login_prompt, looks_like_login_required
from dvl.models import CommandResult
from dvl.state_machine import StateMachine
from dvl.tools.build_log import preserve_build_log
from tests.fakes import argv_has
from tests.test_cli_and_pipeline import _copy_fixture, _happy_runner

TYPE_MISMATCH = (
    "e: file:///app/src/main/java/com/example/app/MainActivity.kt:18:21 "
    "Argument type mismatch: actual type is 'Int', but 'Dp' was expected.\n"
)


def _online_gradle(project: Path, activity: Path, fail_until_fixed: bool, calls: dict):
    def gradle(argv):
        calls["n"] += 1
        merged = project / "app/build/intermediates/merged_manifest/debug/AndroidManifest.xml"
        merged.parent.mkdir(parents=True, exist_ok=True)
        source = project / "app/src/main/AndroidManifest.xml"
        if source.is_file():
            merged.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        text = activity.read_text(encoding="utf-8")
        if fail_until_fixed and "dvl-height-fixed" not in text:
            noise = ("Exception in thread daemon\n" * 2000)
            return CommandResult(argv=argv, returncode=1, stdout=TYPE_MISMATCH, stderr=noise)
        stdout = "BUILD SUCCESSFUL\n"
        if any("UnitTest" in str(part) for part in argv):
            stdout = "BUILD SUCCESSFUL\n3 tests completed, 0 failed\n"
        return CommandResult(argv=argv, returncode=0, stdout=stdout, stderr="")

    return gradle


def _mark_broken(activity: Path) -> None:
    text = activity.read_text(encoding="utf-8")
    activity.write_text(text + "\n// dvl-broken-height\n", encoding="utf-8")


def test_resolve_current_model_never_hardcodes_another_model(monkeypatch):
    monkeypatch.delenv("DVL_AGENT_MODEL", raising=False)
    monkeypatch.delenv("CURSOR_MODEL", raising=False)
    info = resolve_current_model(None, env={})
    assert info["model"] is None
    assert info["source"] == "inherit"
    info = resolve_current_model(None, env={"DVL_AGENT_MODEL": "grok-4.7"})
    assert info["model"] == "grok-4.7"
    info = resolve_current_model("host-current", env={"DVL_AGENT_MODEL": "other"})
    assert info["model"] == "host-current"


def test_preserve_build_log_keeps_compiler_error_before_long_tail():
    log = TYPE_MISMATCH + ("stack frame line\n" * 3000)
    assert len(log) > 20000
    kept = preserve_build_log(log)
    assert "Argument type mismatch" in kept
    assert "Dp" in kept


def test_one_problem_fixed_within_three_tries(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    activity = project / "app/src/main/java/com/example/app/MainActivity.kt"
    _mark_broken(activity)
    apk_dir = project / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew", "assembleDebug"])]
    calls = {"n": 0}
    runner.on(argv_has("gradlew"), _online_gradle(project, activity, True, calls))
    attempts = {"n": 0}

    def repair(request):
        attempts["n"] += 1
        errors = " ".join(request.get("compiler_errors") or [])
        log_path = Path(request["build_log_path"])
        log_text = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
        assert "Argument type mismatch" in errors or "Argument type mismatch" in log_text
        assert request.get("model") == "host-model"
        if attempts["n"] >= 2:
            text = activity.read_text(encoding="utf-8")
            activity.write_text(text + "\n// dvl-height-fixed\n", encoding="utf-8")
        return {
            "spawned": True,
            "ok": True,
            "model": request.get("model"),
            "model_source": request.get("model_source"),
        }

    machine = StateMachine(
        project,
        runner=runner,
        sleeper=lambda _s: None,
        repair_agent=repair,
        agent_model="host-model",
    )
    verdict = machine.run(level="L2", resume=False, mode="online")
    assert attempts["n"] == 2
    assert attempts["n"] <= 3
    assert "dvl-height-fixed" in activity.read_text(encoding="utf-8")
    assert verdict["status"] == "PASS"
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "### 已修复" in report
    assert "### 未修复" in report
    assert "### 高风险修复" in report
    assert verdict["repair"]["fixed"]
    assert not verdict["repair"]["unfixed"]
    assert verdict["repair"]["high_risk_happened"] is False


def test_problem_still_failing_after_three_tries_is_unfixed(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    activity = project / "app/src/main/java/com/example/app/MainActivity.kt"
    _mark_broken(activity)
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew", "assembleDebug"])]
    calls = {"n": 0}
    runner.on(argv_has("gradlew"), _online_gradle(project, activity, True, calls))
    attempts = {"n": 0}

    def repair(request):
        attempts["n"] += 1
        return {"spawned": True, "ok": False, "reason": "still broken", "model": request.get("model")}

    machine = StateMachine(
        project,
        runner=runner,
        sleeper=lambda _s: None,
        repair_agent=repair,
        agent_model="host-model",
    )
    verdict = machine.run(level="L2", resume=False, mode="online")
    assert attempts["n"] == 3
    assert verdict["status"] == "FAIL"
    assert verdict["repair"]["unfixed"]
    assert not verdict["repair"]["fixed"]
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "### 未修复" in report
    assert "仍未清除" in report
    saved = json.loads((project / ".dvl/dvl-state/l2_l3_repair.json").read_text(encoding="utf-8"))
    assert len(saved["unfixed"]) == 1
    assert saved["unfixed"][0]["attempts"] == 3


def test_high_risk_repair_is_called_out(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    activity = project / "app/src/main/java/com/example/app/MainActivity.kt"
    manifest = project / "app/src/main/AndroidManifest.xml"
    _mark_broken(activity)
    apk_dir = project / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew", "assembleDebug"])]
    calls = {"n": 0}
    runner.on(argv_has("gradlew"), _online_gradle(project, activity, True, calls))

    def repair(request):
        text = activity.read_text(encoding="utf-8")
        activity.write_text(text + "\n// dvl-height-fixed\n", encoding="utf-8")
        manifest_text = manifest.read_text(encoding="utf-8")
        if "CAMERA" not in manifest_text:
            manifest.write_text(
                manifest_text.replace(
                    "<application",
                    '<uses-permission android:name="android.permission.CAMERA" />\n    <application',
                ),
                encoding="utf-8",
            )
        return {"spawned": True, "ok": True, "model": request.get("model")}

    machine = StateMachine(
        project,
        runner=runner,
        sleeper=lambda _s: None,
        repair_agent=repair,
        agent_model="host-model",
    )
    verdict = machine.run(level="L3", resume=False, mode="online")
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "### 高风险修复" in report
    assert "发生过高风险修复: 是" in report
    assert verdict["repair"]["high_risk_happened"] is True
    assert any(item.get("kind") == "manifest_permission" for group in verdict["repair"]["high_risk"] for item in group["items"])


def test_offline_mode_does_not_spawn_repair(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    activity = project / "app/src/main/java/com/example/app/MainActivity.kt"
    before = activity.read_text(encoding="utf-8")
    _mark_broken(activity)
    broken = activity.read_text(encoding="utf-8")
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew"])]
    runner.on(
        argv_has("gradlew"),
        lambda argv: CommandResult(argv=argv, returncode=1, stderr=TYPE_MISMATCH),
    )
    spawned = {"n": 0}

    def repair(request):
        spawned["n"] += 1
        activity.write_text(before, encoding="utf-8")
        return {"spawned": True, "ok": True}

    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None, repair_agent=repair)
    verdict = machine.run(level="L2", resume=False, mode="offline")
    assert spawned["n"] == 0
    assert activity.read_text(encoding="utf-8") == broken
    assert verdict["status"] == "FAIL"
    assert "repair" not in verdict or not verdict.get("repair")


def test_l1_does_not_spawn_repair(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    activity = project / "app/src/main/java/com/example/app/MainActivity.kt"
    _mark_broken(activity)
    broken = activity.read_text(encoding="utf-8")
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew"])]
    runner.on(
        argv_has("gradlew"),
        lambda argv: CommandResult(argv=argv, returncode=1, stderr=TYPE_MISMATCH),
    )
    spawned = {"n": 0}

    def repair(request):
        spawned["n"] += 1
        return {"spawned": True, "ok": True}

    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None, repair_agent=repair)
    verdict = machine.run(level="L1", resume=False, mode="online")
    assert spawned["n"] == 0
    assert activity.read_text(encoding="utf-8") == broken
    assert verdict["status"] == "FAIL"


def test_login_required_message_is_detected():
    assert looks_like_login_required("Error: not logged in. Run `agent login` first.")
    assert looks_like_login_required("", "required `agent login` first")
    prompt = build_login_prompt(cli="agent", interactive=True, rerun_required=False)
    assert "agent login" in prompt
    assert "cancel" in prompt
    noninteractive = build_login_prompt(cli="cursor-agent", interactive=False, rerun_required=False)
    assert "不是交互终端" in noninteractive
    assert "agent login" in noninteractive


def _login_project(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    activity = project / "app/src/main/java/com/example/app/MainActivity.kt"
    _mark_broken(activity)
    apk_dir = project / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew", "assembleDebug"])]
    calls = {"n": 0}
    runner.on(argv_has("gradlew"), _online_gradle(project, activity, True, calls))
    return project, activity, runner


def test_not_logged_in_shows_prompt_and_does_not_mark_repairs_done(tmp_path: Path):
    project, activity, runner = _login_project(tmp_path)
    prompts = []

    def repair(request):
        return {
            "spawned": False,
            "ok": False,
            "login_required": True,
            "cli": "agent",
            "reason": "修复 Agent 尚未登录",
            "model": request.get("model"),
        }

    def wait_login(ctx):
        prompts.append(ctx.get("prompt") or "")
        return {"ok": False, "cancelled": False, "prompt": ctx.get("prompt"), "interactive": False}

    machine = StateMachine(
        project,
        runner=runner,
        sleeper=lambda _s: None,
        repair_agent=repair,
        agent_model="host-model",
        login_wait_fn=wait_login,
    )
    verdict = machine.run(level="L2", resume=False, mode="online")
    assert prompts
    assert "agent login" in prompts[0]
    assert "dvl-height-fixed" not in activity.read_text(encoding="utf-8")
    assert not verdict["repair"]["fixed"]
    assert verdict["repair"]["started"] is False
    assert verdict["repair"]["login"]["required"] is True
    assert verdict["repair"]["login"]["completed"] is False
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "修复未开始，因为登录没有完成" in report
    assert "问题没有被修复" in report
    assert "已修复" in report


def test_repair_continues_after_login(tmp_path: Path):
    project, activity, runner = _login_project(tmp_path)
    state = {"logged_in": False, "repairs": 0}

    def repair(request):
        if not state["logged_in"]:
            return {
                "spawned": False,
                "ok": False,
                "login_required": True,
                "cli": "agent",
                "reason": "修复 Agent 尚未登录",
                "model": request.get("model"),
            }
        state["repairs"] += 1
        text = activity.read_text(encoding="utf-8")
        activity.write_text(text + "\n// dvl-height-fixed\n", encoding="utf-8")
        return {"spawned": True, "ok": True, "model": request.get("model")}

    def wait_login(ctx):
        assert "agent login" in (ctx.get("prompt") or "")
        state["logged_in"] = True
        return {"ok": True, "cancelled": False, "prompt": ctx.get("prompt"), "interactive": True}

    machine = StateMachine(
        project,
        runner=runner,
        sleeper=lambda _s: None,
        repair_agent=repair,
        agent_model="host-model",
        login_wait_fn=wait_login,
    )
    verdict = machine.run(level="L2", resume=False, mode="online")
    assert state["logged_in"] is True
    assert state["repairs"] >= 1
    assert "dvl-height-fixed" in activity.read_text(encoding="utf-8")
    assert verdict["status"] == "PASS"
    assert verdict["repair"]["fixed"]
    assert verdict["repair"]["login"]["completed"] is True
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "登录已完成，已继续原来的修复循环" in report


def test_cancel_login_records_login_unfinished(tmp_path: Path):
    project, activity, runner = _login_project(tmp_path)

    def repair(request):
        return {
            "spawned": False,
            "ok": False,
            "login_required": True,
            "cli": "agent",
            "reason": "修复 Agent 尚未登录",
            "model": request.get("model"),
        }

    def wait_login(ctx):
        return {"ok": False, "cancelled": True, "prompt": ctx.get("prompt"), "interactive": True}

    machine = StateMachine(
        project,
        runner=runner,
        sleeper=lambda _s: None,
        repair_agent=repair,
        agent_model="host-model",
        login_wait_fn=wait_login,
    )
    verdict = machine.run(level="L3", resume=False, mode="online")
    assert "dvl-height-fixed" not in activity.read_text(encoding="utf-8")
    assert not verdict["repair"]["fixed"]
    assert verdict["repair"]["login"]["cancelled"] is True
    assert verdict["repair"]["login"]["completed"] is False
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "修复未开始，因为登录没有完成" in report
    assert "用户取消了登录" in report
    saved = json.loads((project / ".dvl/dvl-state/l2_l3_repair.json").read_text(encoding="utf-8"))
    assert saved["login"]["cancelled"] is True
    assert saved["started"] is False
