import json
from pathlib import Path

from dvl.agents.planner import plan_checks
from dvl.models import ChangeScope, ChangedFile
from dvl.state_machine import StateMachine
from dvl.tools.playbook_store import PlaybookStore
from dvl.tools.report_tool import render_markdown
from tests.test_cli_and_pipeline import _copy_fixture, _happy_runner
from tests.test_repair_loop import _broken_l2_project

LESSON_CHECK = "复查本次失败相关的 DI/R8/资源/Manifest 运行时证据"


def test_duplicate_lessons_recall_once_and_do_not_append_again(tmp_path: Path):
    path = tmp_path / "lessons.jsonl"
    store = PlaybookStore(path)
    entry = {
        "title": "验收失败的隐蔽风险回归",
        "tags": ["REFLECTION_OR_SERIALIZATION"],
        "check": LESSON_CHECK,
        "evidence_type": ["logcat", "ui_tree", "screenshot"],
    }
    path.write_text("".join(json.dumps(entry, ensure_ascii=False) + "\n" for _ in range(48)), encoding="utf-8")
    hits = store.recall(["REFLECTION_OR_SERIALIZATION"])
    assert len(hits) == 1
    assert hits[0]["check"] == LESSON_CHECK
    assert store.append(entry) is False
    assert path.read_text(encoding="utf-8").count(LESSON_CHECK) == 48


def test_duplicate_lessons_produce_one_plan_check():
    lessons = [
        {
            "title": "验收失败的隐蔽风险回归",
            "tags": ["REFLECTION_OR_SERIALIZATION"],
            "check": LESSON_CHECK,
            "evidence_type": ["logcat", "ui_tree", "screenshot"],
        }
        for _ in range(48)
    ]
    scope = ChangeScope(
        base="HEAD",
        files=[
            ChangedFile(
                path="app/src/main/java/com/example/app/UserRepository.kt",
                status="M",
                category="logic",
                risk_tags=["REFLECTION_OR_SERIALIZATION"],
            )
        ],
        risk_tags=["REFLECTION_OR_SERIALIZATION"],
    )
    plan = plan_checks(scope, lessons, ".MainActivity", "com.example.app", mode="offline")
    matched = [check for check in plan.checks if check.requirement == LESSON_CHECK]
    assert len(matched) == 1
    requirements = [check.requirement for check in plan.checks]
    assert len(requirements) == len(set(requirements))


def test_duplicate_lessons_appear_once_in_verify_report(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    source = project / "app/src/main/java/com/example/app/UserRepository.kt"
    source.write_text(source.read_text(encoding="utf-8") + "\n// Gson\n", encoding="utf-8")
    lesson = {
        "title": "验收失败的隐蔽风险回归",
        "tags": ["REFLECTION_OR_SERIALIZATION"],
        "check": LESSON_CHECK,
        "evidence_type": ["logcat", "ui_tree", "screenshot"],
        "run_id": "old",
        "status": "FAIL",
    }
    lessons = project / ".dvl" / "lessons.jsonl"
    lessons.write_text("".join(json.dumps(lesson, ensure_ascii=False) + "\n" for _ in range(48)), encoding="utf-8")
    apk_dir = project / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="offline")
    plan = json.loads((project / ".dvl/dvl-state/02_verify_plan.json").read_text(encoding="utf-8"))
    matched = [check for check in plan["checks"] if check["requirement"] == LESSON_CHECK]
    assert len(matched) == 1
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert report.count(LESSON_CHECK) <= 1
    assert lessons.read_text(encoding="utf-8").count(LESSON_CHECK) == 48
    if verdict["status"] == "FAIL":
        machine.run(level="L1", resume=False, mode="offline")
        assert lessons.read_text(encoding="utf-8").count(LESSON_CHECK) == 48


def test_report_dedupes_repeated_checks():
    report = render_markdown(
        {
            "run_id": "dup",
            "status": "FAIL",
            "mode": "offline",
            "checks": [
                {
                    "id": "chk_14",
                    "requirement": LESSON_CHECK,
                    "evidence_type": ["logcat"],
                    "result": "FAIL",
                    "reason": "runtime",
                },
                {
                    "id": "chk_15",
                    "requirement": LESSON_CHECK,
                    "evidence_type": ["logcat"],
                    "result": "FAIL",
                    "reason": "runtime",
                },
            ],
        },
        Path("/tmp/dvl-state"),
    )
    assert report.count(LESSON_CHECK) == 1
    assert report.count("**FAIL（阻塞）**") >= 1


def test_report_order_is_blocker_then_repair_attempts_then_conclusion(tmp_path: Path):
    project, activity, runner = _broken_l2_project(tmp_path)
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    first = machine.run(level="L2", resume=False, mode="online")
    assert first["status"] == "FAIL"
    first_report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    assert first_report.index("## 阻塞问题") < first_report.index("## 修复尝试") < first_report.index("## 最终结论")
    assert "**FAIL（阻塞）**" in first_report
    text = activity.read_text(encoding="utf-8")
    activity.write_text(text + "\n// dvl-height-fixed\n", encoding="utf-8")
    verdict = machine.run(level="L2", resume=False, mode="online")
    report = (project / ".dvl/dvl-state/07_report.md").read_text(encoding="utf-8")
    blocker_at = report.index("## 阻塞问题")
    attempt_at = report.index("## 修复尝试")
    conclusion_at = report.index("## 最终结论")
    assert blocker_at < attempt_at < conclusion_at
    assert "### 第 1 次" in report
    assert "dvl-height-fixed" in report
    assert "```diff" in report
    assert verdict["repair"]["attempts"]
    assert "dvl-height-fixed" in (verdict["repair"]["attempts"][0].get("diff") or "")
    conclusion = report[conclusion_at:]
    assert "结论:" in conclusion
    assert verdict["status"] == "PASS"
