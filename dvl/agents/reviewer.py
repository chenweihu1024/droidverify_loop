"""高风险改动的只读复核。不改工程文件，只根据本次证据写复核记录。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dvl.models import ChangeScope

HIGH_RISK_TAGS = {
    "PROJECT_GRADLE_CHANGED",
    "DEPENDENCY_CHANGED",
    "MANIFEST_CHANGED",
    "MULTIPROCESS_OR_INIT",
}


def needs_independent_review(scope: ChangeScope) -> bool:
    return bool(HIGH_RISK_TAGS & set(scope.risk_tags))


def review_high_risk(
    project_root: Path,
    scope: ChangeScope,
    *,
    diff_fingerprint: str,
    build: dict[str, Any],
    manifest_judgment: dict[str, Any] | None,
    static_rules: dict[str, Any] | None,
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    tags = sorted(HIGH_RISK_TAGS & set(scope.risk_tags))
    files = [f.path for f in scope.files if HIGH_RISK_TAGS & set(f.risk_tags) or f.category in {"gradle", "manifest"}]

    if not build.get("success"):
        findings.append({"severity": "fail", "message": "高风险改动后增量构建未成功"})
    if "MANIFEST_CHANGED" in tags:
        judgment = manifest_judgment or {}
        if not judgment.get("available"):
            findings.append({"severity": "fail", "message": "Manifest 变更后没有合并产物可复核"})
        elif not judgment.get("launch_resolves"):
            findings.append({"severity": "fail", "message": judgment.get("reason") or "合并后启动组件无法解析"})
    if "PROJECT_GRADLE_CHANGED" in tags or "DEPENDENCY_CHANGED" in tags:
        if not build.get("success"):
            findings.append({"severity": "fail", "message": "工程级 Gradle 或依赖变更后构建失败"})
        for path in files:
            full = project_root / path
            if full.is_file() and path.endswith((".gradle", ".gradle.kts")):
                text = full.read_text(encoding="utf-8", errors="replace")
                if "minSdk" not in text and path.endswith(("app/build.gradle", "app/build.gradle.kts")):
                    findings.append({"severity": "warn", "message": f"{path} 未声明 minSdk，依赖升高时容易漏检"})
    if "MULTIPROCESS_OR_INIT" in tags:
        log_ok = bool(build.get("success"))
        if not log_ok:
            findings.append({"severity": "fail", "message": "Application 或多进程初始化变更后构建失败"})

    blocking_static = (static_rules or {}).get("blocking") or []
    for item in blocking_static:
        if item.get("rule") in {"manifest_exported", "manifest_intent", "manifest_permission", "sdk_break", "dependency", "r8_keep"}:
            findings.append({"severity": "fail", "message": item.get("message") or item.get("rule")})

    failed = any(item.get("severity") == "fail" for item in findings)
    return {
        "recorded": True,
        "reviewer": "dvl-reviewer",
        "read_only": True,
        "diff_fingerprint": diff_fingerprint,
        "high_risk": tags,
        "files": files,
        "findings": findings,
        "status": "fail" if failed else "pass",
    }
