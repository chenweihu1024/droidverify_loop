"""dvl init：只新增 .dvl/，不改业务 Gradle。"""

from __future__ import annotations

from pathlib import Path

from dvl.config import config_path, dvl_dir, dump_default_config, lessons_path, state_dir


GITIGNORE_LINE = ".dvl/dvl-state/"


def init_project(project_root: Path) -> dict:
    root = project_root.resolve()
    dvl_dir(root).mkdir(parents=True, exist_ok=True)
    state_dir(root).mkdir(parents=True, exist_ok=True)
    cfg = config_path(root)
    created = []
    if not cfg.exists():
        cfg.write_text(dump_default_config(), encoding="utf-8")
        created.append(str(cfg))
    lessons = lessons_path(root)
    if not lessons.exists():
        lessons.write_text("", encoding="utf-8")
        created.append(str(lessons))
    gitignore = root / ".gitignore"
    existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    if GITIGNORE_LINE not in existing.splitlines():
        prefix = "" if existing.endswith("\n") or existing == "" else "\n"
        gitignore.write_text(existing + prefix + GITIGNORE_LINE + "\n", encoding="utf-8")
        created.append(str(gitignore))
    return {"project_root": str(root), "created": created, "config": str(cfg)}
