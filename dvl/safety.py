"""安全边界：默认禁止破坏性命令，以及签名/发布配置写入。

决策：验收工具的失败模式必须是“停下来报告”，而不是“清盘重来”。
因此危险命令在 runner 入口直接拒绝，L2 修复也不得碰签名与 release 配置。
"""

from __future__ import annotations

import os
from pathlib import Path

FORBIDDEN_SUBSTRINGS = (
    "rm -rf",
    "rm -fr",
    "mkfs",
    "dd if=",
)

# 这些路径一旦被改，可能把调试包变成不可发布或签错名的包。
PROTECTED_PATH_MARKERS = (
    "signing",
    "keystore",
    ".jks",
    ".keystore",
    "release.gradle",
    "proguard-rules.pro",
)


class SafetyError(RuntimeError):
    pass


def assert_safe_command(argv: list[str]) -> None:
    joined = " ".join(argv)
    lowered = joined.lower()
    for token in FORBIDDEN_SUBSTRINGS:
        if token in lowered:
            raise SafetyError(f"拒绝执行危险命令: {joined}")
    # 禁止对设备做与当前应用无关的数据擦除。
    if "pm" in argv and "clear" in argv:
        # 允许清当前包，由调用方保证包名；这里只拦 wipe / userdata。
        pass
    if any(x in argv for x in ("wipe", "userdata")) and "adb" in argv[0]:
        raise SafetyError(f"拒绝清空无关设备数据: {joined}")


def is_protected_path(path: str) -> bool:
    lowered = path.replace("\\", "/").lower()
    return any(marker in lowered for marker in PROTECTED_PATH_MARKERS)


def assert_write_allowed(project_root: Path, target: Path, allowed_files: set[str] | None) -> None:
    resolved = target.resolve()
    root = project_root.resolve()
    if root not in resolved.parents and resolved != root:
        raise SafetyError(f"拒绝写出项目目录: {resolved}")
    rel = os.path.relpath(resolved, root).replace("\\", "/")
    if is_protected_path(rel):
        raise SafetyError(f"拒绝修改签名/发布相关文件: {rel}")
    if allowed_files is not None and rel not in allowed_files:
        raise SafetyError(f"L2 只能改本次 Diff 内的文件: {rel}")
