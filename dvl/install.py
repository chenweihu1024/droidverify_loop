"""安装器：把 DVL CLI、Studio 入口和在线版 Agent 说明书装到本机。

决策：对齐 iLoop 的安装方式——用户把一句话交给能跑本地命令的 Agent，
Agent 执行安装器。DVL 自己不内置模型。离线版只装 CLI 和 Studio 文件；
在线版额外把 AGENT_PROMPT 写进常见宿主目录，之后 `dvl verify` 走在线专项。
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

from dvl.init_cmd import bundled_agent_prompt, init_project
from dvl.mode import install_state_path
from dvl.studio import studio_setup


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def _pip_install(source: Path) -> None:
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-e", str(source)],
        check=True,
    )


def _link_cli(home: Path) -> str:
    bindir = home / ".local" / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    link = bindir / "dvl"
    # pip 用户安装通常已经把脚本放到 ~/.local/bin；这里再保证有一个可执行入口。
    candidates = [
        Path(sys.executable).resolve().parent / "dvl",
        bindir / "dvl",
    ]
    source = next((p for p in candidates if p.exists() and p.resolve() != link.resolve()), None)
    if source is None and link.exists():
        return str(link)
    if source is None:
        wrapper = bindir / "dvl"
        wrapper.write_text(
            "#!/usr/bin/env bash\nexec python3 -m dvl \"$@\"\n",
            encoding="utf-8",
        )
        wrapper.chmod(wrapper.stat().st_mode | stat.S_IEXEC)
        return str(wrapper)
    if link.exists() or link.is_symlink():
        link.unlink()
    link.symlink_to(source)
    return str(link)


def host_prompt_paths(home: Path) -> dict[str, Path]:
    return {
        "generic": home / ".agents" / "dvl" / "AGENT_PROMPT.md",
        "claude": home / ".claude" / "agents" / "dvl.md",
        "codex": home / ".codex" / "agents" / "dvl.toml",
        "cursor": home / ".cursor" / "rules" / "dvl.mdc",
    }


def install_dvl(
    *,
    source: Path,
    home: Path | None = None,
    project: Path | None = None,
    offline_only: bool = False,
    skip_pip: bool = False,
    write_idea: bool = True,
) -> dict:
    home = (home or Path.home()).expanduser().resolve()
    source = source.expanduser().resolve()
    if not skip_pip:
        _pip_install(source)

    prompt = bundled_agent_prompt()
    hosts: dict[str, str] = {}
    if not offline_only:
        paths = host_prompt_paths(home)
        _atomic_write(paths["generic"], prompt)
        _atomic_write(
            paths["claude"],
            "---\nname: dvl\ndescription: Android 改动后的 DVL 在线验收说明书\n---\n\n" + prompt,
        )
        _atomic_write(
            paths["codex"],
            'name = "dvl"\n'
            'description = "Android 改动后的 DVL 在线验收说明书"\n'
            f"developer_instructions = {json.dumps(prompt, ensure_ascii=False)}\n",
        )
        # Cursor 规则用 alwaysApply，打开工程后 Agent 能直接读到收尾要求。
        _atomic_write(
            paths["cursor"],
            "---\ndescription: DVL online verify\nalwaysApply: true\n---\n\n" + prompt,
        )
        hosts = {name: str(path) for name, path in paths.items()}

    cli = _link_cli(home)
    studio = None
    if project is not None:
        root = project.expanduser().resolve()
        init_project(root)
        studio = studio_setup(root, write_idea=write_idea)

    state = {
        "offline": True,
        "online": not offline_only,
        "source": str(source),
        "cli": cli,
        "hosts": hosts,
        "project": str(project.resolve()) if project else "",
    }
    state_path = install_state_path(home)
    _atomic_write(state_path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    state["install_state"] = str(state_path)
    state["studio"] = studio
    return state
