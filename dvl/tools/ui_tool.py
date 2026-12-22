"""ui_tool：uiautomator dump + screencap + input。

决策：UI 验收不能靠读布局 XML 源码。必须 dump 运行时控件树，确认目标控件存在、可见、有面积。
截图落到 dvl-state，供独立 Verifier 核对“同一次运行”。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from dvl.runner import CommandRunner


class UiTool:
    def __init__(self, runner: CommandRunner, adb_bin: str = "adb"):
        self.runner = runner
        self.adb_bin = adb_bin

    def _adb(self, serial: str, args: list[str], timeout: float = 30, binary: bool = False):
        return self.runner.run([self.adb_bin, "-s", serial, *args], timeout=timeout, binary=binary)

    def dump_hierarchy(self, device_id: str, out_path: Path) -> dict:
        remote = "/sdcard/dvl_uidump.xml"
        self._adb(device_id, ["shell", "uiautomator", "dump", remote], timeout=30)
        pulled = self._adb(device_id, ["pull", remote, str(out_path)], timeout=30)
        xml_text = ""
        if out_path.exists():
            xml_text = out_path.read_text(encoding="utf-8", errors="replace")
        elif pulled.stdout:
            xml_text = pulled.stdout
            out_path.write_text(xml_text, encoding="utf-8")
        nodes = parse_ui_nodes(xml_text)
        return {"path": str(out_path), "node_count": len(nodes), "nodes": nodes, "ok": bool(xml_text)}

    def screenshot(self, device_id: str, out_path: Path) -> dict:
        result = self._adb(device_id, ["exec-out", "screencap", "-p"], timeout=30, binary=True)
        data = result.binary_stdout or b""
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if data:
            out_path.write_bytes(data)
        return {
            "path": str(out_path),
            "bytes": len(data),
            "ok": out_path.exists() and out_path.stat().st_size > 0,
        }

    def perform_actions(self, device_id: str, steps: list[dict]) -> list[dict]:
        results = []
        for step in steps:
            action = step.get("action")
            if action == "tap":
                x, y = step["x"], step["y"]
                r = self._adb(device_id, ["shell", "input", "tap", str(x), str(y)])
            elif action == "text":
                r = self._adb(device_id, ["shell", "input", "text", step.get("text", "")])
            elif action == "swipe":
                r = self._adb(
                    device_id,
                    [
                        "shell",
                        "input",
                        "swipe",
                        str(step["x1"]),
                        str(step["y1"]),
                        str(step["x2"]),
                        str(step["y2"]),
                    ],
                )
            else:
                results.append({"step": step, "ok": False, "reason": "unknown action"})
                continue
            results.append({"step": step, "ok": r.returncode == 0})
        return results


BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def parse_ui_nodes(xml_text: str) -> list[dict]:
    if not xml_text.strip():
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    nodes = []
    for elem in root.iter("node"):
        bounds = elem.attrib.get("bounds", "")
        parsed = BOUNDS_RE.search(bounds)
        area = 0
        box = None
        if parsed:
            l, t, r, b = map(int, parsed.groups())
            box = [l, t, r, b]
            area = max(0, r - l) * max(0, b - t)
        nodes.append(
            {
                "resource_id": elem.attrib.get("resource-id", ""),
                "text": elem.attrib.get("text", ""),
                "content_desc": elem.attrib.get("content-desc", ""),
                "class": elem.attrib.get("class", ""),
                "clickable": elem.attrib.get("clickable") == "true",
                "visible": area > 0,
                "bounds": box,
                "area": area,
            }
        )
    return nodes


def find_target_node(nodes: list[dict], target: str) -> dict | None:
    if not target:
        return None
    for node in nodes:
        hay = " ".join(
            [
                node.get("resource_id") or "",
                node.get("text") or "",
                node.get("content_desc") or "",
            ]
        )
        if target in hay:
            return node
    return None


def overlapping(a: dict, b: dict) -> bool:
    if not a.get("bounds") or not b.get("bounds"):
        return False
    al, at, ar, ab = a["bounds"]
    bl, bt, br, bb = b["bounds"]
    return not (ar <= bl or br <= al or ab <= bt or bb <= at)
