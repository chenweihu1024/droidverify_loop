import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

from dvl.cli import main
from dvl.init_cmd import init_project
from dvl.models import CommandResult
from dvl.state_machine import StateMachine
from dvl.tools.playbook_store import PlaybookStore
from tests.fakes import PNG_1X1, SAMPLE_UI_XML, FakeRunner, argv_has

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "sample-android-app"


def _copy_fixture(tmp_path: Path) -> Path:
    dest = tmp_path / "app-project"
    shutil.copytree(FIXTURE, dest)
    gradlew = dest / "gradlew"
    gradlew.chmod(gradlew.stat().st_mode | stat.S_IEXEC)
    subprocess.run(["git", "init"], cwd=dest, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dvl@example.com"], cwd=dest, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "dvl"], cwd=dest, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=dest, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=dest, check=True, capture_output=True)
    init_project(dest)
    # 制造一次 UI 相关未提交变更，让第 1 步有 Diff 可解析。
    layout = dest / "app/src/main/res/layout/activity_main.xml"
    layout.write_text(layout.read_text(encoding="utf-8").replace("DVL sample", "DVL sample changed"), encoding="utf-8")
    return dest


def _happy_runner(project: Path) -> FakeRunner:
    runner = FakeRunner()
    runner.which_map = {"adb": "/fake/adb", "emulator": "/fake/emulator", "git": shutil.which("git")}

    def git_handler(argv):
        # git 走真仓库，保证 Diff 分类测的是真实 porcelain/diff 输出。
        proc = subprocess.run(argv, cwd=project, capture_output=True, text=True)
        return CommandResult(argv=argv, returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)

    runner.on(lambda argv: argv and argv[0] == "git", git_handler)
    def gradle_ok(argv):
        merged = project / "app/build/intermediates/merged_manifest/debug/AndroidManifest.xml"
        merged.parent.mkdir(parents=True, exist_ok=True)
        source = project / "app/src/main/AndroidManifest.xml"
        if source.is_file():
            merged.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        stdout = "BUILD SUCCESSFUL\n"
        if any("test" in str(part).lower() and "UnitTest" in str(part) for part in argv):
            stdout = "BUILD SUCCESSFUL\n3 tests completed, 0 failed\n"
        return CommandResult(argv=argv, returncode=0, stdout=stdout, stderr="")

    runner.on(argv_has("gradlew"), gradle_ok)

    def devices(argv):
        return CommandResult(
            argv=argv,
            returncode=0,
            stdout="List of devices attached\nemulator-5554 device product:sdk\n",
        )

    runner.on(argv_has("devices", "-l"), devices)
    runner.on(argv_has("install"), lambda argv: CommandResult(argv=argv, returncode=0, stdout="Success\n"))
    runner.on(argv_has("logcat", "-c"), lambda argv: CommandResult(argv=argv, returncode=0))
    runner.on(
        argv_has("am", "start"),
        lambda argv: CommandResult(argv=argv, returncode=0, stdout="Status: ok\nTotalTime: 120\nWaitTime: 130\n"),
    )
    runner.on(argv_has("pidof"), lambda argv: CommandResult(argv=argv, returncode=0, stdout="4321\n"))
    runner.on(
        argv_has("logcat", "-d"),
        lambda argv: CommandResult(argv=argv, returncode=0, stdout="I/ActivityManager: Start proc 4321\n"),
    )
    def getprop(argv):
        if any("sys.boot_completed" in part for part in argv):
            return CommandResult(argv=argv, returncode=0, stdout="1\n")
        return CommandResult(argv=argv, returncode=0, stdout="34\n")

    runner.on(argv_has("getprop"), getprop)
    runner.on(argv_has("wm", "size"), lambda argv: CommandResult(argv=argv, returncode=0, stdout="Physical size: 1080x1920\n"))
    runner.on(argv_has("dumpsys", "battery"), lambda argv: CommandResult(argv=argv, returncode=0, stdout="level: 100\n"))
    runner.on(argv_has("dumpsys", "package"), lambda argv: CommandResult(argv=argv, returncode=0, stdout=""))
    runner.on(argv_has("dumpsys", "gfxinfo"), lambda argv: CommandResult(argv=argv, returncode=0, stdout="Total frames rendered: 10\nJanky frames: 0 (0.00%)\n"))

    def pull(argv):
        dest = Path(argv[-1])
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(SAMPLE_UI_XML, encoding="utf-8")
        return CommandResult(argv=argv, returncode=0, stdout="")

    runner.on(argv_has("uiautomator", "dump"), lambda argv: CommandResult(argv=argv, returncode=0, stdout="UI hierchary dumped\n"))
    runner.on(argv_has("pull"), pull)
    runner.on(
        argv_has("screencap"),
        lambda argv: CommandResult(argv=argv, returncode=0, binary_stdout=PNG_1X1),
    )
    runner.on(argv_has("input"), lambda argv: CommandResult(argv=argv, returncode=0))
    return runner


def test_init_creates_config(tmp_path: Path):
    result = init_project(tmp_path)
    assert (tmp_path / ".dvl" / "config.yaml").exists()
    assert (tmp_path / ".dvl" / "lessons.jsonl").exists()
    gitignore = (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert ".dvl/" in gitignore
    assert ".run/DVL_Verify.run.xml" in gitignore
    assert result["config"].endswith("config.yaml")


def test_cli_init(tmp_path: Path):
    assert main(["init", "--project", str(tmp_path)]) == 0
    assert (tmp_path / ".dvl" / "config.yaml").exists()


def test_pipeline_pass_with_mocked_device(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    apk_dir = project / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    verdict = machine.run(base="HEAD", level="L1", resume=False)
    assert verdict["status"] == "PASS"
    report = (project / ".dvl" / "dvl-state" / "07_report.md").read_text(encoding="utf-8")
    assert "PASS" in report
    assert (project / ".dvl" / "dvl-state" / "05_runtime_evidence" / "screenshot.png").exists()


def test_pipeline_blocked_env_does_not_need_device(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew", "assembleDebug"])]
    runner.on(
        argv_has("gradlew"),
        lambda argv: CommandResult(
            argv=argv,
            returncode=1,
            stdout="",
            stderr="Gradle build daemon disappeared unexpectedly",
        ),
    )
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False)
    assert verdict["status"] == "BLOCKED"
    assert verdict["blocker_type"] == "ENV_GRADLE"


def test_pipeline_no_device_is_blocked(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    apk_dir = project / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    runner = _happy_runner(project)
    runner.handlers = [
        (pred, handler) for pred, handler in runner.handlers if not pred(["/fake/adb", "devices", "-l"])
    ]
    runner.on(
        argv_has("devices", "-l"),
        lambda argv: CommandResult(argv=argv, returncode=0, stdout="List of devices attached\n"),
    )
    runner.on(
        argv_has("-list-avds"),
        lambda argv: CommandResult(argv=argv, returncode=0, stdout=""),
    )
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False)
    assert verdict["status"] == "BLOCKED"
    assert verdict["blocker_type"] == "ENV_DEVICE"
    build = json.loads((project / ".dvl" / "dvl-state" / "03_build_evidence.json").read_text(encoding="utf-8"))
    assert build["success"] is True


def test_avd_fallback_when_no_online_device(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    apk_dir = project / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    runner = _happy_runner(project)
    runner.handlers = [
        (pred, handler) for pred, handler in runner.handlers if not pred(["/fake/adb", "devices", "-l"])
    ]
    state = {"booted": False}

    def devices(argv):
        if state["booted"]:
            stdout = "List of devices attached\nemulator-5554 device product:sdk\n"
        else:
            stdout = "List of devices attached\n"
        return CommandResult(argv=argv, returncode=0, stdout=stdout)

    runner.on(argv_has("devices", "-l"), devices)
    runner.on(argv_has("-list-avds"), lambda argv: CommandResult(argv=argv, returncode=0, stdout="Pixel_6_API_34\n"))
    runner.on(argv_has("wait-for-device"), lambda argv: CommandResult(argv=argv, returncode=0))
    runner.on(argv_has("sys.boot_completed"), lambda argv: CommandResult(argv=argv, returncode=0, stdout="1\n"))

    original_spawn = runner.spawn_background

    def spawn(argv, cwd=None, env=None):
        original_spawn(argv, cwd=cwd, env=env)
        state["booted"] = True

    runner.spawn_background = spawn  # type: ignore[method-assign]
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False)
    assert runner.spawned, "无在线设备时应尝试拉起 AVD"
    assert any("Pixel_6_API_34" in " ".join(cmd) for cmd in runner.spawned)
    assert verdict["status"] == "PASS"


def test_lessons_recall(tmp_path: Path):
    path = tmp_path / "lessons.jsonl"
    store = PlaybookStore(path)
    store.append({"title": "Hilt 缺绑定", "tags": ["DI_CHANGED"], "check": "查 MissingBinding"})
    hits = store.recall(["DI_CHANGED", "UI_CHANGED"])
    assert len(hits) == 1
    assert store.recall(["RESOURCE_DELETED"]) == []


def test_l1_does_not_modify_sources(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    target = project / "app/src/main/java/com/example/app/MainActivity.kt"
    before = target.read_text(encoding="utf-8")
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew", "assembleDebug"])]
    runner.on(
        argv_has("gradlew"),
        lambda argv: CommandResult(argv=argv, returncode=1, stderr="e: Unresolved reference: UserRepo"),
    )
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False)
    assert verdict["status"] == "FAIL"
    assert target.read_text(encoding="utf-8") == before


def test_l2_adds_missing_import_then_reverify(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    activity = project / "app/src/main/java/com/example/app/MainActivity.kt"
    activity.write_text(
        activity.read_text(encoding="utf-8").replace(
            'title.text = "DVL sample"',
            'title.text = UserRepository().displayName()',
        ),
        encoding="utf-8",
    )
    apk_dir = project / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew", "assembleDebug"])]
    calls = {"n": 0}

    def gradle(argv):
        calls["n"] += 1
        merged = project / "app/build/intermediates/merged_manifest/debug/AndroidManifest.xml"
        merged.parent.mkdir(parents=True, exist_ok=True)
        manifest = project / "app/src/main/AndroidManifest.xml"
        if manifest.is_file():
            merged.write_text(manifest.read_text(encoding="utf-8"), encoding="utf-8")
        source = activity.read_text(encoding="utf-8")
        if "import com.example.app.UserRepository" not in source:
            return CommandResult(argv=argv, returncode=1, stderr="e: Unresolved reference: UserRepository")
        return CommandResult(argv=argv, returncode=0, stdout="BUILD SUCCESSFUL\n")

    runner.on(argv_has("gradlew"), gradle)

    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    first = machine.run(level="L2", resume=False, mode="online")
    assert first["status"] == "FAIL"
    assert "import com.example.app.UserRepository" not in activity.read_text(encoding="utf-8")
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    brief = (project / ".dvl/dvl-state/repair_brief.md").read_text(encoding="utf-8")
    assert "UserRepository" in report or "UserRepository" in brief
    assert "当前对话" in brief
    text = activity.read_text(encoding="utf-8")
    activity.write_text("import com.example.app.UserRepository\n" + text, encoding="utf-8")
    verdict = machine.run(level="L2", resume=False, mode="online")
    assert "import com.example.app.UserRepository" in activity.read_text(encoding="utf-8")
    assert calls["n"] >= 2
    assert verdict["status"] == "PASS"
    assert verdict["repair"]["fixed"]
    assert verdict["repair"]["spawned"] is False
