"""perf_tool：am start -W 与 dumpsys gfxinfo。

决策：列表/动画改动的失败经常不是 Crash，而是冷启动变慢或掉帧。
只在风险标签命中时采集，避免每轮都付出完整性能分析成本。
"""

from __future__ import annotations

import re

from dvl.runner import CommandRunner


class PerfTool:
    def __init__(self, runner: CommandRunner, adb_bin: str = "adb"):
        self.runner = runner
        self.adb_bin = adb_bin

    def collect_startup_and_gfx(self, device_id: str, pkg: str, component: str) -> dict:
        start = self.runner.run(
            [self.adb_bin, "-s", device_id, "shell", "am", "start", "-W", "-n", component],
            timeout=30,
        )
        gfx = self.runner.run(
            [self.adb_bin, "-s", device_id, "shell", "dumpsys", "gfxinfo", pkg],
            timeout=30,
        )
        return {
            "startup": parse_startup(start.stdout),
            "startup_raw": start.stdout,
            "gfx_raw": gfx.stdout,
            "jank": parse_gfxinfo(gfx.stdout),
        }


def parse_startup(text: str) -> dict:
    out = {}
    for key in ("ThisTime", "TotalTime", "WaitTime"):
        match = re.search(rf"{key}:\s*(\d+)", text)
        if match:
            out[key] = int(match.group(1))
    return out


def parse_gfxinfo(text: str) -> dict:
    janky = re.search(r"Janky frames:\s*(\d+)\s*\(([\d.]+)%\)", text)
    total = re.search(r"Total frames rendered:\s*(\d+)", text)
    return {
        "total_frames": int(total.group(1)) if total else None,
        "janky_frames": int(janky.group(1)) if janky else None,
        "janky_percent": float(janky.group(2)) if janky else None,
    }
