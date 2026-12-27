"""report_tool：把裁决和证据路径渲染成人类可读的 Markdown。

决策：报告必须带可复制的复现命令。FAIL/PARTIAL 如果只能看结论、不能一键重跑，
开发者无法判断是工具误报还是真缺陷。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def render_markdown(verdict: dict[str, Any], evidence_dir: Path, extra: dict[str, Any] | None = None) -> str:
    extra = extra or {}
    status = verdict.get("status")
    status_label = f"**{status}**"
    if status == "FAIL":
        status_label = "**FAIL（阻塞）**"
    lines = [
        f"# DVL 验收报告 `{verdict.get('run_id', '')}`",
        "",
        f"- 结论: {status_label}",
        f"- 模式: `{verdict.get('mode') or extra.get('mode') or 'offline'}`",
        f"- 阻塞类型: `{verdict.get('blocker_type')}`",
        f"- 轮次: {verdict.get('round')}",
        f"- 下一步: `{verdict.get('next_action')}`",
        f"- 错误指纹: `{verdict.get('error_signature_hash')}`",
        f"- Diff 指纹: `{verdict.get('diff_fingerprint')}`",
        "",
    ]
    fail_checks = [
        check
        for check in (verdict.get("checks") or [])
        if (check.get("result") or check.get("status")) == "FAIL"
    ]
    if fail_checks:
        lines.extend(["## 阻塞 FAIL 项", ""])
        for check in fail_checks:
            lines.append(f"> **FAIL（阻塞）** `{check.get('id')}` — {check.get('requirement')}")
            lines.append(f"> 原因: {check.get('reason')}")
            lines.append(">")
        lines.append("")
    gate = verdict.get("gate") or extra.get("gate")
    if gate:
        lines.extend(
            [
                f"- 门禁: `{'PASS' if gate.get('passed') else 'FAIL'}`",
                "",
            ]
        )
    if verdict.get("summary"):
        lines.extend([f"- 摘要: {verdict.get('summary')}", ""])
    lines.extend(
        [
            "## 复现命令",
            "",
            "```bash",
            verdict.get("repro_command") or extra.get("repro_command") or "# 无",
            "```",
            "",
            "## 逐项核对",
            "",
        ]
    )
    for check in verdict.get("checks") or []:
        result = check.get("result") or check.get("status")
        heading = f"{check.get('id')} — {result}"
        if result == "FAIL":
            heading = f"**FAIL（阻塞）** {check.get('id')}"
        lines.append(f"### {heading}")
        lines.append("")
        lines.append(f"- 要求: {check.get('requirement')}")
        lines.append(f"- 证据类型: {', '.join(check.get('evidence_type') or [])}")
        lines.append(f"- 原因: {check.get('reason')}")
        if result in {"FAIL", "PARTIAL", "BLOCKED", "WARN"}:
            lines.append(f"- 修复方案: {check.get('fix_plan') or '根据原因定位失败点后重跑验收。'}")
            lines.append(f"- 修复方法: {check.get('fix_method') or '按原因中的原始报错修改对应代码或环境。'}")
            lines.append(f"- 修复路径: {check.get('fix_path') or '见证据目录和复现命令。'}")
        lines.append("")

    notes = verdict.get("notes") or extra.get("notes") or []
    if notes:
        lines.append("## 说明")
        lines.append("")
        for note in notes:
            lines.append(f"- {note}")
        lines.append("")

    repair = verdict.get("repair") or extra.get("repair")
    if repair:
        lines.extend(_render_repair_sections(repair))

    lines.append("## 证据目录")
    lines.append("")
    lines.append(f"- `{evidence_dir}`")
    runtime = evidence_dir / "05_runtime_evidence"
    if runtime.exists():
        for path in sorted(runtime.rglob("*")):
            if path.is_file():
                lines.append(f"- `{path}`")
    lines.append("")
    return "\n".join(lines)


def _render_repair_sections(repair: dict[str, Any]) -> list[str]:
    lines = [
        "## 自主修复",
        "",
        "- 执行者: 当前对话 Agent",
        "- DVL 未拉起独立修复进程",
        f"- 修复说明: `{repair.get('brief_path') or ''}`",
        "",
        "### 已修复",
        "",
    ]
    fixed = repair.get("fixed") or []
    if not fixed:
        lines.append("- 无")
    for item in fixed:
        lines.append(
            f"- `{item.get('id')}` {item.get('summary') or ''} "
            f"（尝试 {item.get('attempts')} 次）"
        )
    lines.extend(["", "### 未修复", ""])
    unfixed = repair.get("unfixed") or []
    if not unfixed:
        lines.append("- 无")
    for item in unfixed:
        reason = item.get("reason") or "仍未清除"
        if reason in {"修复后问题仍在", "still broken"}:
            reason = "仍未清除"
        lines.append(
            f"- `{item.get('id')}` {item.get('summary') or ''} "
            f"（已尝试 {item.get('attempts')} 次，{reason}）"
        )
    pending = repair.get("pending") or []
    lines.extend(["", "### 待当前 Agent 修复", ""])
    if not pending:
        lines.append("- 无")
    for item in pending:
        lines.append(
            f"- `{item.get('id')}` {item.get('summary') or ''} "
            f"文件: {item.get('file') or '见报告'} "
            f"错误: {item.get('detail') or item.get('summary') or ''}"
        )
    if repair.get("brief"):
        lines.extend(["", "### 修复说明", ""])
        lines.append("请当前对话 Agent 按下面说明一次修一个问题，然后重新跑验收和门禁。")
        lines.append("")
        lines.append("```")
        lines.append(str(repair.get("brief")).rstrip())
        lines.append("```")
    lines.extend(["", "### 高风险修复", ""])
    high_risk = repair.get("high_risk") or []
    if repair.get("high_risk_happened") or high_risk:
        lines.append("- 发生过高风险修复: 是")
        for item in high_risk:
            kinds = ", ".join(
                f"{entry.get('kind')}:{entry.get('path')}" for entry in (item.get("items") or [])
            )
            lines.append(f"- `{item.get('problem_id')}` {item.get('summary') or ''} — {kinds}")
    else:
        lines.append("- 发生过高风险修复: 否")
        lines.append("- 无")
    lines.append("")
    return lines
