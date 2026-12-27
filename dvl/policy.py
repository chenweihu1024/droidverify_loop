"""L1/L2/L3 放权。

决策：默认 L1 零代码修改。在线版 L2/L3 只写出修复说明，由当前对话 Agent 改代码。
离线配置工具版无论权限档都不改业务代码。高风险修复必须在报告里单独标出。
权限判断集中在这里，避免状态机各步骤各自“顺便改一下”。
"""

from __future__ import annotations

from dvl.models import ChangeScope
from dvl.safety import is_protected_path

HIGH_RISK_TAGS = {"MANIFEST_CHANGED"}
HIGH_RISK_PATH_HINTS = ("migration", "schema", "proguard", "signing")

# L2 只处理“编译器已经说清楚缺什么”的问题，不处理运行时逻辑猜测。
L2_WHITELIST_PATTERNS = (
    "error: cannot find symbol",
    "error: package",
    "does not exist",
    "Unresolved reference",
    "error: resource",
    "AAPT: error: resource",
    "Could not find",
    "Missing class",
)


def normalize_level(level: str | None, config_level: str) -> str:
    value = (level or config_level or "L1").upper()
    if value not in {"L1", "L2", "L3"}:
        raise ValueError(f"未知权限档: {value}")
    return value


def high_risk_change(scope: ChangeScope) -> list[str]:
    reasons = []
    if "MANIFEST_CHANGED" in scope.risk_tags:
        reasons.append("Manifest 变更可能涉及权限或组件导出")
    for f in scope.files:
        lowered = f.path.lower()
        if is_protected_path(f.path):
            reasons.append(f"触及签名/混淆/发布配置: {f.path}")
        if any(h in lowered for h in HIGH_RISK_PATH_HINTS):
            reasons.append(f"高风险路径: {f.path}")
        if f.category == "r8":
            reasons.append(f"R8/ProGuard 规则变更: {f.path}")
    return reasons


def l2_error_whitelisted(build_log: str) -> bool:
    return any(pat.lower() in (build_log or "").lower() for pat in L2_WHITELIST_PATTERNS)


def may_write_code(level: str) -> bool:
    return level == "L2"


def may_prepare_repair_brief(mode: str, level: str) -> bool:
    return mode == "online" and level in {"L2", "L3"}
