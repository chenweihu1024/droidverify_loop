"""离线 / 在线模式选择。

决策：Studio 按钮永远走离线版，不依赖 Agent。
Agent 安装完成后，默认的 `dvl verify` 走在线版专项清单。
两种模式共用同一套确定性 CLI，模型不在 DVL 进程里做判断。
"""

from __future__ import annotations

import json
from pathlib import Path


def install_state_path(home: Path | None = None) -> Path:
    return (home or Path.home()) / ".dvl" / "install-state.json"


def online_installed(home: Path | None = None) -> bool:
    path = install_state_path(home)
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return bool(isinstance(data, dict) and data.get("online"))


def resolve_mode(explicit: str | None, home: Path | None = None) -> str:
    if explicit in {"offline", "online"}:
        return explicit
    # auto：装过在线版就按在线专项验收；否则按离线通用取证。
    return "online" if online_installed(home) else "offline"
