"""Online L2/L3 repair loop: one problem at a time, at most 3 attempts each.

Decision: verification stays independent. The repair agent only edits code.
DVL then re-runs the same evidence pipeline. High-risk repairs are recorded,
never folded into ordinary fixes.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from dvl.agents.repair_agent import RepairFn, resolve_current_model, spawn_repair_agent
from dvl.agents.repair_login import LoginWaitFn, build_login_prompt, is_interactive_terminal, wait_for_repair_login
from dvl.models import ChangeScope
from dvl.runner import CommandRunner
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


def should_spawn_repair(mode: str, level: str, verdict: dict[str, Any], build: dict[str, Any] | None = None) -> bool:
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


def run_repair_loop(
    *,
    project_root: Path,
    state_dir: Path,
    verdict: dict[str, Any],
    scope: ChangeScope,
    level: str,
    agent_model: str | None,
    repair_fn: RepairFn | None,
    reverify,
    max_attempts: int = MAX_ATTEMPTS_PER_PROBLEM,
    login_wait_fn: LoginWaitFn | None = None,
    runner: CommandRunner | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    model_info = resolve_current_model(agent_model)
    summary: dict[str, Any] = {
        "enabled": True,
        "level": level,
        "model": model_info["model"],
        "model_source": model_info["source"],
        "fixed": [],
        "unfixed": [],
        "high_risk": [],
        "attempts": [],
        "spawned": 0,
        "login": {
            "required": False,
            "completed": True,
            "cancelled": False,
            "prompt": "",
            "interactive": is_interactive_terminal(),
        },
        "started": True,
    }
    current = verdict
    unfixed_ids: set[str] = set()
    login_blocked = False
    login_waits = 0

    while current.get("status") == "FAIL" and not login_blocked:
        problems = extract_problems(current, state_dir)
        pending = [p for p in problems if p["id"] not in unfixed_ids and p["id"] not in {x["id"] for x in summary["fixed"]}]
        if not pending:
            break
        problem = pending[0]
        cleared = False
        last_reason = "修复后问题仍在"
        attempt = 0
        while attempt < max_attempts:
            attempt += 1
            before = snapshot_sources(project_root)
            build = _read_json(state_dir / "03_build_evidence.json")
            request = {
                "project": str(project_root),
                "state_dir": str(state_dir),
                "level": level,
                "attempt": attempt,
                "max_attempts": max_attempts,
                "model": model_info["model"],
                "model_source": model_info["source"],
                "problem": problem,
                "build_log_path": str(state_dir / "03_build_log.txt"),
                "compiler_errors": list(build.get("compiler_errors") or extract_gradle_errors(_full_build_log(state_dir, build))),
                "scope_files": [f.path for f in scope.files],
            }
            spawn = repair_fn or (lambda req: spawn_repair_agent(req, runner=runner))
            result = spawn(request)
            if result.get("login_required"):
                login_result = _handle_login_required(
                    result=result,
                    login_wait_fn=login_wait_fn,
                    runner=runner,
                    summary=summary,
                )
                if login_result.get("ok"):
                    login_waits += 1
                    if login_waits > 3:
                        login_blocked = True
                        summary["login"]["completed"] = False
                        last_reason = "修复未开始，因为登录没有完成"
                        break
                    attempt -= 1
                    continue
                login_blocked = True
                last_reason = "修复未开始，因为登录没有完成"
                break
            summary["spawned"] += 1 if result.get("spawned", True) else 0
            after = snapshot_sources(project_root)
            high_risk = classify_high_risk_repair(project_root, before, after, scope)
            attempt_record = {
                "problem_id": problem["id"],
                "attempt": attempt,
                "spawned": bool(result.get("spawned", True)),
                "ok": bool(result.get("ok")),
                "model": result.get("model", model_info["model"]),
                "model_source": result.get("model_source", model_info["source"]),
                "reason": result.get("reason"),
                "high_risk": high_risk,
            }
            summary["attempts"].append(attempt_record)
            if high_risk:
                summary["high_risk"].append(
                    {
                        "problem_id": problem["id"],
                        "attempt": attempt,
                        "summary": problem.get("summary"),
                        "items": high_risk,
                    }
                )
            current = reverify()
            remaining_ids = {p["id"] for p in extract_problems(current, state_dir)}
            if current.get("status") == "PASS" or problem["id"] not in remaining_ids:
                cleared = True
                last_reason = "问题已清除"
                break
            last_reason = result.get("reason") or "修复后问题仍在"
            if not result.get("spawned", True):
                # No CLI / spawn failed: still counts as an attempt, then retry until 3.
                continue
        if login_blocked:
            summary["started"] = False
            remaining = extract_problems(current, state_dir)
            for item in remaining:
                if item["id"] in {x["id"] for x in summary["fixed"]}:
                    continue
                summary["unfixed"].append(
                    {
                        "id": item["id"],
                        "summary": item.get("summary"),
                        "file": item.get("file"),
                        "line": item.get("line"),
                        "kind": item.get("kind"),
                        "attempts": 0,
                        "reason": "修复未开始，因为登录没有完成",
                    }
                )
            break
        record = {
            "id": problem["id"],
            "summary": problem.get("summary"),
            "file": problem.get("file"),
            "line": problem.get("line"),
            "kind": problem.get("kind"),
            "attempts": attempt,
            "reason": last_reason,
        }
        if cleared:
            summary["fixed"].append(record)
        else:
            summary["unfixed"].append(record)
            unfixed_ids.add(problem["id"])

    summary["high_risk_happened"] = bool(summary["high_risk"])
    (state_dir / "l2_l3_repair.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    current = dict(current)
    current["repair"] = summary
    notes = list(current.get("notes") or [])
    notes.append(_repair_note(summary))
    current["notes"] = notes
    return current, summary


def attach_repair_report_fields(verdict: dict[str, Any], summary: dict[str, Any] | None) -> dict[str, Any]:
    if not summary:
        return verdict
    verdict = dict(verdict)
    verdict["repair"] = summary
    return verdict


def _repair_note(summary: dict[str, Any]) -> str:
    login = summary.get("login") or {}
    if login.get("required") and not login.get("completed"):
        return "修复未开始，因为登录没有完成。问题没有被修复。"
    high = "发生过高风险修复" if summary.get("high_risk_happened") else "没有发生高风险修复"
    return (
        f"自主修复: 已修复 {len(summary.get('fixed') or [])} 项，"
        f"未修复 {len(summary.get('unfixed') or [])} 项，{high}。"
    )


def _handle_login_required(
    *,
    result: dict[str, Any],
    login_wait_fn: LoginWaitFn | None,
    runner: CommandRunner | None,
    summary: dict[str, Any],
) -> dict[str, Any]:
    interactive = is_interactive_terminal()
    prompt = build_login_prompt(
        cli=result.get("cli"),
        interactive=interactive,
        rerun_required=False,
    )
    summary["login"] = {
        "required": True,
        "completed": False,
        "cancelled": False,
        "prompt": prompt,
        "interactive": interactive,
        "cli": result.get("cli"),
    }
    waiter = login_wait_fn or (
        lambda ctx: wait_for_repair_login(ctx, runner=runner, interactive=interactive)
    )
    waited = waiter(
        {
            "cli": result.get("cli"),
            "prompt": prompt,
            "interactive": interactive,
            "rerun_required": False,
        }
    )
    summary["login"]["prompt"] = waited.get("prompt") or prompt
    summary["login"]["interactive"] = bool(waited.get("interactive", interactive))
    if waited.get("ok"):
        summary["login"]["completed"] = True
        summary["login"]["cancelled"] = False
        return waited
    summary["login"]["completed"] = False
    summary["login"]["cancelled"] = bool(waited.get("cancelled"))
    summary["started"] = False
    return waited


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


def _changed_text(before: str, after: str) -> str:
    if before == after:
        return ""
    before_lines = before.splitlines()
    after_lines = after.splitlines()
    changed = [line for line in after_lines if line not in before_lines]
    return "\n".join(changed) if changed else after
