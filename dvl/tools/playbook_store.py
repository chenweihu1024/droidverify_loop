"""playbook_store：`.dvl/lessons.jsonl` 错题本。

决策：Android 隐蔽坑（R8 误删、Hilt 缺绑定、机型权限）会重复出现。
用 JSONL 追加而不是覆盖，团队可以共享这份文件；第 2 步按风险标签召回，把历史坑变成必验项。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class PlaybookStore:
    def __init__(self, path: Path):
        self.path = path

    def recall(self, tags: list[str]) -> list[dict[str, Any]]:
        if not self.path.exists() or not tags:
            return []
        tagset = set(tags)
        hits: list[dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            entry_tags = set(entry.get("tags") or [])
            if entry_tags & tagset:
                hits.append(entry)
        return hits

    def append(self, lesson_entry: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(lesson_entry, ensure_ascii=False) + "\n")
