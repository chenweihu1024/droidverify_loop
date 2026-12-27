"""核对合并后的 Manifest，确认启动组件仍能解析。"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ANDROID_NS = "{http://schemas.android.com/apk/res/android}"


def find_merged_manifest(project_root: Path, variant: str = "debug") -> Path | None:
    intermediates = project_root / "app" / "build" / "intermediates"
    candidates: list[Path] = []
    if intermediates.exists():
        candidates.extend(intermediates.glob(f"**/merged_manifest/{variant}/**/AndroidManifest.xml"))
        candidates.extend(intermediates.glob(f"**/merged_manifests/{variant}/**/AndroidManifest.xml"))
    packaged = project_root / "app" / "build" / "intermediates" / "packaged_manifests" / variant
    if packaged.exists():
        candidates.extend(packaged.glob("**/AndroidManifest.xml"))
    for path in candidates:
        if path.is_file():
            return path
    return None


def judge_merged_manifest(
    project_root: Path,
    *,
    variant: str,
    application_id: str,
    launch_activity: str,
) -> dict[str, Any]:
    merged = find_merged_manifest(project_root, variant)
    source = _source_manifest(project_root)
    result: dict[str, Any] = {
        "merged_path": str(merged) if merged else None,
        "source_path": str(source) if source else None,
        "available": merged is not None,
        "launch_resolves": False,
        "launch_exported": None,
        "application_id": application_id,
        "launch_activity": launch_activity,
        "reason": "",
    }
    if merged is None:
        result["reason"] = "构建后没有合并 Manifest，不能假装已经核对过启动组件"
        return result
    try:
        tree = ET.parse(merged)
    except ET.ParseError as exc:
        result["reason"] = f"合并 Manifest 无法解析: {exc}"
        return result
    root = tree.getroot()
    wanted = _normalize_activity(launch_activity, application_id)
    found = None
    for tag in ("activity", "activity-alias"):
        for node in root.iter(tag):
            name = node.attrib.get(f"{ANDROID_NS}name") or node.attrib.get("android:name") or ""
            target = node.attrib.get(f"{ANDROID_NS}targetActivity") or node.attrib.get("android:targetActivity")
            resolved = _normalize_activity(target or name, application_id)
            if resolved == wanted or name.endswith(launch_activity.lstrip(".")) or resolved.endswith(wanted.split("/")[-1]):
                found = node
                break
        if found is not None:
            break
    if found is None:
        # 再按 LAUNCHER 找一遍，避免配置里的类名和合并结果写法不一致。
        for node in list(root.iter("activity")) + list(root.iter("activity-alias")):
            if _is_launcher(node):
                found = node
                break
    if found is None:
        result["reason"] = f"合并 Manifest 里找不到启动组件 {launch_activity}"
        return result
    exported = found.attrib.get(f"{ANDROID_NS}exported") or found.attrib.get("android:exported")
    result["launch_exported"] = exported
    launcher = _is_launcher(found)
    if exported == "false" and launcher:
        result["reason"] = "合并后的启动 Activity 为 exported=false，外部无法解析启动组件"
        return result
    if not launcher and exported != "true":
        result["reason"] = "合并后的启动组件既不是 LAUNCHER，也没有 exported=true"
        return result
    result["launch_resolves"] = True
    result["reason"] = "合并 Manifest 中启动组件仍可解析"
    return result


def _source_manifest(project_root: Path) -> Path | None:
    candidate = project_root / "app" / "src" / "main" / "AndroidManifest.xml"
    if candidate.is_file():
        return candidate
    found = [p for p in project_root.glob("**/src/main/AndroidManifest.xml") if "build" not in p.parts]
    return found[0] if found else None


def _normalize_activity(name: str, application_id: str) -> str:
    value = (name or "").strip()
    if value.startswith("."):
        return f"{application_id}{value}"
    if value.startswith(application_id):
        return value
    if "." not in value:
        return f"{application_id}.{value}"
    return value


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
