"""在线版静态规则：扫本次改动里开发者常漏的 Android 问题。

这些规则在 `dvl verify --mode online` 里真正执行，命中即影响裁决。
只写在说明书里、运行时不跑的条目不算规则。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from dvl.models import ChangeScope

ID_DEF_RE = re.compile(r"""@\+?id/([A-Za-z_][\w.]*)""")
ID_REF_RE = re.compile(r"""(?:R\.id\.|@id/)([A-Za-z_][\w.]*)""")
LAYOUT_REF_RE = re.compile(r"""(?:R\.layout\.|@layout/)([A-Za-z_][\w.]*)""")
STRING_REF_RE = re.compile(r"""(?:R\.string\.|@string/)([A-Za-z_][\w.]*)""")
DRAWABLE_REF_RE = re.compile(r"""(?:R\.drawable\.|@drawable/)([A-Za-z_][\w.]*)""")
REGISTER_RE = re.compile(
    r"registerReceiver\s*\(|addObserver\s*\(|registerListener\s*\(|"
    r"addCallback\s*\(|bindService\s*\(|registerComponentCallbacks\s*\("
)
UNREGISTER_RE = re.compile(
    r"unregisterReceiver\s*\(|removeObserver\s*\(|unregisterListener\s*\(|"
    r"removeCallback\s*\(|unbindService\s*\(|unregisterComponentCallbacks\s*\("
)
MAIN_BLOCK_RE = re.compile(
    r"Thread\.sleep\s*\(|\.get\(\s*\)|runBlocking\s*\{|CountDownLatch\s*\(|LockSupport\.park"
)
INTENT_EXTRA_RE = re.compile(
    r"intent\.(?:getStringExtra|getParcelableExtra|getSerializableExtra|getBundleExtra)\s*\([^)]+\)\s*!!"
    r"|getIntent\(\)\.(?:getStringExtra|getParcelableExtra|getSerializableExtra)\s*\([^)]+\)\s*!!"
    r"|intent\.(?:extras|getStringExtra)\s*\([^)]+\)\.(?:length|isEmpty|trim)"
)
COROUTINE_LEAK_RE = re.compile(
    r"GlobalScope\.(?:launch|async)|CoroutineScope\s*\(\s*Dispatchers\.(?:Main|IO|Default)"
)
REFLECT_RE = re.compile(r"Class\.forName|Gson\s*\(|Moshi|kotlinx\.serialization|::class\.java")
MINIFY_RE = re.compile(r"minifyEnabled\s+true|isMinifyEnabled\s*=\s*true")
KEEP_RE = re.compile(r"-keep\b")
MIN_SDK_RE = re.compile(r"minSdk(?:Version)?\s*[= ]\s*(\d+)")
COMPILE_SDK_RE = re.compile(r"compileSdk(?:Version)?\s*[= ]\s*(\d+)")
DEP_NO_VERSION_RE = re.compile(
    r"""(?:implementation|api|kapt|ksp)\s*[\( ]\s*["']([A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+)["']"""
)
UNRESOLVED_HINT_RE = re.compile(r"\bTODO\(\)|FIXME_UNRESOLVED|UnresolvedReference")
SYNTAX_OPEN = {"(": ")", "[": "]", "{": "}"}


def run_online_rules(project_root: Path, scope: ChangeScope) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    resources = _index_resources(project_root)
    gradle_blob = _read_gradle_blob(project_root)
    minify = bool(MINIFY_RE.search(gradle_blob))
    keep_present = _has_keep_rules(project_root)

    for changed in scope.files:
        path = project_root / changed.path
        content = ""
        if path.is_file() and changed.status != "D":
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                content = ""
        findings.extend(_check_file(changed.path, content, changed.status, resources, minify, keep_present))

    findings.extend(_check_gradle_versions(project_root, scope, gradle_blob))
    blocking = [item for item in findings if item.get("severity") == "fail"]
    return {
        "ran": True,
        "findings": findings,
        "blocking": blocking,
        "ok": not blocking,
    }


def _check_file(
    rel: str,
    content: str,
    status: str,
    resources: dict[str, set[str]],
    minify: bool,
    keep_present: bool,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    lower = rel.replace("\\", "/").lower()
    if status == "D" or not content:
        return findings

    if lower.endswith((".kt", ".java")):
        mismatch = _unbalanced(content)
        if mismatch:
            findings.append(_fail("syntax", rel, f"括号或花括号不配对: {mismatch}"))
        if UNRESOLVED_HINT_RE.search(content):
            findings.append(_fail("unresolved", rel, "代码里留下了未完成或未解析的引用标记"))
        for match in ID_REF_RE.finditer(content):
            name = match.group(1)
            if name not in resources["id"]:
                findings.append(_fail("resource_id", rel, f"引用了不存在的资源 id: {name}"))
        for match in LAYOUT_REF_RE.finditer(content):
            name = match.group(1)
            if name not in resources["layout"]:
                findings.append(_fail("resource_name", rel, f"引用了不存在的 layout: {name}"))
        for match in STRING_REF_RE.finditer(content):
            name = match.group(1)
            if name not in resources["string"]:
                findings.append(_fail("resource_name", rel, f"引用了不存在的 string: {name}"))
        for match in DRAWABLE_REF_RE.finditer(content):
            name = match.group(1)
            if name not in resources["drawable"]:
                findings.append(_fail("resource_name", rel, f"引用了不存在的 drawable: {name}"))
        if REGISTER_RE.search(content) and not UNREGISTER_RE.search(content):
            findings.append(_fail("lifecycle", rel, "注册了监听或接收器，但同一文件没有对应的解除注册"))
        if MAIN_BLOCK_RE.search(content) and (
            "Activity" in content or "Fragment" in content or "onCreate" in content or "Dispatchers.Main" in content
        ):
            findings.append(_fail("main_thread", rel, "界面或主线程路径上出现阻塞调用"))
        if INTENT_EXTRA_RE.search(content):
            findings.append(_fail("intent_extra", rel, "对可能为空的 Intent extra 做了非空断言或直接取属性"))
        if COROUTINE_LEAK_RE.search(content) and "cancel(" not in content:
            findings.append(_fail("coroutine_leak", rel, "创建了未绑定生命周期的协程作用域，且没有 cancel"))
        if minify and REFLECT_RE.search(content) and not keep_present:
            findings.append(_fail("r8_keep", rel, "开启了 minify，代码走反射/序列化，但没有 keep 规则"))

    if lower.endswith(".xml"):
        if "/layout" in lower:
            for match in ID_REF_RE.finditer(content):
                name = match.group(1)
                if f"@+id/{name}" not in content and name not in resources["id"]:
                    findings.append(_fail("resource_id", rel, f"布局引用了不存在的 id: {name}"))
        if lower.endswith("androidmanifest.xml"):
            findings.extend(_check_manifest_source(rel, content))
    return findings


def _check_manifest_source(rel: str, content: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if "android.permission." in content and "<uses-permission" not in content and "uses-permission" not in content:
        # 权限字符串出现在注释以外却没有 uses-permission 时，后面再按组件扫。
        pass
    for block in re.finditer(r"<activity\b([^>]*)>(.*?)</activity>|<activity\b([^>]*)/>", content, re.S):
        attrs = (block.group(1) or "") + (block.group(3) or "")
        body = block.group(2) or ""
        has_filter = "intent-filter" in body
        exported = re.search(r'android:exported\s*=\s*"(true|false)"', attrs)
        if has_filter and exported is None:
            findings.append(_fail("manifest_exported", rel, "带 intent-filter 的 Activity 没有声明 android:exported"))
        if has_filter and "<action" not in body:
            findings.append(_fail("manifest_intent", rel, "intent-filter 缺少 action"))
        if "android.intent.category.LAUNCHER" in body and exported and exported.group(1) == "false":
            findings.append(_fail("manifest_exported", rel, "LAUNCHER Activity 被标成 exported=false，启动组件无法解析"))
    if re.search(r'android:name="android.permission.[^"]+"', content) and "<uses-permission" not in content:
        findings.append(_fail("manifest_permission", rel, "出现权限名，但没有 uses-permission 声明"))
    return findings


def _check_gradle_versions(project_root: Path, scope: ChangeScope, gradle_blob: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    gradle_changed = any(
        f.path.endswith((".gradle", ".gradle.kts", "libs.versions.toml")) for f in scope.files
    )
    if not gradle_changed:
        return findings
    min_sdk = MIN_SDK_RE.search(gradle_blob)
    compile_sdk = COMPILE_SDK_RE.search(gradle_blob)
    if min_sdk and compile_sdk and int(min_sdk.group(1)) > int(compile_sdk.group(1)):
        findings.append(_fail("sdk_break", "build.gradle", "minSdk 高于 compileSdk"))
    for changed in scope.files:
        if not changed.path.endswith((".gradle", ".gradle.kts")):
            continue
        path = project_root / changed.path
        text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() and ".gradle" not in path.parts else ""
        if "libs." in text or "libs.versions.toml" in gradle_blob:
            continue
        for match in DEP_NO_VERSION_RE.finditer(text):
            findings.append(_fail("dependency", changed.path, f"依赖缺少版本: {match.group(1)}"))
    return findings


def _index_resources(project_root: Path) -> dict[str, set[str]]:
    index = {"id": set(), "layout": set(), "string": set(), "drawable": set()}
    res_roots = list(project_root.glob("**/src/main/res"))
    for res in res_roots:
        if "build" in res.parts:
            continue
        for layout in res.glob("layout*/*.xml"):
            index["layout"].add(layout.stem)
            text = layout.read_text(encoding="utf-8", errors="replace")
            index["id"].update(ID_DEF_RE.findall(text))
        for values in res.glob("values*/*.xml"):
            text = values.read_text(encoding="utf-8", errors="replace")
            index["string"].update(re.findall(r'<string\s+name="([^"]+)"', text))
        for folder in res.glob("drawable*"):
            if folder.is_dir():
                for item in folder.iterdir():
                    if item.is_file():
                        index["drawable"].add(item.stem)
        for folder in res.glob("mipmap*"):
            if folder.is_dir():
                for item in folder.iterdir():
                    if item.is_file():
                        index["drawable"].add(item.stem)
    return index


def _is_gradle_scan_file(path: Path) -> bool:
    # 工程根下的 `.gradle` 是缓存目录，名字却能匹配 `*.gradle`。目录一律不能当文件读。
    if ".gradle" in path.parts:
        return False
    return path.is_file()


def _read_gradle_blob(project_root: Path) -> str:
    chunks = []
    seen: set[Path] = set()
    candidates = (
        list(project_root.glob("*.gradle"))
        + list(project_root.glob("*.gradle.kts"))
        + list(project_root.glob("**/build.gradle*"))
    )
    for path in candidates:
        resolved = path.resolve()
        if resolved in seen or not _is_gradle_scan_file(path):
            continue
        if "build" in path.parts:
            continue
        seen.add(resolved)
        chunks.append(path.read_text(encoding="utf-8", errors="replace"))
    toml = project_root / "gradle" / "libs.versions.toml"
    if toml.is_file():
        chunks.append(toml.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(chunks)


def _has_keep_rules(project_root: Path) -> bool:
    for path in list(project_root.glob("**/*proguard*")) + list(project_root.glob("**/*rules*.pro")):
        if path.is_file() and KEEP_RE.search(path.read_text(encoding="utf-8", errors="replace")):
            return True
    return False


def _unbalanced(content: str) -> str | None:
    stack: list[str] = []
    i = 0
    n = len(content)
    while i < n:
        ch = content[i]
        if ch in {'"', "'"}:
            quote = ch
            i += 1
            while i < n and content[i] != quote:
                if content[i] == "\\":
                    i += 2
                    continue
                i += 1
            i += 1
            continue
        if ch == "/" and i + 1 < n and content[i + 1] == "/":
            while i < n and content[i] != "\n":
                i += 1
            continue
        if ch in SYNTAX_OPEN:
            stack.append(SYNTAX_OPEN[ch])
        elif ch in {")", "]", "}"}:
            if not stack or stack[-1] != ch:
                return f"多余的 {ch}"
            stack.pop()
        i += 1
    if stack:
        return f"缺少 {stack[-1]}"
    return None


def _fail(rule: str, path: str, message: str) -> dict[str, Any]:
    return {"rule": rule, "path": path, "severity": "fail", "message": message}
