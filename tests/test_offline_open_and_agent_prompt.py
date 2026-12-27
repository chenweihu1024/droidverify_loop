import json
from pathlib import Path

from dvl.cli import main
from dvl.gate import collect_impact
from dvl.init_cmd import bundled_agent_prompt, init_project
from dvl.models import CommandResult
from dvl.state_machine import StateMachine
from dvl.tools.report_open import open_verification_report, run_report_path
from dvl.tools.report_tool import render_markdown
from tests.fakes import argv_has
from tests.test_cli_and_pipeline import _copy_fixture, _happy_runner
from tests.test_repair_loop import TYPE_MISMATCH, _broken_l2_project, _mark_broken

REPO = Path(__file__).resolve().parents[1]
PROMPT_PATHS = [
    REPO / "AGENT_PROMPT.md",
    REPO / "dvl" / "AGENT_PROMPT.md",
]


def _fail_offline(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    activity = project / "app/src/main/java/com/example/app/MainActivity.kt"
    _mark_broken(activity)
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew"])]
    runner.on(
        argv_has("gradlew"),
        lambda argv: CommandResult(argv=argv, returncode=1, stderr=TYPE_MISMATCH),
    )
    return project, activity, runner


def test_fail_report_highlights_blocking_fail_items(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    report = render_markdown(
        {
            "run_id": "run_fail",
            "status": "FAIL",
            "mode": "offline",
            "checks": [
                {
                    "id": "build",
                    "requirement": "增量构建成功",
                    "evidence_type": ["gradle"],
                    "result": "FAIL",
                    "reason": "compileDebugKotlin FAILED",
                },
                {
                    "id": "runtime",
                    "requirement": "冷启动无崩溃",
                    "evidence_type": ["logcat"],
                    "result": "PASS",
                    "reason": "ok",
                },
            ],
        },
        state,
    )
    assert "## 阻塞 FAIL 项" in report
    assert "**FAIL（阻塞）**" in report
    assert "`build`" in report
    assert "compileDebugKotlin FAILED" in report
    assert "### runtime — PASS" in report


def test_offline_verify_highlights_fail_and_writes_run_report(tmp_path: Path):
    project, _activity, runner = _fail_offline(tmp_path)
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=True, mode="offline")
    assert verdict["status"] == "FAIL"
    assert verdict["round"] == 1
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    run_report = run_report_path(project / ".dvl/dvl-state", verdict["run_id"])
    assert run_report.is_file()
    run_text = run_report.read_text(encoding="utf-8")
    assert report == run_text
    assert "## 阻塞 FAIL 项" in report
    assert "**FAIL（阻塞）**" in report


def test_offline_verify_does_not_retry_or_repair(tmp_path: Path):
    project, activity, runner = _fail_offline(tmp_path)
    broken = activity.read_text(encoding="utf-8")
    gradle_calls = {"n": 0}
    original = runner.handlers[-1][1]

    def counting(argv):
        gradle_calls["n"] += 1
        return original(argv)

    runner.handlers[-1] = (runner.handlers[-1][0], counting)
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    first = machine.run(level="L2", resume=True, mode="offline")
    second = machine.run(level="L2", resume=True, mode="offline")
    assert first["status"] == "FAIL"
    assert second["status"] == "FAIL"
    assert first["round"] == 1
    assert second["round"] == 1
    assert activity.read_text(encoding="utf-8") == broken
    assert "repair" not in first or not first.get("repair")
    assert not (project / ".dvl/dvl-state/repair_brief.md").exists()
    loop = json.loads((project / ".dvl/dvl-state/loop.json").read_text(encoding="utf-8"))
    assert loop["round"] == 1
    assert gradle_calls["n"] == 2


def test_open_report_uses_macos_open_when_available(tmp_path: Path):
    report = tmp_path / "07_report.md"
    report.write_text("FAIL\n", encoding="utf-8")
    seen = {}

    def fake_run(argv, check=False):
        seen["argv"] = list(argv)
        return None

    result = open_verification_report(
        report,
        which=lambda name: "/usr/bin/open" if name == "open" else None,
        runner=fake_run,
        printer=lambda _text: None,
    )
    assert result["opened"] is True
    assert result["method"] == "open"
    assert seen["argv"][0] == "/usr/bin/open"
    assert seen["argv"][1] == str(report.resolve())


def test_open_report_prints_path_when_open_missing(tmp_path: Path):
    report = tmp_path / "run.md"
    report.write_text("FAIL\n", encoding="utf-8")
    printed: list[str] = []
    result = open_verification_report(
        report,
        which=lambda _name: None,
        printer=printed.append,
    )
    assert result["opened"] is False
    assert result["method"] == "print"
    assert printed == [str(report.resolve())]


def test_offline_cli_opens_this_run_report(tmp_path: Path, monkeypatch, capsys):
    project, _activity, _runner = _fail_offline(tmp_path)
    opened: list[str] = []

    def fake_open(path, **_kwargs):
        opened.append(str(Path(path).resolve()))
        return {"opened": True, "path": str(Path(path).resolve()), "method": "open"}

    def fake_run(self, **kwargs):
        report = self.state / "07_report.md"
        run_id = "cli_offline_run"
        text = "# DVL\n\n## 阻塞 FAIL 项\n\n> **FAIL（阻塞）** `build`\n"
        report.write_text(text, encoding="utf-8")
        run_path = run_report_path(self.state, run_id)
        run_path.parent.mkdir(parents=True, exist_ok=True)
        run_path.write_text(text, encoding="utf-8")
        return {"status": "FAIL", "run_id": run_id, "round": 1}

    monkeypatch.setattr("dvl.cli.StateMachine.run", fake_run)
    monkeypatch.setattr("dvl.cli.open_verification_report", fake_open)
    monkeypatch.setattr("dvl.cli.resolve_mode", lambda *_a, **_k: "offline")
    code = main(["verify", "--project", str(project), "--mode", "offline"])
    assert code == 2
    assert opened
    assert opened[0].endswith("reports/cli_offline_run.md")
    out = capsys.readouterr().out
    assert "**FAIL（阻塞）**" in out


def test_offline_cli_prints_path_when_open_unavailable(tmp_path: Path, monkeypatch, capsys):
    project, _activity, _runner = _fail_offline(tmp_path)

    def fake_run(self, **kwargs):
        report = self.state / "07_report.md"
        run_id = "cli_print_run"
        text = "# DVL\nFAIL\n"
        report.write_text(text, encoding="utf-8")
        run_path = run_report_path(self.state, run_id)
        run_path.parent.mkdir(parents=True, exist_ok=True)
        run_path.write_text(text, encoding="utf-8")
        return {"status": "FAIL", "run_id": run_id, "round": 1}

    monkeypatch.setattr("dvl.cli.StateMachine.run", fake_run)
    monkeypatch.setattr("dvl.cli.resolve_mode", lambda *_a, **_k: "offline")
    monkeypatch.setattr("dvl.tools.report_open.shutil.which", lambda _name: None)
    code = main(["verify", "--project", str(project), "--mode", "offline"])
    assert code == 2
    out = capsys.readouterr().out
    assert "报告路径:" in out
    assert "cli_print_run.md" in out


def _assert_agent_prompt(text: str) -> None:
    assert "未提交" in text
    assert "切分影响面" in text
    assert "Activity" in text
    assert "协程" in text
    assert "发散思维" in text
    assert "每个问题最多尝试 3 次" in text
    assert "同一问题最多循环 3 次" in text
    assert "未修复" in text
    assert "最终验收报告" in text
    assert "用 L2 权限验收" in text
    assert "当前对话 Agent" in text
    assert "独立修复 CLI" in text
    assert "离线验收和 L1 只写报告，不修复" in text


def test_agent_prompts_require_impact_slicing_and_three_attempt_repair(tmp_path: Path):
    for path in PROMPT_PATHS:
        _assert_agent_prompt(path.read_text(encoding="utf-8"))
    assert (REPO / "AGENT_PROMPT.md").read_text(encoding="utf-8") == (
        REPO / "dvl" / "AGENT_PROMPT.md"
    ).read_text(encoding="utf-8")
    assert bundled_agent_prompt() == (REPO / "dvl" / "AGENT_PROMPT.md").read_text(encoding="utf-8")
    project = tmp_path / "app"
    project.mkdir()
    init_project(project)
    written = (project / ".dvl" / "AGENT_PROMPT.md").read_text(encoding="utf-8")
    _assert_agent_prompt(written)


def test_impact_slices_uncommitted_activity_and_coroutine_changes(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    activity = project / "app/src/main/java/com/example/app/MainActivity.kt"
    activity.write_text(
        activity.read_text(encoding="utf-8") + "\n// lifecycleScope.launch { }\n",
        encoding="utf-8",
    )
    impact = collect_impact(project)
    assert impact["uncommitted"] is True
    kinds = {item["kind"] for item in impact["impact_slices"]}
    assert "activity" in kinds
    assert "coroutine" in kinds
    activity_slice = next(item for item in impact["impact_slices"] if item["kind"] == "activity")
    assert any(path.endswith("MainActivity.kt") for path in activity_slice["files"])
    assert "Activity" in activity_slice["focus"]


def test_unfixed_items_stay_in_final_report(tmp_path: Path):
    project, _activity, runner = _broken_l2_project(tmp_path)
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    first = machine.run(level="L2", resume=False, mode="online")
    assert first["status"] == "FAIL"
    verdict = first
    for _ in range(3):
        verdict = machine.run(level="L2", resume=False, mode="online")
    assert verdict["repair"]["unfixed"]
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert "### 未修复" in report
    assert "仍未清除" in report
    assert verdict["repair"]["unfixed"][0]["attempts"] == 3
