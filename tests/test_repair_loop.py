import json
import subprocess
from pathlib import Path

from dvl.models import CommandResult
from dvl.state_machine import StateMachine
from dvl.tools.build_log import preserve_build_log
from tests.fakes import argv_has
from tests.test_cli_and_pipeline import _copy_fixture, _happy_runner

TYPE_MISMATCH = (
    "e: file:///app/src/main/java/com/example/app/MainActivity.kt:18:21 "
    "Argument type mismatch: actual type is 'Int', but 'Dp' was expected.\n"
)

REPAIR_CLI_NAMES = ("cursor-agent", "claude", "codex")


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


def _broken_l2_project(tmp_path: Path):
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


def _argv_text(argv) -> str:
    if isinstance(argv, (list, tuple)):
        return " ".join(str(part) for part in argv)
    return str(argv)


def test_preserve_build_log_keeps_compiler_error_before_long_tail():
    log = TYPE_MISMATCH + ("stack frame line\n" * 3000)
    assert len(log) > 20000
    kept = preserve_build_log(log)
    assert "Argument type mismatch" in kept
    assert "Dp" in kept


def test_l2_writes_brief_for_current_agent_and_does_not_spawn(tmp_path: Path, monkeypatch):
    project, activity, runner = _broken_l2_project(tmp_path)
    broken = activity.read_text(encoding="utf-8")
    launched: list[str] = []
    original_run = subprocess.run
    original_popen = subprocess.Popen

    def tracking_run(*args, **kwargs):
        argv = args[0] if args else kwargs.get("args")
        launched.append(_argv_text(argv))
        return original_run(*args, **kwargs)

    class TrackingPopen(original_popen):
        def __init__(self, args, *rest, **kwargs):
            launched.append(_argv_text(args))
            super().__init__(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "run", tracking_run)
    monkeypatch.setattr(subprocess, "Popen", TrackingPopen)

    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    verdict = machine.run(level="L2", resume=False, mode="online")
    assert verdict["status"] == "FAIL"
    assert activity.read_text(encoding="utf-8") == broken
    assert verdict["repair"]["spawned"] is False
    assert verdict["repair"]["host_agent"] is True
    assert verdict["repair"]["pending"]
    assert not verdict["repair"]["fixed"]
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    brief = (project / ".dvl/dvl-state/repair_brief.md").read_text(encoding="utf-8")
    assert "Argument type mismatch" in report or "Argument type mismatch" in brief
    assert "MainActivity.kt" in brief
    assert "当前对话" in brief
    assert "一次只修一个问题" in brief
    assert "每个问题最多尝试 3 次" in brief
    assert "dvl verify" in brief
    assert "dvl gate" in brief
    assert "### 已修复" in report
    assert "### 未修复" in report
    assert "### 高风险修复" in report
    joined = "\n".join(launched).lower()
    for name in REPAIR_CLI_NAMES:
        assert name not in joined
    assert "dvl_repair_agent" not in joined
    assert not any(part.strip() == "agent" for line in launched for part in line.split())


def test_host_agent_fix_then_reverify_marks_fixed(tmp_path: Path):
    project, activity, runner = _broken_l2_project(tmp_path)
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    first = machine.run(level="L2", resume=False, mode="online")
    assert first["status"] == "FAIL"
    assert first["repair"]["pending"]
    text = activity.read_text(encoding="utf-8")
    activity.write_text(text + "\n// dvl-height-fixed\n", encoding="utf-8")
    verdict = machine.run(level="L2", resume=False, mode="online")
    assert verdict["status"] == "PASS"
    assert verdict["repair"]["fixed"]
    assert not verdict["repair"]["unfixed"]
    assert verdict["repair"]["high_risk_happened"] is False
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "### 已修复" in report
    assert "### 未修复" in report
    assert "### 高风险修复" in report


def test_problem_still_failing_after_three_tries_is_unfixed(tmp_path: Path):
    project, activity, runner = _broken_l2_project(tmp_path)
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    first = machine.run(level="L2", resume=False, mode="online")
    assert first["status"] == "FAIL"
    assert first["repair"]["pending"]
    assert not first["repair"]["unfixed"]
    verdict = first
    for _ in range(3):
        verdict = machine.run(level="L2", resume=False, mode="online")
    assert verdict["status"] == "FAIL"
    assert verdict["repair"]["unfixed"]
    assert not verdict["repair"]["fixed"]
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "### 未修复" in report
    assert "仍未清除" in report
    saved = json.loads((project / ".dvl/dvl-state/l2_l3_repair.json").read_text(encoding="utf-8"))
    assert len(saved["unfixed"]) == 1
    assert saved["unfixed"][0]["attempts"] == 3
    assert saved["spawned"] is False


def test_high_risk_repair_is_called_out(tmp_path: Path):
    project, activity, runner = _broken_l2_project(tmp_path)
    manifest = project / "app/src/main/AndroidManifest.xml"
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    first = machine.run(level="L3", resume=False, mode="online")
    assert first["status"] == "FAIL"
    text = activity.read_text(encoding="utf-8")
    activity.write_text(text + "\n// dvl-height-fixed\n", encoding="utf-8")
    manifest_text = manifest.read_text(encoding="utf-8")
    manifest.write_text(
        manifest_text.replace(
            "<application",
            '<uses-permission android:name="android.permission.CAMERA" />\n    <application',
        ),
        encoding="utf-8",
    )
    verdict = machine.run(level="L3", resume=False, mode="online")
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "### 高风险修复" in report
    assert "发生过高风险修复: 是" in report
    assert verdict["repair"]["high_risk_happened"] is True
    assert any(item.get("kind") == "manifest_permission" for group in verdict["repair"]["high_risk"] for item in group["items"])


def test_offline_mode_does_not_repair(tmp_path: Path):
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
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    verdict = machine.run(level="L2", resume=False, mode="offline")
    assert activity.read_text(encoding="utf-8") == broken
    assert verdict["status"] == "FAIL"
    assert "repair" not in verdict or not verdict.get("repair")
    assert not (project / ".dvl/dvl-state/repair_brief.md").exists()
    assert not (project / ".dvl/dvl-state/l2_l3_repair.json").exists()


def test_l1_does_not_repair(tmp_path: Path):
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
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="online")
    assert activity.read_text(encoding="utf-8") == broken
    assert verdict["status"] == "FAIL"
    assert "repair" not in verdict or not verdict.get("repair")
    assert not (project / ".dvl/dvl-state/repair_brief.md").exists()
