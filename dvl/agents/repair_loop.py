"""Online L2/L3 repair brief for the current host agent.

Decision: DVL does not spawn a separate repair CLI and does not contain a model.
It finds the problems, writes a brief, and leaves the edits to the agent already
in the user's dialog. After that agent edits, verification is rerun.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from dvl.models import ChangeScope
from dvl.safety import is_protected_path
from dvl.tools.fix_advice import FILE_LINE_RE, extract_gradle_errors

MAX_ATTEMPTS_PER_PROBLEM = 3

HIGH_RISK_KINDS = (
    "manifest_permission",
    "signing",
    "obfuscation",
    "database_migration",
    "cross_module_deletion",
)

COMPILE_LINE_RE = re.compile(
    r"^(?:e:\s+)?(?:file://)?(?P<file>(?:[A-Za-z]:)?[^:\s]+\.(?:kt|java|xml))"
    r"(?::(?P<line>\d+))?(?::\d+)?\s*:?\s*(?P<msg>.+)$",
    re.I,
)


def problem_id(*parts: str) -> str:
    blob = "|".join(p.strip() for p in parts if p)
    return hashlib.sha256(blob.encode("utf-8", "replace")).hexdigest()[:12]


def extract_problems(verdict: dict[str, Any], state_dir: Path) -> list[dict[str, Any]]:
    problems: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(item: dict[str, Any]) -> None:
        pid = item["id"]
        if pid in seen:
            return
        seen.add(pid)
        problems.append(item)

    build = _read_json(state_dir / "03_build_evidence.json")
    log = _full_build_log(state_dir, build)
    if not build.get("success"):
        compiler_errors = list(build.get("compiler_errors") or extract_gradle_errors(log, limit=40))
        for line in compiler_errors:
            parsed = _parse_compile_line(line)
            add(
                {
                    "id": problem_id("compile", parsed.get("file") or "", str(parsed.get("line") or ""), parsed.get("msg") or line),
                    "kind": "compile",
                    "summary": parsed.get("msg") or line,
                    "file": parsed.get("file"),
                    "line": parsed.get("line"),
                    "detail": line,
                    "high_risk_hint": classify_high_risk_text(line + " " + str(parsed.get("file") or "")),
                }
            )
        if not compiler_errors:
            add(
                {
                    "id": problem_id("compile", "build-failed"),
                    "kind": "compile",
                    "summary": "增量构建失败",
                    "file": None,
                    "line": None,
                    "detail": (log or "")[-2000:],
                    "high_risk_hint": [],
                }
            )

    static_rules = _read_json(state_dir / "02_static_rules.json")
    for finding in static_rules.get("blocking") or []:
        path = str(finding.get("path") or "")
        message = str(finding.get("message") or finding.get("rule") or "static rule")
        add(
            {
                "id": problem_id("static", path, message),
                "kind": "static",
                "summary": message,
                "file": path or None,
                "line": finding.get("line"),
                "detail": f"{path}: {message}",
                "high_risk_hint": classify_high_risk_text(path + " " + message),
            }
        )

    for check in verdict.get("checks") or []:
        if str(check.get("result")) != "FAIL":
            continue
        check_id = str(check.get("id") or "check")
        evidence_type = list(check.get("evidence_type") or [])
        if check_id in {"build", "sync-build", "gate"}:
            continue
        # Compile failures are already listed from the build log. The matching
        # gradle check is the same problem, not a second one.
        if not build.get("success") and evidence_type == ["gradle"]:
            continue
        reason = str(check.get("reason") or check.get("requirement") or check_id)
        add(
            {
                "id": problem_id("check", check_id, reason),
                "kind": "check",
                "summary": reason,
                "file": None,
                "line": None,
                "detail": reason,
                "high_risk_hint": classify_high_risk_text(reason),
            }
        )
    return problems


def classify_high_risk_text(text: str) -> list[str]:
    lowered = (text or "").lower()
    hits: list[str] = []
    if "uses-permission" in lowered or "manifest" in lowered and "permission" in lowered:
        hits.append("manifest_permission")
    if any(token in lowered for token in ("signing", "keystore", ".jks", ".keystore")):
        hits.append("signing")
    if any(token in lowered for token in ("proguard", "obfuscat", "r8", "minify")):
        hits.append("obfuscation")
    if any(token in lowered for token in ("migration", "schema")):
        hits.append("database_migration")
    return hits


def classify_high_risk_repair(
    project_root: Path,
    before: dict[str, str],
    after: dict[str, str],
    scope: ChangeScope | None = None,
) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    before_paths = set(before)
    after_paths = set(after)
    deleted = sorted(before_paths - after_paths)
    changed = sorted(p for p in after_paths if before.get(p) != after.get(p))

    original_modules = {_module_of(f.path) for f in (scope.files if scope else []) if f.path}
    for path in deleted:
        kinds = classify_high_risk_path(path, deleted=True)
        module = _module_of(path)
        if original_modules and module not in original_modules:
            kinds.append("cross_module_deletion")
        elif len({_module_of(p) for p in deleted}) > 1:
            kinds.append("cross_module_deletion")
        for kind in dict.fromkeys(kinds):
            findings.append({"kind": kind, "path": path, "action": "deleted"})

    for path in changed:
        content = after.get(path) or ""
        previous = before.get(path) or ""
        kinds = classify_high_risk_path(path, deleted=False)
        delta = _changed_text(previous, content)
        kinds.extend(classify_high_risk_text(path + "\n" + delta))
        if path.lower().endswith("androidmanifest.xml") and (
            "uses-permission" in delta.lower() or "android:permission" in delta.lower()
        ):
            kinds.append("manifest_permission")
        for kind in dict.fromkeys(kinds):
            if kind in HIGH_RISK_KINDS:
                findings.append({"kind": kind, "path": path, "action": "modified"})
    return findings


def classify_high_risk_path(path: str, deleted: bool) -> list[str]:
    lowered = path.replace("\\", "/").lower()
    hits: list[str] = []
    if is_protected_path(path) or any(token in lowered for token in ("signing", "keystore", ".jks")):
        hits.append("signing")
    if any(token in lowered for token in ("proguard", "r8", "obfuscat")):
        hits.append("obfuscation")
    if any(token in lowered for token in ("migration", "schema")):
        hits.append("database_migration")
    if deleted and lowered.endswith((".kt", ".java", ".xml")):
        # Deletion is classified with module context by the caller.
        pass
    return hits


def snapshot_sources(project_root: Path) -> dict[str, str]:
    files: dict[str, str] = {}
    for path in project_root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(project_root).as_posix()
        if rel.startswith((".git/", ".dvl/", ".gradle/", "build/", ".idea/")) or "/build/" in rel:
            continue
        if path.suffix.lower() not in {".kt", ".java", ".xml", ".gradle", ".kts", ".pro", ".properties"}:
            continue
        try:
            files[rel] = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    return files


def should_prepare_repair_brief(mode: str, level: str, verdict: dict[str, Any], build: dict[str, Any] | None = None) -> bool:
    if mode != "online":
        return False
    if level not in {"L2", "L3"}:
        return False
    if verdict.get("status") != "FAIL":
        return False
    if (build or {}).get("blocked_env"):
        return False
    if verdict.get("blocker_type") in {"ENV_GRADLE", "ENV_DEVICE"}:
        return False
    return True


def prepare_host_repair(
    *,
    project_root: Path,
    state_dir: Path,
    verdict: dict[str, Any],
    scope: ChangeScope,
    level: str,
    max_attempts: int = MAX_ATTEMPTS_PER_PROBLEM,
) -> tuple[dict[str, Any], dict[str, Any]]:
    previous = _read_json(state_dir / "l2_l3_repair.json")
    current_problems = extract_problems(verdict, state_dir) if verdict.get("status") == "FAIL" else []
    current_ids = {p["id"] for p in current_problems}
    previous_pending = list(previous.get("pending") or [])
    previous_ids = {p["id"] for p in previous_pending}
    attempts = dict(previous.get("attempt_counts") or {})
    fixed = list(previous.get("fixed") or [])
    unfixed = list(previous.get("unfixed") or [])
    high_risk = list(previous.get("high_risk") or [])
    fixed_ids = {item["id"] for item in fixed}
    unfixed_ids = {item["id"] for item in unfixed}

    before = previous.get("source_snapshot") or {}
    after = snapshot_sources(project_root)
    attempts_log = list(previous.get("attempts") or [])
    if before:
        detected = classify_high_risk_repair(project_root, before, after, scope)
        if detected:
            high_risk.append(
                {
                    "problem_id": (previous.get("current_problem") or {}).get("id"),
                    "summary": (previous.get("current_problem") or {}).get("summary"),
                    "items": detected,
                }
            )

    if previous_pending:
        for item in previous_pending:
            pid = item["id"]
            if pid in current_ids or pid in fixed_ids or pid in unfixed_ids:
                continue
            record = {
                "id": pid,
                "summary": item.get("summary"),
                "file": item.get("file"),
                "line": item.get("line"),
                "kind": item.get("kind"),
                "attempts": int(attempts.get(pid) or 0) + 1,
                "reason": "当前对话 Agent 修复后问题已清除",
            }
            fixed.append(record)
            fixed_ids.add(pid)

        for problem in current_problems:
            pid = problem["id"]
            if pid not in previous_ids or pid in unfixed_ids or pid in fixed_ids:
                continue
            attempts[pid] = int(attempts.get(pid) or 0) + 1
            if attempts[pid] >= max_attempts:
                unfixed.append(
                    {
                        "id": pid,
                        "summary": problem.get("summary"),
                        "file": problem.get("file"),
                        "line": problem.get("line"),
                        "kind": problem.get("kind"),
                        "attempts": attempts[pid],
                        "reason": "仍未清除",
                    }
                )
                unfixed_ids.add(pid)

    pending = [
        problem
        for problem in current_problems
        if problem["id"] not in unfixed_ids and problem["id"] not in fixed_ids
    ]
    current_problem = pending[0] if pending else None
    if before:
        newly_fixed = [
            item
            for item in fixed
            if item.get("id") in previous_ids and item.get("id") not in {entry.get("id") for entry in (previous.get("fixed") or [])}
        ]
        target = (previous.get("current_problem") or {})
        problem_id = target.get("id")
        attempts_log.append(
            {
                "n": len(attempts_log) + 1,
                "problem_id": problem_id,
                "fixed": (newly_fixed[0].get("summary") if newly_fixed else None)
                or target.get("summary")
                or "本次修复尝试",
                "cleared": bool(newly_fixed),
                "diff": source_diff(before, after),
            }
        )
    brief = build_repair_brief(
        level=level,
        pending=pending,
        current_problem=current_problem,
        max_attempts=max_attempts,
        attempts=attempts,
        build_log_path=str(state_dir / "03_build_log.txt"),
        compiler_errors=list((_read_json(state_dir / "03_build_evidence.json").get("compiler_errors") or [])),
    )
    brief_path = state_dir / "repair_brief.md"
    brief_path.write_text(brief, encoding="utf-8")

    summary: dict[str, Any] = {
        "enabled": True,
        "spawned": False,
        "host_agent": True,
        "level": level,
        "fixed": fixed,
        "unfixed": unfixed,
        "pending": pending,
        "current_problem": current_problem,
        "attempt_counts": attempts,
        "attempts": attempts_log,
        "high_risk": high_risk,
        "high_risk_happened": bool(high_risk),
        "brief_path": str(brief_path),
        "brief": brief,
        "source_snapshot": after,
        "max_attempts": max_attempts,
    }
    (state_dir / "l2_l3_repair.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    current = dict(verdict)
    current["repair"] = summary
    notes = list(current.get("notes") or [])
    notes.append(_repair_note(summary))
    current["notes"] = notes
    return current, summary


def build_repair_brief(
    *,
    level: str,
    pending: list[dict[str, Any]],
    current_problem: dict[str, Any] | None,
    max_attempts: int,
    attempts: dict[str, int],
    build_log_path: str,
    compiler_errors: list[str],
) -> str:
    lines = [
        "# DVL 修复说明（交给当前对话 Agent）",
        "",
        "DVL 没有拉起另一个修复进程，也不会假装已经改过代码。",
        "请由当前对话里的这个 Agent 修改业务代码。",
        "一次只修一个问题。每个问题最多尝试 3 次。",
        "修完当前问题后，重新执行：",
        "",
        "```bash",
        f"dvl verify --mode online --level {level}",
        "dvl status",
        "dvl gate",
        "```",
        "",
        "`dvl gate` 退出码不是 0 时，不能说完成。",
        "",
        f"完整构建日志: `{build_log_path}`",
        "",
        "## 编译错误",
        "",
    ]
    if compiler_errors:
        for line in compiler_errors:
            lines.append(f"- {line}")
    else:
        lines.append("- 无单独提取的编译错误，请看报告和构建日志。")
    lines.extend(["", "## 待修问题", ""])
    if not pending:
        lines.append("- 无")
    for index, problem in enumerate(pending, start=1):
        used = int(attempts.get(problem["id"]) or 0)
        marker = "当前先修" if current_problem and problem["id"] == current_problem["id"] else "随后再修"
        lines.append(f"### {index}. {marker}")
        lines.append("")
        lines.append(f"- id: `{problem.get('id')}`")
        lines.append(f"- 问题: {problem.get('summary')}")
        lines.append(f"- 文件: {problem.get('file') or '见报告'}")
        lines.append(f"- 行号: {problem.get('line') or '见报告'}")
        lines.append(f"- 编译/验收错误: {problem.get('detail') or problem.get('summary')}")
        lines.append(f"- 已尝试: {used} / {max_attempts}")
        lines.append("")
    if current_problem:
        lines.extend(
            [
                "## 当前指令",
                "",
                f"只修这一个问题：{current_problem.get('summary')}",
                f"文件：{current_problem.get('file') or '见报告'}",
                f"错误：{current_problem.get('detail') or current_problem.get('summary')}",
                "不要同时改其他问题。修完后重新跑验收。",
                "",
            ]
        )
    return "\n".join(lines)


def attach_repair_report_fields(verdict: dict[str, Any], summary: dict[str, Any] | None) -> dict[str, Any]:
    if not summary:
        return verdict
    verdict = dict(verdict)
    verdict["repair"] = summary
    return verdict


def _repair_note(summary: dict[str, Any]) -> str:
    high = "发生过高风险修复" if summary.get("high_risk_happened") else "没有发生高风险修复"
    pending = len(summary.get("pending") or [])
    return (
        f"修复由当前对话 Agent 执行，DVL 没有拉起独立修复进程。"
        f"已修复 {len(summary.get('fixed') or [])} 项，"
        f"未修复 {len(summary.get('unfixed') or [])} 项，"
        f"待修 {pending} 项，{high}。"
        f"修复说明: {summary.get('brief_path')}"
    )


def _parse_compile_line(line: str) -> dict[str, Any]:
    match = COMPILE_LINE_RE.search(line.strip())
    if match:
        return {
            "file": match.group("file"),
            "line": int(match.group("line")) if match.group("line") else None,
            "msg": match.group("msg").strip(),
        }
    file_line = FILE_LINE_RE.search(line)
    return {
        "file": file_line.group(1) if file_line else None,
        "line": int(file_line.group(2)) if file_line else None,
        "msg": line.strip(),
    }


def _full_build_log(state_dir: Path, build: dict[str, Any]) -> str:
    log_path = state_dir / "03_build_log.txt"
    if log_path.is_file():
        return log_path.read_text(encoding="utf-8", errors="replace")
    return str(build.get("log") or "")


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _module_of(path: str) -> str:
    parts = path.replace("\\", "/").split("/")
    return parts[0] if parts else path


def source_diff(before: dict[str, str], after: dict[str, str]) -> str:
    chunks: list[str] = []
    for path in sorted(set(before) | set(after)):
        old = (before.get(path) or "").splitlines(keepends=True)
        new = (after.get(path) or "").splitlines(keepends=True)
        if old == new:
            continue
        chunks.extend(
            difflib.unified_diff(old, new, fromfile=f"a/{path}", tofile=f"b/{path}")
        )
    return "".join(chunks)


def _changed_text(before: str, after: str) -> str:
    if before == after:
        return ""
    before_lines = before.splitlines()
    after_lines = after.splitlines()
    changed = [line for line in after_lines if line not in before_lines]
    return "\n".join(changed) if changed else after
