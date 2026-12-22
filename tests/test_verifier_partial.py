import json
from pathlib import Path

from dvl.agents.verifier import ReadOnlyEvidence, verify


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, (dict, list)):
        path.write_text(json.dumps(payload), encoding="utf-8")
    else:
        path.write_text(str(payload), encoding="utf-8")


def test_missing_screenshot_cannot_pass(tmp_path: Path):
    run_id = "run_partial"
    _write(
        tmp_path / "02_verify_plan.json",
        {
            "run_id": run_id,
            "checks": [
                {
                    "id": "chk_01",
                    "requirement": "冷启动无崩溃且有截图",
                    "evidence_type": ["logcat", "screenshot"],
                    "target": ".MainActivity",
                }
            ],
        },
    )
    _write(tmp_path / "03_build_evidence.json", {"run_id": run_id, "success": True})
    _write(tmp_path / "04_device_context.json", {"run_id": run_id, "ok": True, "serial": "emulator-5554"})
    _write(
        tmp_path / "05_runtime_evidence" / "summary.json",
        {
            "run_id": run_id,
            "logcat": "I/Activity: start",
            "ui_ok": True,
            "ui_nodes": [],
            "screenshot_ok": False,
            "crash": False,
            "anr": False,
        },
    )
    verdict = verify(ReadOnlyEvidence(tmp_path), run_id, 1, "adb shell am start")
    assert verdict.status == "PARTIAL"
    assert verdict.status != "PASS"
    assert any("禁止" in c.reason or "缺少证据" in c.reason for c in verdict.checks)


def test_complete_evidence_can_pass(tmp_path: Path):
    run_id = "run_pass"
    _write(
        tmp_path / "02_verify_plan.json",
        {
            "run_id": run_id,
            "checks": [
                {
                    "id": "chk_01",
                    "requirement": "构建成功",
                    "evidence_type": ["gradle"],
                }
            ],
        },
    )
    _write(tmp_path / "03_build_evidence.json", {"run_id": run_id, "success": True})
    _write(tmp_path / "04_device_context.json", {"run_id": run_id, "ok": True})
    _write(tmp_path / "05_runtime_evidence" / "summary.json", {"run_id": run_id})
    verdict = verify(ReadOnlyEvidence(tmp_path), run_id, 1, "./gradlew assembleDebug")
    assert verdict.status == "PASS"
