import json
import subprocess
from pathlib import Path

from dvl.install import install_dvl
from dvl.models import CommandResult
from dvl.state_machine import StateMachine
from dvl.tools.fix_advice import enrich_verdict, extract_gradle_errors
from dvl.tools.report_tool import render_markdown
from dvl.update import update_dvl
from tests.fakes import argv_has
from tests.test_cli_and_pipeline import _copy_fixture, _happy_runner
from tests.test_offline_online import _clean_project


GRADLE_FAIL_LOG = """
> Task :app:compileDebugKotlin FAILED
e: file:///tmp/app/src/main/java/com/example/app/MainActivity.kt:18:21 Unresolved reference: UserRepo
FAILURE: Build failed with an exception.
* What went wrong:
Execution failed for task ':app:compileDebugKotlin'.
"""


def test_extract_gradle_errors_keeps_real_lines():
    lines = extract_gradle_errors(GRADLE_FAIL_LOG)
    assert any("Unresolved reference: UserRepo" in line for line in lines)
    assert any("compileDebugKotlin" in line for line in lines)


def test_no_diff_build_failure_report_includes_log_and_fix_fields(tmp_path: Path):
    project = _clean_project(tmp_path)
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew"])]
    runner.on(
        argv_has("gradlew"),
        lambda argv: CommandResult(argv=argv, returncode=1, stdout="", stderr=GRADLE_FAIL_LOG),
    )
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="offline")
    assert verdict["status"] == "FAIL"
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "Unresolved reference: UserRepo" in report
    assert "修复方案:" in report
    assert "修复方法:" in report
    assert "修复路径:" in report
    assert "MainActivity.kt:18" in report
    check = verdict["checks"][0]
    assert check["fix_plan"]
    assert check["fix_method"]
    assert check["fix_path"]


def test_compile_failure_with_diff_quotes_build_log(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew"])]
    runner.on(
        argv_has("gradlew"),
        lambda argv: CommandResult(argv=argv, returncode=1, stderr=GRADLE_FAIL_LOG),
    )
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="offline")
    assert verdict["status"] == "FAIL"
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "Unresolved reference: UserRepo" in report
    assert "修复路径:" in report


def test_crash_and_ui_failures_get_fix_fields(tmp_path: Path):
    state = tmp_path / "state"
    (state / "05_runtime_evidence").mkdir(parents=True)
    (state / "03_build_evidence.json").write_text(json.dumps({"success": True, "log": "BUILD SUCCESSFUL"}), encoding="utf-8")
    (state / "04_device_context.json").write_text(json.dumps({"ok": True, "serial": "emulator-5554"}), encoding="utf-8")
    (state / "05_runtime_evidence" / "summary.json").write_text(
        json.dumps(
            {
                "crash": True,
                "anr": False,
                "logcat": "FATAL EXCEPTION: main\nProcess: com.example.app, PID: 12\njava.lang.NullPointerException",
                "ui_ok": True,
                "ui_nodes": [],
                "screenshot_ok": True,
            }
        ),
        encoding="utf-8",
    )
    verdict = {
        "status": "FAIL",
        "repro_command": "adb shell am start",
        "checks": [
            {
                "id": "runtime",
                "requirement": "冷启动无崩溃",
                "evidence_type": ["logcat"],
                "result": "FAIL",
                "reason": "logcat 出现 FATAL/Crash",
            },
            {
                "id": "ui",
                "requirement": "目标控件可见",
                "evidence_type": ["ui_tree"],
                "result": "FAIL",
                "reason": "UI 树中找不到目标控件 tv_title",
            },
        ],
    }
    enriched = enrich_verdict(verdict, state)
    report = render_markdown(enriched, state)
    assert "FATAL EXCEPTION" in report
    assert "修复方案:" in report
    assert "修复方法:" in report
    assert "修复路径:" in report
    assert "uidump.xml" in report


def test_online_rule_failure_report_has_fix_path(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    apk_dir = project / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    activity = project / "app/src/main/java/com/example/app/MainActivity.kt"
    activity.write_text(
        activity.read_text(encoding="utf-8").replace("R.id.tv_title", "R.id.does_not_exist"),
        encoding="utf-8",
    )
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="online")
    assert verdict["status"] == "FAIL"
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "does_not_exist" in report or "不存在的资源 id" in report
    assert "修复方案:" in report
    assert "MainActivity.kt" in report


def test_pass_report_stays_short(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    apk_dir = project / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="offline")
    assert verdict["status"] == "PASS"
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "修复方案:" not in report


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_update_uses_recorded_local_clone(tmp_path: Path):
    remote = tmp_path / "remote.git"
    source = tmp_path / "clone"
    home = tmp_path / "home"
    home.mkdir()
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
    seed = tmp_path / "seed"
    seed.mkdir()
    (seed / "dvl").mkdir()
    (seed / "dvl" / "cli.py").write_text("# stub\n", encoding="utf-8")
    (seed / "pyproject.toml").write_text("[project]\nname='droidverify-loop'\nversion='0.1.1'\n", encoding="utf-8")
    (seed / "README.md").write_text("seed\n", encoding="utf-8")
    _git(seed, "init")
    _git(seed, "config", "user.email", "dvl@example.com")
    _git(seed, "config", "user.name", "dvl")
    _git(seed, "add", ".")
    _git(seed, "commit", "-m", "seed")
    _git(seed, "branch", "-M", "main")
    _git(seed, "remote", "add", "origin", str(remote))
    _git(seed, "push", "-u", "origin", "main")
    subprocess.run(["git", "clone", "--branch", "main", str(remote), str(source)], check=True, capture_output=True)

    (seed / "README.md").write_text("updated\n", encoding="utf-8")
    _git(seed, "add", "README.md")
    _git(seed, "commit", "-m", "update")
    _git(seed, "push", "origin", "main")

    install_dvl(source=source, home=home, skip_pip=True, offline_only=True)
    result = update_dvl(home=home, skip_pip=True)
    assert result["ok"] is True
    assert "本地源" in result["how"]
    assert (source / "README.md").read_text(encoding="utf-8") == "updated\n"
    state = json.loads((home / ".dvl" / "install-state.json").read_text(encoding="utf-8"))
    assert state["source"] == str(source.resolve())


def test_cli_help_lists_update():
    parser = __import__("dvl.cli", fromlist=["build_parser"]).build_parser()
    assert "update" in parser.format_help()


def test_package_version_is_014():
    from dvl import __version__

    assert __version__ == "0.1.4"
    text = Path(__file__).resolve().parents[1].joinpath("pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.1.4"' in text
