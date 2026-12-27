import json
import shutil
import stat
import subprocess
from pathlib import Path

from dvl.agents.planner import plan_checks
from dvl.cli import main
from dvl.init_cmd import init_project
from dvl.install import host_prompt_paths, install_dvl
from dvl.models import ChangeScope, ChangedFile
from dvl.mode import resolve_mode
from dvl.state_machine import StateMachine
from dvl.tools.android_static import classify_file
from dvl.tools.git_tool import GitTool, is_tooling_path
from tests.fakes import FakeRunner
from tests.test_cli_and_pipeline import FIXTURE, _happy_runner


def _clean_project(tmp_path: Path) -> Path:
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
    return dest


def test_classify_android_online_risks():
    _, activity_tags = classify_file(
        "app/src/main/java/com/example/app/MainActivity.kt",
        "class MainActivity : AppCompatActivity() {}",
    )
    assert "ACTIVITY_CHANGED" in activity_tags
    _, fragment_tags = classify_file(
        "app/src/main/java/com/example/app/HomeFragment.kt",
        "class HomeFragment : Fragment() {}",
    )
    assert "FRAGMENT_CHANGED" in fragment_tags
    _, compose_tags = classify_file("app/src/main/java/com/example/app/Screen.kt", "@Composable fun Screen() {}")
    assert "COMPOSE_CHANGED" in compose_tags
    _, live_tags = classify_file("app/src/main/java/com/example/app/Vm.kt", "val data = MutableLiveData<String>()")
    assert "LIVEDATA_CHANGED" in live_tags
    _, flow_tags = classify_file("app/src/main/java/com/example/app/Repo.kt", "val items: StateFlow<Int>")
    assert "FLOW_CHANGED" in flow_tags
    _, coro_tags = classify_file("app/src/main/java/com/example/app/Repo.kt", "suspend fun load() { viewModelScope.launch { } }")
    assert "COROUTINE_CHANGED" in coro_tags
    _, gradle_tags = classify_file("build.gradle", "plugins { id 'com.android.application' }")
    assert "PROJECT_GRADLE_CHANGED" in gradle_tags
    _, dep_tags = classify_file("app/build.gradle", 'implementation "androidx.core:core-ktx:1.13.0"')
    assert "DEPENDENCY_CHANGED" in dep_tags


def test_online_planner_adds_android_special_checks():
    scope = ChangeScope(
        base="HEAD",
        files=[ChangedFile(path="MainActivity.kt", status="M", category="logic", risk_tags=["ACTIVITY_CHANGED", "UI_CHANGED"])],
        risk_tags=["ACTIVITY_CHANGED", "UI_CHANGED", "PROJECT_GRADLE_CHANGED", "DEPENDENCY_CHANGED"],
    )
    offline = plan_checks(scope, [], ".MainActivity", "com.example.app", mode="offline")
    online = plan_checks(scope, [], ".MainActivity", "com.example.app", mode="online")
    offline_text = " ".join(c.requirement for c in offline.checks)
    online_text = " ".join(c.requirement for c in online.checks)
    assert "改动的 Activity 能启动" not in offline_text
    assert "改动的 Activity 能启动" in online_text
    assert "工程级 Gradle 或依赖变更" in online_text


def test_tooling_paths_are_not_business_diff(tmp_path: Path):
    project = _clean_project(tmp_path)
    assert is_tooling_path(".dvl/config.yaml")
    git = GitTool(FakeRunner(), project)
    # FakeRunner 不会跑真 git，这里只确认 init 后的真实仓库忽略工具文件。
    real = GitTool(__import__("dvl.runner", fromlist=["SubprocessRunner"]).SubprocessRunner(), project)
    scope = real.get_diff()
    assert scope.files == []
    assert git.project_root == project


def test_no_diff_click_syncs_and_launches(tmp_path: Path):
    project = _clean_project(tmp_path)
    apk_dir = project / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="offline")
    assert verdict["status"] == "PASS"
    assert "没有本地改动" in (verdict.get("summary") or "")
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "同步并启动" in report
    # 无改动路径不应要求完整 UI 取证目录里的截图。
    assert not (project / ".dvl/dvl-state/05_runtime_evidence/screenshot.png").exists()


def test_no_diff_without_device_is_blocked(tmp_path: Path):
    project = _clean_project(tmp_path)
    apk_dir = project / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    runner = _happy_runner(project)
    from tests.fakes import argv_has
    from dvl.models import CommandResult

    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["/fake/adb", "devices", "-l"])]
    runner.on(argv_has("devices", "-l"), lambda argv: CommandResult(argv=argv, returncode=0, stdout="List of devices attached\n"))
    runner.on(argv_has("-list-avds"), lambda argv: CommandResult(argv=argv, returncode=0, stdout=""))
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="offline")
    assert verdict["status"] == "BLOCKED"
    assert verdict["blocker_type"] == "ENV_DEVICE"


def test_online_verify_writes_mode_and_high_risk(tmp_path: Path):
    project = _clean_project(tmp_path)
    (project / "build.gradle").write_text(
        (project / "build.gradle").read_text(encoding="utf-8") + "\n// bump\n",
        encoding="utf-8",
    )
    apk_dir = project / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="online")
    plan = json.loads((project / ".dvl/dvl-state/02_verify_plan.json").read_text(encoding="utf-8"))
    assert plan["mode"] == "online"
    assert "PROJECT_GRADLE_CHANGED" in plan["high_risk"]
    assert any("高风险改动" in note for note in verdict.get("notes") or [])
    assert verdict["status"] == "PASS"
    assert (project / ".dvl/dvl-state/06_review.json").is_file()


def test_installer_writes_online_host_prompts(tmp_path: Path):
    home = tmp_path / "home"
    home.mkdir()
    source = Path(__file__).resolve().parents[1]
    result = install_dvl(source=source, home=home, skip_pip=True, offline_only=False)
    assert result["online"] is True
    paths = host_prompt_paths(home)
    for path in paths.values():
        assert path.is_file()
        text = path.read_text(encoding="utf-8")
        assert "dvl verify --mode online" in text
        assert "dvl gate" in text
        assert "不能说完成" in text
        assert "用 L2 权限验收" in text
        assert "一次修一个能修的问题" in text
    assert resolve_mode("auto", home=home) == "online"
    assert (home / ".dvl" / "install-state.json").is_file()


def test_offline_only_install_does_not_enable_online(tmp_path: Path):
    home = tmp_path / "home"
    home.mkdir()
    source = Path(__file__).resolve().parents[1]
    install_dvl(source=source, home=home, skip_pip=True, offline_only=True)
    assert resolve_mode("auto", home=home) == "offline"
    assert not (home / ".agents" / "dvl" / "AGENT_PROMPT.md").exists()


def test_cli_help_lists_install_and_mode():
    parser = __import__("dvl.cli", fromlist=["build_parser"]).build_parser()
    text = parser.format_help()
    assert "install" in text
    assert "impact" in text
    assert "status" in text
    assert "gate" in text
    verify = parser._subparsers._group_actions[0].choices["verify"]
    assert "--mode" in verify.format_help()
