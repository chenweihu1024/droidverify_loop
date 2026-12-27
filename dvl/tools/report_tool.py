"""report_tool：把裁决和证据路径渲染成人类可读的 Markdown。

决策：报告先写阻塞问题出在哪里，再写每次修复尝试和代码 diff，最后写结论。
同一逻辑检查只出现一次。FAIL 项保持标出。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def unique_checks(checks: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for check in checks or []:
        key = str(check.get("requirement") or check.get("id") or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(check)
    return unique


def render_markdown(verdict: dict[str, Any], evidence_dir: Path, extra: dict[str, Any] | None = None) -> str:
    extra = extra or {}
    status = verdict.get("status")
    status_label = f"**{status}**"
    if status == "FAIL":
        status_label = "**FAIL（阻塞）**"
    checks = unique_checks(verdict.get("checks") or [])
    fail_checks = [
        check
        for check in checks
        if (check.get("result") or check.get("status")) == "FAIL"
    ]
    lines = [
        f"# DVL 验收报告 `{verdict.get('run_id', '')}`",
        "",
        "## 阻塞问题",
        "",
    ]
    if fail_checks:
        lines.extend(["## 阻塞 FAIL 项", ""])
        for check in fail_checks:
            lines.append(f"> **FAIL（阻塞）** `{check.get('id')}` — {check.get('requirement')}")
            lines.append(f"> 原因: {check.get('reason')}")
            if check.get("fix_path"):
                lines.append(f"> 位置: {check.get('fix_path')}")
            lines.append(">")
        advised = next(
            (
                check
                for check in fail_checks
                if check.get("fix_plan") or check.get("fix_method") or check.get("fix_path")
            ),
            fail_checks[0],
        )
        lines.append(f"- 修复方案: {advised.get('fix_plan') or '根据原因定位失败点后重跑验收。'}")
        lines.append(f"- 修复方法: {advised.get('fix_method') or '按原因中的原始报错修改对应代码或环境。'}")
        paths = [str(check.get("fix_path")) for check in fail_checks if check.get("fix_path")]
        lines.append(f"- 修复路径: {paths[0] if paths else '见证据目录和复现命令。'}")
        for extra_path in paths[1:]:
            if extra_path not in paths[0]:
                lines.append(f"- 修复路径: {extra_path}")
        lines.append("")
    elif status in {"PARTIAL", "BLOCKED"}:
        lines.append(f"- 本次结论是 `{status}`，阻塞类型 `{verdict.get('blocker_type')}`。")
        if verdict.get("summary"):
            lines.append(f"- {verdict.get('summary')}")
        lines.append("")
    else:
        lines.append("- 本次没有阻塞 FAIL 项。")
        lines.append("")

    repair = verdict.get("repair") or extra.get("repair")
    lines.extend(["## 修复尝试", ""])
    attempts = list((repair or {}).get("attempts") or [])
    if not attempts:
        lines.append("- 无")
        lines.append("")
    for attempt in attempts:
        lines.append(f"### 第 {attempt.get('n')} 次")
        lines.append("")
        lines.append(f"- 修了什么: {attempt.get('fixed') or '本次修复尝试'}")
        lines.append(f"- 结果: {'问题已清除' if attempt.get('cleared') else '问题仍在'}")
        lines.append("")
        lines.append("```diff")
        diff = str(attempt.get("diff") or "").rstrip()
        lines.append(diff or "# 本次没有代码改动")
        lines.append("```")
        lines.append("")

    if repair:
        lines.extend(_render_repair_status(repair))

    other_checks = [
        check
        for check in checks
        if (check.get("result") or check.get("status")) != "FAIL"
    ]
    if other_checks:
        lines.extend(["## 其他核对", ""])
        for check in other_checks:
            result = check.get("result") or check.get("status")
            lines.append(f"### {check.get('id')} — {result}")
            lines.append("")
            lines.append(f"- 要求: {check.get('requirement')}")
            lines.append(f"- 原因: {check.get('reason')}")
            lines.append("")

    lines.extend(
        [
            "## 最终结论",
            "",
            f"- 结论: {status_label}",
            f"- 模式: `{verdict.get('mode') or extra.get('mode') or 'offline'}`",
            f"- 阻塞类型: `{verdict.get('blocker_type')}`",
            f"- 轮次: {verdict.get('round')}",
            f"- 下一步: `{verdict.get('next_action')}`",
        ]
    )
    gate = verdict.get("gate") or extra.get("gate")
    if gate:
        lines.append(f"- 门禁: `{'PASS' if gate.get('passed') else 'FAIL'}`")
    if verdict.get("summary"):
        lines.append(f"- 摘要: {verdict.get('summary')}")
    lines.extend(
        [
            "",
            "复现命令:",
            "",
            "```bash",
            verdict.get("repro_command") or extra.get("repro_command") or "# 无",
            "```",
            "",
        ]
    )
    notes = _unique_notes(verdict.get("notes") or extra.get("notes") or [])
    if notes:
        for note in notes:
            lines.append(f"- {note}")
        lines.append("")
    lines.append(f"- 证据目录: `{evidence_dir}`")
    lines.append("")
    return "\n".join(lines)


def _unique_notes(notes: list[Any]) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for note in notes:
        text = str(note)
        if text in seen:
            continue
        seen.add(text)
        unique.append(text)
    return unique


def _render_repair_status(repair: dict[str, Any]) -> list[str]:
    lines = [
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
