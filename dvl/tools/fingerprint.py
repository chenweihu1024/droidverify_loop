"""当前工作区 diff 指纹。证据必须绑在这份指纹上，代码再改旧报告作废。"""

from __future__ import annotations

import hashlib
from pathlib import Path

from dvl.runner import CommandRunner
from dvl.tools.git_tool import is_tooling_path


def diff_fingerprint(runner: CommandRunner, project_root: Path, base: str = "HEAD") -> str:
    digest = hashlib.sha256()
    digest.update(f"dvl-diff/v1\0base:{base}\0".encode("utf-8"))
    diff = runner.run(["git", "diff", "--binary", base], cwd=str(project_root), timeout=30)
    digest.update((diff.stdout or "").encode("utf-8", errors="surrogateescape"))
    porcelain = runner.run(["git", "status", "--porcelain"], cwd=str(project_root), timeout=30)
    untracked: list[str] = []
    for line in (porcelain.stdout or "").splitlines():
        if line.startswith("??"):
            path = line[3:].strip()
            if path and not is_tooling_path(path):
                untracked.append(path)
    for rel in sorted(untracked):
        digest.update(f"\0untracked:{rel}\0".encode("utf-8"))
        full = project_root / rel
        if full.is_symlink():
            digest.update(str(full.readlink()).encode("utf-8", errors="replace"))
        elif full.is_file():
            digest.update(full.read_bytes())
    return digest.hexdigest()
