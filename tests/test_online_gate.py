import json
import shutil
import stat
import subprocess
from pathlib import Path

from dvl.cli import main
from dvl.gate import collect_impact, collect_status, evaluate_gate
from dvl.init_cmd import init_project
from dvl.models import ChangeScope, ChangedFile, CommandResult
from dvl.state_machine import StateMachine
from dvl.tools.online_rules import run_online_rules
from tests.fakes import argv_has
from tests.test_cli_and_pipeline import FIXTURE, _happy_runner


def _project(tmp_path: Path) -> Path:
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
    apk_dir = dest / "app/build/outputs/apk/debug"
    apk_dir.mkdir(parents=True)
    (apk_dir / "app-debug.apk").write_bytes(b"fake")
    return dest


def test_online_rules_catch_missing_resource_and_syntax(tmp_path: Path):
    project = _project(tmp_path)
    activity = project / "app/src/main/java/com/example/app/MainActivity.kt"
    activity.write_text(
        activity.read_text(encoding="utf-8").replace("R.id.tv_title", "R.id.missing_title") + "\nfun broken( {\n",
        encoding="utf-8",
    )
    scope = ChangeScope(
        base="HEAD",
        files=[
            ChangedFile(
                path="app/src/main/java/com/example/app/MainActivity.kt",
                status="M",
                category="logic",
                risk_tags=["ACTIVITY_CHANGED"],
            )
        ],
        risk_tags=["ACTIVITY_CHANGED"],
    )
    result = run_online_rules(project, scope)
    rules = {item["rule"] for item in result["blocking"]}
    assert "resource_id" in rules
    assert "syntax" in rules
    assert result["ok"] is False


def test_online_verify_runs_rules_and_gate(tmp_path: Path):
    project = _project(tmp_path)
    layout = project / "app/src/main/res/layout/activity_main.xml"
    layout.write_text(layout.read_text(encoding="utf-8").replace("DVL sample", "DVL online"), encoding="utf-8")
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="online")
    assert (project / ".dvl/dvl-state/02_static_rules.json").is_file()
    assert verdict["status"] == "PASS"
    gate = json.loads((project / ".dvl/dvl-state/08_gate.json").read_text(encoding="utf-8"))
    assert gate["passed"] is True
    pages = json.loads((project / ".dvl/dvl-state/05_runtime_evidence/summary.json").read_text(encoding="utf-8"))["pages"]
    assert any(page.get("opened") for page in pages)


def test_dot_gradle_directory_does_not_crash_online_static_rules(tmp_path: Path):
    project = _project(tmp_path)
    gradle_dir = project / ".gradle"
    gradle_dir.mkdir()
    (gradle_dir / "file-system.probe").write_text("cache\n", encoding="utf-8")
    layout = project / "app/src/main/res/layout/activity_main.xml"
    layout.write_text(layout.read_text(encoding="utf-8").replace("DVL sample", "DVL gradle dir"), encoding="utf-8")
    scope = ChangeScope(
        base="HEAD",
        files=[
            ChangedFile(
                path="app/src/main/res/layout/activity_main.xml",
                status="M",
                category="resource",
                risk_tags=["UI_CHANGED"],
            )
        ],
        risk_tags=["UI_CHANGED"],
    )
    result = run_online_rules(project, scope)
    assert result["ran"] is True
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="online")
    assert verdict["status"] in {"PASS", "FAIL", "PARTIAL", "BLOCKED"}
    assert (project / ".dvl/dvl-state/02_static_rules.json").is_file()


def test_online_static_rule_fail_changes_verdict(tmp_path: Path):
    project = _project(tmp_path)
    activity = project / "app/src/main/java/com/example/app/MainActivity.kt"
    activity.write_text(
        activity.read_text(encoding="utf-8").replace("R.id.tv_title", "R.id.does_not_exist"),
        encoding="utf-8",
    )
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="online")
    assert verdict["status"] == "FAIL"
    gate = evaluate_gate(project, runner=_happy_runner(project))
    assert gate["passed"] is False


def test_missing_merged_manifest_cannot_pass(tmp_path: Path):
    project = _project(tmp_path)
    layout = project / "app/src/main/res/layout/activity_main.xml"
    layout.write_text(layout.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew"])]

    def gradle_no_merge(argv):
        return CommandResult(argv=argv, returncode=0, stdout="BUILD SUCCESSFUL\n", stderr="")

    runner.on(argv_has("gradlew"), gradle_no_merge)
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="online")
    assert verdict["status"] != "PASS"
    gate = evaluate_gate(project, runner=runner)
    assert gate["passed"] is False
    assert any("Manifest" in item for item in gate["missing"] + gate["blockers"])


def test_unreachable_fragment_is_not_pass(tmp_path: Path):
    project = _project(tmp_path)
    frag = project / "app/src/main/java/com/example/app/OrphanFragment.kt"
    frag.write_text("package com.example.app\nclass OrphanFragment : Fragment()\n", encoding="utf-8")
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="online")
    assert verdict["status"] in {"PARTIAL", "BLOCKED"}
    assert verdict["status"] != "PASS"


def test_unit_tests_required_when_present(tmp_path: Path):
    project = _project(tmp_path)
    test_dir = project / "app/src/test/java/com/example/app"
    test_dir.mkdir(parents=True)
    (test_dir / "SampleTest.kt").write_text("class SampleTest { @org.junit.Test fun ok() {} }\n", encoding="utf-8")
    activity = project / "app/src/main/java/com/example/app/MainActivity.kt"
    activity.write_text(activity.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    runner = _happy_runner(project)
    runner.handlers = [(pred, handler) for pred, handler in runner.handlers if not pred(["./gradlew"])]

    def gradle(argv):
        merged = project / "app/build/intermediates/merged_manifest/debug/AndroidManifest.xml"
        merged.parent.mkdir(parents=True, exist_ok=True)
        source = project / "app/src/main/AndroidManifest.xml"
        merged.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        if any("UnitTest" in str(part) for part in argv):
            return CommandResult(argv=argv, returncode=0, stdout="BUILD SUCCESSFUL\n", stderr="")
        return CommandResult(argv=argv, returncode=0, stdout="BUILD SUCCESSFUL\n", stderr="")

    runner.on(argv_has("gradlew"), gradle)
    machine = StateMachine(project, runner=runner, sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="online")
    assert verdict["status"] != "PASS"
    tests = json.loads((project / ".dvl/dvl-state/03_test_evidence.json").read_text(encoding="utf-8"))
    assert tests["required"] is True
    assert tests["ok"] is False


def test_high_risk_requires_review_record(tmp_path: Path):
    project = _project(tmp_path)
    gradle = project / "build.gradle"
    gradle.write_text(gradle.read_text(encoding="utf-8") + "\n// bump\n", encoding="utf-8")
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="online")
    review = json.loads((project / ".dvl/dvl-state/06_review.json").read_text(encoding="utf-8"))
    assert review["recorded"] is True
    assert review["read_only"] is True
    assert verdict["status"] == "PASS"
    (project / ".dvl/dvl-state/06_review.json").unlink()
    gate = evaluate_gate(project, runner=_happy_runner(project))
    assert gate["passed"] is False
    assert any("复核" in item for item in gate["missing"])


def test_gate_fails_when_diff_changes_after_verify(tmp_path: Path):
    project = _project(tmp_path)
    layout = project / "app/src/main/res/layout/activity_main.xml"
    layout.write_text(layout.read_text(encoding="utf-8").replace("DVL sample", "first"), encoding="utf-8")
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="online")
    assert verdict["status"] == "PASS"
    layout.write_text(layout.read_text(encoding="utf-8").replace("first", "second"), encoding="utf-8")
    gate = evaluate_gate(project, runner=_happy_runner(project))
    assert gate["passed"] is False
    assert any("作废" in item for item in gate["blockers"])
    status = collect_status(project, runner=_happy_runner(project))
    assert status["stale"] is True


def test_cli_impact_status_gate(tmp_path: Path):
    project = _project(tmp_path)
    layout = project / "app/src/main/res/layout/activity_main.xml"
    layout.write_text(layout.read_text(encoding="utf-8").replace("DVL sample", "cli"), encoding="utf-8")
    impact = collect_impact(project)
    assert impact["changed_files"]
    assert impact["diff_fingerprint"]
    assert main(["status", "--project", str(project)]) == 0
    assert main(["gate", "--project", str(project)]) == 1
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    machine.run(level="L1", resume=False, mode="online")
    # CLI gate 走真实 runner，指纹算法相同，验收后应变为可通过。
    gate = evaluate_gate(project)
    assert gate["passed"] is True
    assert main(["gate", "--project", str(project)]) == 0


def test_offline_mode_still_passes_without_online_rules(tmp_path: Path):
    project = _project(tmp_path)
    layout = project / "app/src/main/res/layout/activity_main.xml"
    layout.write_text(layout.read_text(encoding="utf-8").replace("DVL sample", "offline"), encoding="utf-8")
    machine = StateMachine(project, runner=_happy_runner(project), sleeper=lambda _s: None)
    verdict = machine.run(level="L1", resume=False, mode="offline")
    assert verdict["status"] == "PASS"
    assert not (project / ".dvl/dvl-state/02_static_rules.json").exists()
