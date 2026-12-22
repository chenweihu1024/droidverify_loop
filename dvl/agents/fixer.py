"""L2 受限修复器。

决策：只修“编译器已经指出、且落在本次 Diff 文件里”的最小问题。
不猜测业务逻辑，不改 Manifest 权限，不改签名。修完必须重跑验收，而不是修完直接宣布成功。
"""

from __future__ import annotations

import re
from pathlib import Path

from dvl.models import ChangeScope
from dvl.policy import l2_error_whitelisted
from dvl.safety import assert_write_allowed

UNRESOLVED = re.compile(r"Unresolved reference[:\s]+(\w+)")
CANNOT_FIND = re.compile(r"cannot find symbol[\s\S]{0,80}symbol:\s+(?:class|variable)\s+(\w+)", re.I)
MISSING_IMPORT_HINT = re.compile(r"^import\s+([\w.]+)", re.M)


def apply_whitelist_fix(project_root: Path, scope: ChangeScope, build_log: str) -> dict:
    if not l2_error_whitelisted(build_log):
        return {"applied": False, "reason": "失败原因不在 L2 白名单（仅编译/依赖/资源缺失）"}

    allowed = {f.path for f in scope.files if f.status != "D"}
    symbols = UNRESOLVED.findall(build_log) + CANNOT_FIND.findall(build_log)
    if not symbols:
        return {"applied": False, "reason": "白名单命中但无法定位可自动补的符号"}

    symbol = symbols[0]
    # 在工程里找同名类型，且只向 Diff 文件补 import。
    fqn = _find_fqn(project_root, symbol)
    if not fqn:
        return {"applied": False, "reason": f"找不到符号 {symbol} 的定义，拒绝猜测"}

    for rel in sorted(allowed):
        path = project_root / rel
        if path.suffix not in {".kt", ".java"} or not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        if symbol not in text:
            continue
        if f"import {fqn}" in text:
            continue
        assert_write_allowed(project_root, path, allowed)
        new_text = _insert_import(text, fqn, java=path.suffix == ".java")
        path.write_text(new_text, encoding="utf-8")
        return {
            "applied": True,
            "file": rel,
            "fix": f"add import {fqn}",
            "symbol": symbol,
        }
    return {"applied": False, "reason": "Diff 文件中没有可安全插入 import 的位置"}


def _find_fqn(project_root: Path, symbol: str) -> str | None:
    for path in project_root.rglob("*"):
        if path.suffix not in {".kt", ".java"}:
            continue
        if ".dvl" in path.parts or "build" in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if re.search(rf"\b(class|object|interface)\s+{symbol}\b", text):
            pkg = ""
            m = re.search(r"^package\s+([\w.]+)", text, re.M)
            if m:
                pkg = m.group(1)
            return f"{pkg}.{symbol}" if pkg else symbol
    return None


def _insert_import(text: str, fqn: str, java: bool) -> str:
    line = f"import {fqn};" if java else f"import {fqn}"
    pkg = re.search(r"^package\s+[^\n]+", text, re.M)
    if pkg:
        idx = pkg.end()
        return text[:idx] + "\n\n" + line + text[idx:]
    return line + "\n" + text
