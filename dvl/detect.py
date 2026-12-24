"""从 Android 工程读取包名和启动 Activity。

决策：`dvl init` 若继续写死 `com.example.app`，第一次 `dvl verify` 会去启动错误的包。
只读 Gradle 与 Manifest，不改 `build.gradle`。读不到就明确返回缺失项，让配置保留占位并提示人工确认。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

ANDROID_NS = "{http://schemas.android.com/apk/res/android}"

APPLICATION_ID_RE = re.compile(
    r"""applicationId\s*(?:=)?\s*["']([A-Za-z][\w.]*)["']"""
)
NAMESPACE_RE = re.compile(
    r"""(?:^|\s)namespace\s*(?:=)?\s*["']([A-Za-z][\w.]*)["']""",
    re.M,
)
APPLICATION_PLUGIN_RE = re.compile(
    r"""com\.android\.application|id\s*\(?\s*["']com\.android\.application["']"""
)


def detect_android_project(project_root: Path) -> dict:
    root = project_root.resolve()
    module_dir, module_name = _find_app_module(root)
    warnings: list[str] = []
    application_id = None
    launch_activity = None
    sources: dict[str, str] = {}

    gradle_files = []
    if module_dir:
        gradle_files.extend(
            [module_dir / "build.gradle", module_dir / "build.gradle.kts"]
        )
    gradle_files.extend([root / "build.gradle", root / "build.gradle.kts"])

    for gradle in gradle_files:
        if not gradle.is_file():
            continue
        text = gradle.read_text(encoding="utf-8", errors="replace")
        match = APPLICATION_ID_RE.search(text)
        if match:
            application_id = match.group(1)
            sources["application_id"] = str(gradle.relative_to(root))
            break
        ns = NAMESPACE_RE.search(text)
        if ns and application_id is None:
            # namespace 不是 applicationId，但比示例包名更接近真实工程。
            application_id = ns.group(1)
            sources["application_id"] = f"{gradle.relative_to(root)} (namespace fallback)"

    manifest = None
    if module_dir:
        candidate = module_dir / "src" / "main" / "AndroidManifest.xml"
        if candidate.is_file():
            manifest = candidate
    if manifest is None:
        found = list(root.glob("**/src/main/AndroidManifest.xml"))
        found = [p for p in found if "build" not in p.parts]
        manifest = found[0] if found else None

    if manifest:
        launch_activity = _launch_activity_from_manifest(manifest)
        if launch_activity:
            sources["launch_activity"] = str(manifest.relative_to(root))

    if not application_id:
        warnings.append("未能从 Gradle 读取 applicationId/namespace，配置保留占位 com.example.app，请手工修改 .dvl/config.yaml")
    if not launch_activity:
        warnings.append("未能从 AndroidManifest.xml 读取 LAUNCHER Activity，配置保留占位 .MainActivity，请手工修改 .dvl/config.yaml")
    if not module_dir:
        warnings.append("未能定位 application 模块，配置保留占位 :app")

    return {
        "ok": bool(application_id and launch_activity),
        "module": module_name or ":app",
        "application_id": application_id,
        "launch_activity": launch_activity,
        "sources": sources,
        "warnings": warnings,
    }


def _find_app_module(root: Path) -> tuple[Path | None, str | None]:
    settings_files = [root / "settings.gradle", root / "settings.gradle.kts"]
    included: list[str] = []
    for settings in settings_files:
        if not settings.is_file():
            continue
        text = settings.read_text(encoding="utf-8", errors="replace")
        included.extend(re.findall(r"""[:'"](:?[\w:]+)['"]""", text))

    candidates: list[Path] = []
    if (root / "app").is_dir():
        candidates.append(root / "app")
    for item in included:
        rel = item.lstrip(":").replace(":", "/")
        path = root / rel
        if path.is_dir() and path not in candidates:
            candidates.append(path)

    for module_dir in candidates:
        for gradle_name in ("build.gradle", "build.gradle.kts"):
            gradle = module_dir / gradle_name
            if gradle.is_file() and APPLICATION_PLUGIN_RE.search(
                gradle.read_text(encoding="utf-8", errors="replace")
            ):
                rel = module_dir.relative_to(root).as_posix().replace("/", ":")
                return module_dir, f":{rel}"
    if (root / "app" / "src" / "main" / "AndroidManifest.xml").is_file():
        return root / "app", ":app"
    return None, None


def _launch_activity_from_manifest(manifest: Path) -> str | None:
    try:
        tree = ET.parse(manifest)
    except ET.ParseError:
        return None
    root = tree.getroot()
    for tag in ("activity", "activity-alias"):
        for node in root.iter(tag):
            if not _is_launcher(node):
                continue
            name = node.attrib.get(f"{ANDROID_NS}name") or node.attrib.get("android:name")
            target = node.attrib.get(f"{ANDROID_NS}targetActivity")
            chosen = target or name
            if chosen:
                return chosen
    return None


def _is_launcher(node: ET.Element) -> bool:
    for intent in node.findall("intent-filter"):
        actions = {
            (child.attrib.get(f"{ANDROID_NS}name") or child.attrib.get("android:name") or "")
            for child in intent.findall("action")
        }
        categories = {
            (child.attrib.get(f"{ANDROID_NS}name") or child.attrib.get("android:name") or "")
            for child in intent.findall("category")
        }
        if "android.intent.action.MAIN" in actions and "android.intent.category.LAUNCHER" in categories:
            return True
    return False
