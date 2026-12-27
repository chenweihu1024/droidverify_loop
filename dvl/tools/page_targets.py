"""从本次改动找出必须打开的 Activity / Fragment / 页面。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from dvl.models import ChangeScope

ACTIVITY_CLASS_RE = re.compile(
    r"class\s+(\w+Activity)\b|class\s+(\w+)\s*:\s*(?:AppCompatActivity|ComponentActivity|Activity)\b"
)
FRAGMENT_CLASS_RE = re.compile(
    r"class\s+(\w+Fragment)\b|class\s+(\w+)\s*:\s*(?:Fragment|DialogFragment)\b"
)
LAYOUT_SET_RE = re.compile(r"R\.layout\.([A-Za-z_][\w]*)")


def collect_page_targets(
    project_root: Path,
    scope: ChangeScope,
    *,
    application_id: str,
    launch_activity: str,
) -> list[dict[str, Any]]:
    targets: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(kind: str, name: str, component: str | None, source: str, reachable_hint: str) -> None:
        key = f"{kind}:{name}"
        if key in seen:
            return
        seen.add(key)
        targets.append(
            {
                "kind": kind,
                "name": name,
                "component": component,
                "source": source,
                "reachable_hint": reachable_hint,
            }
        )

    launch_name = launch_activity.split("/")[-1].lstrip(".")
    for changed in scope.files:
        path = project_root / changed.path
        content = ""
        if path.is_file() and changed.status != "D":
            content = path.read_text(encoding="utf-8", errors="replace")
        tags = set(changed.risk_tags)
        if "ACTIVITY_CHANGED" in tags or changed.path.lower().endswith(("activity.kt", "activity.java")):
            class_name = _first_class(ACTIVITY_CLASS_RE, content) or Path(changed.path).stem
            component = _component(application_id, class_name)
            add("activity", class_name, component, changed.path, "am start")
        if "FRAGMENT_CHANGED" in tags or changed.path.lower().endswith(("fragment.kt", "fragment.java")):
            frag = _first_class(FRAGMENT_CLASS_RE, content) or Path(changed.path).stem
            host = _find_fragment_host(project_root, frag)
            component = _component(application_id, host) if host else None
            add("fragment", frag, component, changed.path, host or "unreachable")
        if "COMPOSE_CHANGED" in tags or changed.category == "compose":
            host = _first_class(ACTIVITY_CLASS_RE, content)
            if host:
                add("compose", host, _component(application_id, host), changed.path, "am start")
            else:
                add("compose", Path(changed.path).stem, _component(application_id, launch_name), changed.path, "launch")
        if changed.category == "layout":
            layout = Path(changed.path).stem
            host = _find_layout_host(project_root, layout) or launch_name
            add("layout", layout, _component(application_id, host), changed.path, host)

    # 启动页本身如果被改到，也要留下页面记录。
    if any("ACTIVITY_CHANGED" in f.risk_tags or f.category in {"layout", "compose"} for f in scope.files):
        add("activity", launch_name, _component(application_id, launch_name), "launch", "am start")
    return targets


def _first_class(pattern: re.Pattern[str], content: str) -> str | None:
    match = pattern.search(content or "")
    if not match:
        return None
    return next((g for g in match.groups() if g), None)


def _component(application_id: str, activity: str) -> str:
    name = activity.strip()
    if name.startswith("."):
        return f"{application_id}/{application_id}{name}"
    if "/" in name:
        return name
    if name.startswith(application_id):
        return f"{application_id}/{name}"
    return f"{application_id}/{application_id}.{name}" if "." not in name else f"{application_id}/{name}"


def _find_fragment_host(project_root: Path, fragment: str) -> str | None:
    for path in list(project_root.glob("**/*Activity*.kt")) + list(project_root.glob("**/*Activity*.java")):
        if "build" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if fragment in text:
            return path.stem
    return None


def _find_layout_host(project_root: Path, layout: str) -> str | None:
    for path in list(project_root.glob("**/*.kt")) + list(project_root.glob("**/*.java")):
        if "build" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if f"R.layout.{layout}" in text:
            return path.stem
    return None
