"""git_tool：封装官方 git CLI，给第 1 步提供变更输入。

决策：验收范围必须来自真实 Diff，而不是“感觉改了哪些文件”。
未跟踪文件也算变更，否则新建 Activity 会被漏验。
"""

from __future__ import annotations

from pathlib import Path

from dvl.runner import CommandRunner
from dvl.tools.android_static import classify_file
from dvl.models import ChangeScope, ChangedFile

# 这些路径是 DVL / Studio 自己写下的，不算业务改动。否则刚 init 完再点 DVL，会被误判成“有 diff”。
_TOOLING_PREFIXES = (".dvl/", ".idea/", ".gradle/")


def is_tooling_path(path: str) -> bool:
    p = path.replace("\\", "/")
    if p.startswith("./"):
        p = p[2:]
    if p in {".gitignore", ".dvl", ".idea", ".gradle", ".run"}:
        return True
    if p.startswith(_TOOLING_PREFIXES) or p.startswith(".run/"):
        return True
    if p == "build" or p.startswith("build/") or "/build/" in f"/{p}/":
        return True
    return False


class GitTool:
    def __init__(self, runner: CommandRunner, project_root: Path):
        self.runner = runner
        self.project_root = project_root

    def _git(self, args: list[str], timeout: float = 30) -> str:
        result = self.runner.run(["git", *args], cwd=str(self.project_root), timeout=timeout)
        if result.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} 失败: {result.stderr or result.stdout}")
        return result.stdout

    def get_diff(self, base: str = "HEAD", include_untracked: bool = True) -> ChangeScope:
        name_status = self._git(["diff", "--name-status", base])
        diff_text = self._git(["diff", base])
        files: list[ChangedFile] = []
        seen: set[str] = set()

        for line in name_status.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split("\t")
            status = parts[0][0]
            path = parts[-1]
            if is_tooling_path(path):
                continue
            files.append(self._to_changed(path, status))
            seen.add(path)

        if include_untracked:
            porcelain = self._git(["status", "--porcelain"])
            for line in porcelain.splitlines():
                if not line.startswith("??"):
                    continue
                path = line[3:].strip()
                # `.dvl/` 与 init 写入的 gitignore 行不是业务变更，避免污染风险标签。
                if path in seen or is_tooling_path(path):
                    continue
                files.append(self._to_changed(path, "?"))
                seen.add(path)
                extra = self.project_root / path
                if extra.is_file():
                    try:
                        diff_text += f"\n--- /dev/null\n+++ b/{path}\n" + extra.read_text(
                            encoding="utf-8", errors="replace"
                        )
                    except OSError:
                        pass

        tags = sorted({tag for f in files for tag in f.risk_tags})
        return ChangeScope(base=base, files=files, risk_tags=tags, diff_text=diff_text)

    def _to_changed(self, path: str, status: str) -> ChangedFile:
        content = ""
        full = self.project_root / path
        if full.is_file() and status != "D":
            try:
                content = full.read_text(encoding="utf-8", errors="replace")
            except OSError:
                content = ""
        category, tags = classify_file(path, content, deleted=(status == "D"))
        return ChangedFile(path=path, status=status, category=category, risk_tags=tags)
