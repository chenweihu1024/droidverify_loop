"""默认让 git 忽略 DVL 写出的文件。

决策：配置、Studio 生成文件、报告、截图和日志都不是业务代码。
默认写入工程 `.gitignore` 的独立区块，并同步到 `.git/info/exclude`，
这样即使用户的 `.gitignore` 还没提交，本地 `git add` 也不会带上这些文件。
只有用户明确执行打开跟踪的命令后，才允许把它们纳入版本库。
"""

from __future__ import annotations

from pathlib import Path

from dvl.config import config_path, load_config

BLOCK_BEGIN = "# >>> DVL ignore >>>"
BLOCK_END = "# <<< DVL ignore <<<"

IGNORE_PATTERNS = (
    ".dvl/",
    ".run/DVL_Verify.run.xml",
    ".idea/runConfigurations/DVL_Verify.xml",
)


def ignore_block() -> str:
    lines = [BLOCK_BEGIN, *IGNORE_PATTERNS, BLOCK_END]
    return "\n".join(lines) + "\n"


def tracking_enabled(project_root: Path) -> bool:
    path = config_path(project_root)
    if not path.exists():
        return False
    try:
        config = load_config(project_root)
    except (OSError, ValueError):
        return False
    git_cfg = config.get("git") or {}
    return bool(git_cfg.get("track"))


def _strip_block(text: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    skipping = False
    for line in lines:
        if line.strip() == BLOCK_BEGIN:
            skipping = True
            continue
        if skipping:
            if line.strip() == BLOCK_END:
                skipping = False
            continue
        out.append(line)
    stripped = "\n".join(out).rstrip()
    return stripped + ("\n" if stripped else "")


def _upsert_block(path: Path) -> bool:
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    stripped = _strip_block(existing)
    block = ignore_block()
    if stripped:
        new_text = stripped.rstrip() + "\n\n" + block
    else:
        new_text = block
    if path.exists() and path.read_text(encoding="utf-8") == new_text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new_text, encoding="utf-8")
    return True


def _remove_block(path: Path) -> bool:
    if not path.exists():
        return False
    existing = path.read_text(encoding="utf-8")
    stripped = _strip_block(existing)
    if stripped == existing or (stripped == "" and existing.strip() == ""):
        if BLOCK_BEGIN not in existing:
            return False
    if stripped:
        path.write_text(stripped, encoding="utf-8")
    else:
        path.write_text("", encoding="utf-8")
    return True


def exclude_path(project_root: Path) -> Path | None:
    git_dir = project_root / ".git"
    if git_dir.is_file():
        # worktree / submodule：.git 是文件，exclude 仍在真正的 git dir 里。
        text = git_dir.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            real = Path(text.split(":", 1)[1].strip())
            if not real.is_absolute():
                real = (project_root / real).resolve()
            return real / "info" / "exclude"
        return None
    if git_dir.is_dir():
        return git_dir / "info" / "exclude"
    return None


def apply_default_ignore(project_root: Path) -> dict:
    root = project_root.resolve()
    written: list[str] = []
    gitignore = root / ".gitignore"
    if _upsert_block(gitignore):
        written.append(str(gitignore))
    exclude = exclude_path(root)
    if exclude is not None:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        if _upsert_block(exclude):
            written.append(str(exclude))
    return {
        "track": False,
        "patterns": list(IGNORE_PATTERNS),
        "written": written,
        "gitignore": str(gitignore),
        "exclude": str(exclude) if exclude else None,
    }


def enable_tracking(project_root: Path) -> dict:
    root = project_root.resolve()
    if not config_path(root).exists():
        raise FileNotFoundError(f"未找到 {config_path(root)}，请先运行 dvl init")
    removed: list[str] = []
    gitignore = root / ".gitignore"
    if _remove_block(gitignore):
        removed.append(str(gitignore))
    exclude = exclude_path(root)
    if exclude is not None and _remove_block(exclude):
        removed.append(str(exclude))
    _set_track_flag(root, True)
    return {
        "track": True,
        "removed": removed,
        "patterns": list(IGNORE_PATTERNS),
    }


def disable_tracking(project_root: Path) -> dict:
    root = project_root.resolve()
    if not config_path(root).exists():
        raise FileNotFoundError(f"未找到 {config_path(root)}，请先运行 dvl init")
    result = apply_default_ignore(root)
    _set_track_flag(root, False)
    result["track"] = False
    return result


def sync_ignore_for_project(project_root: Path) -> dict:
    if tracking_enabled(project_root):
        return enable_tracking(project_root)
    return apply_default_ignore(project_root)


def _set_track_flag(project_root: Path, track: bool) -> None:
    from dvl.config import dump_config

    path = config_path(project_root)
    if not path.exists():
        return
    config = load_config(project_root)
    git_cfg = dict(config.get("git") or {})
    git_cfg["track"] = track
    config["git"] = git_cfg
    path.write_text(dump_config(config), encoding="utf-8")
