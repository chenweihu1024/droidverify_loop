"""playbook_store：`.dvl/lessons.jsonl` 错题本。

决策：Android 隐蔽坑（R8 误删、Hilt 缺绑定、机型权限）会重复出现。
用 JSONL 追加而不是覆盖，团队可以共享这份文件；第 2 步按风险标签召回，把历史坑变成必验项。
同一逻辑错题只召回一次，也不再重复追加。已有文件不删除，读取时去重。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def lesson_key(entry: dict[str, Any]) -> tuple[str, tuple[str, ...]]:
    text = str(entry.get("check") or entry.get("title") or "").strip()
    tags = tuple(sorted(str(tag) for tag in (entry.get("tags") or [])))
    return text, tags


class PlaybookStore:
    def __init__(self, path: Path):
        self.path = path

    def _read_entries(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        entries: list[dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                entries.append(entry)
        return entries

    def recall(self, tags: list[str]) -> list[dict[str, Any]]:
        if not tags:
            return []
        tagset = set(tags)
        hits: list[dict[str, Any]] = []
        seen: set[tuple[str, tuple[str, ...]]] = set()
        for entry in self._read_entries():
            entry_tags = set(entry.get("tags") or [])
            if not (entry_tags & tagset):
                continue
            key = lesson_key(entry)
            if key in seen:
                continue
            seen.add(key)
            hits.append(entry)
        return hits

    def append(self, lesson_entry: dict[str, Any]) -> bool:
        key = lesson_key(lesson_entry)
        for existing in self._read_entries():
            if lesson_key(existing) == key:
                return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(lesson_entry, ensure_ascii=False) + "\n")
        return True
