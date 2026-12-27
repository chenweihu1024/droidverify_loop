"""把已安装的 DVL 同步到远程 main。

决策：已经装过的用户只跑 `dvl update`，不要再手工 clone 和 install。
安装源优先读 ~/.dvl/install-state.json。本地 clone 还在时，在该目录从远程更新；
源目录不在时，从 GitHub main 拉到 ~/.dvl/src/droidverify_loop 再安装。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from dvl.install import install_dvl
from dvl.mode import install_state_path

GITHUB_REPO = "https://github.com/chenweihu1024/droidverify_loop.git"
GITHUB_BRANCH = "main"


def _run(argv: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, cwd=str(cwd) if cwd else None, capture_output=True, text=True)


def _read_state(home: Path) -> dict:
    path = install_state_path(home)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _looks_like_dvl(path: Path) -> bool:
    return (path / "dvl" / "cli.py").is_file() and (path / "pyproject.toml").is_file()


def _git_ok(repo: Path) -> bool:
    result = _run(["git", "rev-parse", "--is-inside-work-tree"], cwd=repo)
    return result.returncode == 0 and result.stdout.strip() == "true"


def _remote_url(repo: Path) -> str:
    result = _run(["git", "remote", "get-url", "origin"], cwd=repo)
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    return GITHUB_REPO


def _sync_clone(repo: Path) -> dict:
    if not _git_ok(repo):
        return {"ok": True, "updated": False, "reason": "安装源不是 git 仓库，直接用当前目录重新安装"}
    remote = _remote_url(repo)
    fetch = _run(["git", "fetch", "origin", GITHUB_BRANCH], cwd=repo)
    if fetch.returncode != 0:
        # 本地 clone 的 origin 可能不是 GitHub；再明确从官方仓库取 main。
        fetch = _run(["git", "fetch", GITHUB_REPO, GITHUB_BRANCH], cwd=repo)
        if fetch.returncode != 0:
            return {
                "ok": False,
                "reason": (fetch.stderr or fetch.stdout or "git fetch 失败").strip(),
                "remote": remote,
            }
        merge = _run(["git", "merge", "--ff-only", "FETCH_HEAD"], cwd=repo)
    else:
        merge = _run(["git", "merge", "--ff-only", f"origin/{GITHUB_BRANCH}"], cwd=repo)
    if merge.returncode != 0:
        return {
            "ok": False,
            "reason": (merge.stderr or merge.stdout or "无法快进到远程 main").strip(),
            "remote": remote,
        }
    return {"ok": True, "updated": True, "remote": remote, "source": str(repo)}


def _ensure_github_clone(cache: Path) -> dict:
    cache.parent.mkdir(parents=True, exist_ok=True)
    if cache.exists() and _looks_like_dvl(cache) and _git_ok(cache):
        return _sync_clone(cache)
    if cache.exists():
        return {"ok": False, "reason": f"缓存目录已存在但不是可用的 DVL 仓库: {cache}"}
    clone = _run(["git", "clone", "--branch", GITHUB_BRANCH, GITHUB_REPO, str(cache)])
    if clone.returncode != 0:
        return {"ok": False, "reason": (clone.stderr or clone.stdout or "git clone 失败").strip()}
    return {"ok": True, "updated": True, "remote": GITHUB_REPO, "source": str(cache)}


def update_dvl(*, home: Path | None = None, skip_pip: bool = False) -> dict:
    home = (home or Path.home()).expanduser().resolve()
    state = _read_state(home)
    recorded = Path(state["source"]).expanduser() if state.get("source") else None
    cache = home / ".dvl" / "src" / "droidverify_loop"
    how = ""

    if recorded and recorded.exists() and _looks_like_dvl(recorded):
        source = recorded.resolve()
        how = (
            f"安装记录指向本地源 {source}。"
            "若这是 git clone，会在该目录 fetch 远程 main 并快进，然后重新安装。"
        )
        sync = _sync_clone(source)
    else:
        source = cache
        how = (
            "安装记录里的本地源不存在或不可用，"
            f"改为从 {GITHUB_REPO} 的 {GITHUB_BRANCH} 更新到 {cache}。"
        )
        sync = _ensure_github_clone(cache)

    if not sync.get("ok"):
        return {
            "ok": False,
            "how": how,
            "reason": sync.get("reason"),
            "source": str(source),
            "github": GITHUB_REPO,
        }

    offline_only = bool(state) and not bool(state.get("online"))
    project = Path(state["project"]) if state.get("project") else None
    installed = install_dvl(
        source=source,
        home=home,
        project=project if project and project.exists() else None,
        offline_only=offline_only if state else False,
        skip_pip=skip_pip,
    )
    return {
        "ok": True,
        "how": how,
        "source": str(source),
        "github": GITHUB_REPO,
        "branch": GITHUB_BRANCH,
        "sync": sync,
        "install": installed,
        "python": sys.executable,
    }
