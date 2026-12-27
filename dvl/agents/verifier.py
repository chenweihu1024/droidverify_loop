"""verifier_agent：独立只读裁决。

决策：Verifier 不接收修复者的推理过程，也不能写业务代码。它只打开同一次运行落下的证据文件。
四项硬核规则里最重要的是“缺证据只能 PARTIAL，禁止 PASS”——这是防止用读代码代替验收的闸门。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dvl.models import CheckVerdict, Verdict
from dvl.tools.fix_advice import extract_gradle_errors, extract_matching_lines, CRASH_LINE_RE, ANR_LINE_RE
from dvl.tools.ui_tool import find_target_node, overlapping


class ReadOnlyEvidence:
    """只允许读取 dvl-state 下的证据，从接口上隔离写权限。"""

    def __init__(self, state_dir: Path):
        self.state_dir = state_dir.resolve()

    def read_json(self, name: str) -> dict[str, Any] | None:
        path = (self.state_dir / name).resolve()
        if self.state_dir not in path.parents and path != self.state_dir:
            raise PermissionError("Verifier 只能读取状态目录")
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def exists(self, relative: str) -> bool:
        path = (self.state_dir / relative).resolve()
        return path.exists()

    def read_text(self, relative: str) -> str:
        path = (self.state_dir / relative).resolve()
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")


def _has_evidence(needed: list[str], bundle: dict[str, Any]) -> tuple[bool, list[str]]:
    missing = []
    mapping = {
        "gradle": bundle.get("build_ok") is True or bundle.get("build") is not None,
        "logcat": bool(bundle.get("logcat")),
        "ui_tree": bool(bundle.get("ui_nodes") is not None and bundle.get("ui_ok")),
        "screenshot": bool(bundle.get("screenshot_ok")),
        "perf": bool(bundle.get("perf")),
        "static_rules": bool(bundle.get("static_rules_ran")),
        "manifest_merge": bool(bundle.get("manifest_available")),
        "page": bool(bundle.get("pages_recorded")),
        "unit_tests": bool(bundle.get("unit_tests_ok_or_absent")),
        "review": bool(bundle.get("review_recorded")),
    }
    for item in needed:
        if not mapping.get(item, False):
            missing.append(item)
    return (not missing), missing


def verify(
    evidence: ReadOnlyEvidence,
    run_id: str,
    round_no: int,
    repro_command: str,
) -> Verdict:
    plan = evidence.read_json("02_verify_plan.json") or {"checks": []}
    build = evidence.read_json("03_build_evidence.json") or {}
    device = evidence.read_json("04_device_context.json") or {}
    runtime = evidence.read_json("05_runtime_evidence/summary.json") or {}
    static_rules = evidence.read_json("02_static_rules.json") or {}
    tests = evidence.read_json("03_test_evidence.json") or {}
    review = evidence.read_json("06_review.json") or {}
    scope = evidence.read_json("01_change_scope.json") or {}

    notes: list[str] = []
    checks_out: list[CheckVerdict] = []

    # 规则 1：同一次运行。run_id 对不上，后面的 PASS 没有意义。
    same_run = True
    for blob, label in ((build, "build"), (device, "device"), (runtime, "runtime")):
        if blob and blob.get("run_id") and blob.get("run_id") != run_id:
            same_run = False
            notes.append(f"{label} 证据 run_id 与本次不一致")

    bundle = {
        "build": build,
        "build_ok": bool(build.get("success")),
        "logcat": runtime.get("logcat"),
        "ui_ok": bool(runtime.get("ui_ok")),
        "ui_nodes": runtime.get("ui_nodes"),
        "screenshot_ok": bool(runtime.get("screenshot_ok")),
        "perf": runtime.get("perf"),
        "static_rules_ran": bool(static_rules.get("ran")),
        "manifest_available": bool((build.get("manifest_judgment") or {}).get("available")),
        "pages_recorded": bool(runtime.get("pages") is not None),
        "unit_tests_ok_or_absent": True,
        "review_recorded": bool(review.get("recorded")),
    }

    env_blocked = build.get("blocked_env") or device.get("blocker_type") == "ENV_DEVICE"
    if build.get("blocked_env"):
        return Verdict(
            run_id=run_id,
            round=round_no,
            status="BLOCKED",
            blocker_type=build.get("blocker_type") or "ENV_GRADLE",
            checks=[],
            repro_command=repro_command,
            error_signature_hash=build.get("error_signature_hash"),
            next_action="ESCALATE_TO_HUMAN",
            notes=["构建阶段判定为环境故障，禁止改业务代码"] + notes,
        )

    any_fail = False
    any_partial = False

    for raw in plan.get("checks") or []:
        needed = list(raw.get("evidence_type") or [])
        # 构建失败时，运行时项必然缺证据。
        if not build.get("success") and needed != ["gradle"]:
            checks_out.append(
                CheckVerdict(
                    id=raw["id"],
                    requirement=raw["requirement"],
                    evidence_type=needed,
                    result="PARTIAL",
                    reason="构建未成功，运行时证据未采集",
                )
            )
            any_partial = True
            continue

        if device.get("blocker_type") == "ENV_DEVICE" and any(
            x in needed for x in ("logcat", "ui_tree", "screenshot", "perf", "page")
        ):
            checks_out.append(
                CheckVerdict(
                    id=raw["id"],
                    requirement=raw["requirement"],
                    evidence_type=needed,
                    result="PARTIAL",
                    reason="无可用设备，运行时证据缺失",
                )
            )
            any_partial = True
            continue

        complete, missing = _has_evidence(needed, bundle)
        if not complete:
            checks_out.append(
                CheckVerdict(
                    id=raw["id"],
                    requirement=raw["requirement"],
                    evidence_type=needed,
                    result="PARTIAL",
                    reason=f"缺少证据: {', '.join(missing)}，禁止判 PASS",
                )
            )
            any_partial = True
            continue

        result, reason = _judge_check(raw, build, runtime, static_rules, tests, review, plan)
        if result == "FAIL":
            any_fail = True
        if result == "PARTIAL":
            any_partial = True
        if result == "WARN":
            notes.append(f"{raw['id']}: {reason}")
        checks_out.append(
            CheckVerdict(
                id=raw["id"],
                requirement=raw["requirement"],
                evidence_type=needed,
                result=result,
                reason=reason,
            )
        )

    stored_fp = scope.get("diff_fingerprint") or plan.get("diff_fingerprint")
    current_fp = plan.get("current_fingerprint") or stored_fp
    if stored_fp and current_fp and stored_fp != current_fp:
        notes.append("证据指纹与当前 diff 不一致，旧报告作废")
        same_run = False

    if not same_run:
        status = "PARTIAL"
        blocker = "NONE"
        next_action = "ESCALATE_TO_HUMAN"
        notes.append("证据不在同一运行窗口，不能判 PASS")
    elif env_blocked and device.get("blocker_type") == "ENV_DEVICE" and build.get("success"):
        status = "BLOCKED"
        blocker = "ENV_DEVICE"
        next_action = "ESCALATE_TO_HUMAN"
        notes.append("编译已通过，但无可用设备完成运行验收")
    elif not build.get("success"):
        status = "FAIL"
        blocker = "CODE_COMPILE"
        next_action = "RETRY_FIX"
    elif any_fail:
        status = "FAIL"
        blocker = _fail_blocker(runtime)
        next_action = "RETRY_FIX"
    elif any_partial:
        # 缺证据的红线：即使其它项都过，也不能 PASS。
        status = "PARTIAL"
        blocker = "NONE"
        next_action = "ESCALATE_TO_HUMAN"
        notes.append("存在缺证据项，按规则禁止 PASS")
    elif checks_out and all(c.result in {"PASS", "WARN"} for c in checks_out):
        status = "PASS"
        blocker = "NONE"
        next_action = "READY_TO_MERGE"
    else:
        status = "PARTIAL"
        blocker = "NONE"
        next_action = "ESCALATE_TO_HUMAN"

    error_hash = None
    if status in {"FAIL", "BLOCKED"}:
        error_hash = build.get("error_signature_hash") or runtime.get("error_signature_hash")

    return Verdict(
        run_id=run_id,
        round=round_no,
        status=status,
        blocker_type=blocker,
        checks=checks_out,
        repro_command=repro_command,
        error_signature_hash=error_hash,
        next_action=next_action,
        notes=notes,
    )


def _build_fail_reason(build: dict) -> str:
    lines = extract_gradle_errors(str(build.get("log") or ""))
    if lines:
        return "增量构建失败: " + " | ".join(lines)
    return "增量构建失败"


def _runtime_fail_reason(runtime: dict, prefix: str) -> str:
    pattern = CRASH_LINE_RE if "Crash" in prefix else ANR_LINE_RE
    lines = extract_matching_lines(str(runtime.get("logcat") or ""), pattern)
    if lines:
        return prefix + ": " + " | ".join(lines)
    return prefix


def _fail_blocker(runtime: dict) -> str:
    if runtime.get("crash") or runtime.get("anr"):
        return "RUNTIME_CRASH"
    if runtime.get("ui_mismatch"):
        return "UI_MISMATCH"
    return "RUNTIME_CRASH"


def _judge_check(
    raw: dict,
    build: dict,
    runtime: dict,
    static_rules: dict | None = None,
    tests: dict | None = None,
    review: dict | None = None,
    plan: dict | None = None,
) -> tuple[str, str]:
    needed = raw.get("evidence_type") or []
    static_rules = static_rules or {}
    tests = tests or {}
    review = review or {}
    plan = plan or {}
    if "static_rules" in needed:
        if not static_rules.get("ran"):
            return "PARTIAL", "在线静态规则没有执行，禁止判 PASS"
        blocking = static_rules.get("blocking") or []
        if blocking:
            first = blocking[0]
            return "FAIL", f"{first.get('path')}: {first.get('message')}"
        return "PASS", "在线静态规则已执行，未发现阻断问题"
    if "manifest_merge" in needed:
        judgment = build.get("manifest_judgment") or {}
        if not judgment.get("available"):
            return "PARTIAL", "缺少合并 Manifest，禁止判 PASS"
        if not judgment.get("launch_resolves"):
            return "FAIL", judgment.get("reason") or "合并后启动组件无法解析"
        return "PASS", judgment.get("reason") or "合并 Manifest 中启动组件仍可解析"
    if "unit_tests" in needed:
        # 单测只记录，不做硬卡口。缺日志、无法解析或失败都不能把本项或整次验收打成 FAIL。
        if not tests.get("required"):
            return "PASS", "工程没有单元测试，本次只记录、不作为门禁"
        if not tests.get("ran") or not tests.get("log"):
            return "WARN", "警告：单元测试未跑或没有测试日志。这项只记录，不作为硬门禁"
        if tests.get("ok"):
            return "PASS", tests.get("reason") or "单元测试已执行且日志显示成功"
        return "WARN", "警告：" + (tests.get("reason") or "单元测试日志无法解析或未显示成功") + "。这项只记录，不作为硬门禁"
    if "review" in needed:
        if not review.get("recorded"):
            return "PARTIAL", "高风险改动缺少独立复核记录，禁止判 PASS"
        if review.get("status") != "pass":
            return "FAIL", "独立复核未通过"
        return "PASS", "高风险改动已完成只读独立复核"
    if "page" in needed:
        pages = runtime.get("pages") or []
        needed_pages = plan.get("pages") or []
        opened = {p.get("name") for p in pages if p.get("opened")}
        missing = [t.get("name") for t in needed_pages if t.get("name") not in opened]
        if missing:
            return "PARTIAL", "页面未能打开: " + ", ".join(str(x) for x in missing)
        unreachable = [p for p in pages if p.get("opened") is False]
        if unreachable:
            return "PARTIAL", "页面未能打开: " + ", ".join(p.get("name") or "?" for p in unreachable)
    if "gradle" in needed and not build.get("success") and needed == ["gradle"]:
        return "FAIL", _build_fail_reason(build)
    if "gradle" in needed and needed == ["gradle"]:
        return ("PASS", "构建成功") if build.get("success") else ("FAIL", _build_fail_reason(build))

    if runtime.get("crash"):
        return "FAIL", _runtime_fail_reason(runtime, "logcat 出现 FATAL/Crash")
    if runtime.get("anr"):
        return "FAIL", _runtime_fail_reason(runtime, "logcat 出现 ANR")
    if "MissingBinding" in (runtime.get("logcat") or "") or "UnsatisfiedDependency" in (runtime.get("logcat") or ""):
        return "FAIL", "发现 Hilt/Dagger 绑定缺失"
    if "Resources$NotFoundException" in (runtime.get("logcat") or ""):
        return "FAIL", "运行时资源缺失"

    if "ui_tree" in needed:
        nodes = runtime.get("ui_nodes") or []
        target = raw.get("target") or ""
        if target and target not in {"root", ""}:
            node = find_target_node(nodes, target)
            if node is None:
                runtime["ui_mismatch"] = True
                return "FAIL", f"UI 树中找不到目标控件 {target}"
            if not node.get("visible"):
                runtime["ui_mismatch"] = True
                return "FAIL", f"目标控件不可见: {target}"
        # 粗检：可点击节点面积为 0 视为异常；重叠只在双方都有文本时提示失败。
        clickable = [n for n in nodes if n.get("clickable")]
        for i, a in enumerate(clickable):
            for b in clickable[i + 1 :]:
                if a.get("text") and b.get("text") and overlapping(a, b) and a.get("text") != b.get("text"):
                    runtime["ui_mismatch"] = True
                    return "FAIL", f"关键控件重叠: {a.get('text')} / {b.get('text')}"

    if "screenshot" in needed and not runtime.get("screenshot_ok"):
        return "PARTIAL", "截图缺失，禁止判 PASS"

    return "PASS", "同一次运行窗口内证据齐全，未发现禁止异常"
