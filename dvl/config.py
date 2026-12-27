"""`.dvl/config.yaml` 的默认值与解析。

决策：DVL 不改业务 Gradle。所有项目差异（模块、包名、设备策略、权限档）都收敛到这一份配置，
这样同一套状态机可以套到不同 Android 工程上。
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG: dict[str, Any] = {
    "project": {
        "module": ":app",
        "variant": "debug",
        "application_id": "com.example.app",
        "launch_activity": ".MainActivity",
    },
    "gradle": {
        "wrapper": "./gradlew",
        "extra_flags": ["--stacktrace"],
        "timeout_sec": 300,
    },
    "device": {
        "strategy": "auto",
        "preferred_serial": "",
        "auto_boot_avd": True,
        "default_avd_name": "",
        "clear_data_before_test": False,
    },
    "policy": {
        "permission_level": "L1",
        "max_fix_rounds": 2,
        "max_repair_attempts": 3,
    },
    "git": {
        "track": False,
    },
}


def dvl_dir(project_root: Path) -> Path:
    return project_root / ".dvl"


def config_path(project_root: Path) -> Path:
    return dvl_dir(project_root) / "config.yaml"


def state_dir(project_root: Path) -> Path:
    # 状态与截图只落在这里，避免污染业务目录，也方便 gitignore。
    return dvl_dir(project_root) / "dvl-state"


def lessons_path(project_root: Path) -> Path:
    return dvl_dir(project_root) / "lessons.jsonl"


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(project_root: Path) -> dict[str, Any]:
    path = config_path(project_root)
    if not path.exists():
        raise FileNotFoundError(f"未找到 {path}，请先运行 dvl init")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("config.yaml 必须是映射结构")
    return _deep_merge(DEFAULT_CONFIG, raw)


def dump_config(config: dict[str, Any] | None = None) -> str:
    return yaml.safe_dump(config or DEFAULT_CONFIG, sort_keys=False, allow_unicode=True)


def dump_default_config() -> str:
    return dump_config(DEFAULT_CONFIG)
