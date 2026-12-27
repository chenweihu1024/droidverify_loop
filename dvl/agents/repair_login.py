"""Detect a logged-out repair CLI and wait for the user to log in.

Decision: DVL never logs in for the user and never stores passwords, tokens, or
other login secrets. It only asks the user to run the CLI's own login command,
then continues the same repair loop after login succeeds.
"""

from __future__ import annotations

import os
import select
import sys
import time
from pathlib import Path
from typing import Any, Callable

from dvl.runner import CommandRunner

LoginWaitFn = Callable[[dict[str, Any]], dict[str, Any]]

LOGIN_REQUIRED_PATTERNS = (
    "agent login",
    "cursor-agent login",
    "please log in",
    "please login",
    "not logged in",
    "not authenticated",
    "login required",
    "authentication required",
    "requires login",
    "required `agent login`",
    "run `agent login`",
    "run 'agent login'",
    "未登录",
    "请先登录",
    "需要登录",
)

LOGGED_OUT_STATUS_PATTERNS = (
    "not logged in",
    "not authenticated",
    "logged out",
    "please log in",
    "please login",
    "未登录",
    "no account",
)

LOGGED_IN_STATUS_PATTERNS = (
    "logged in",
    "authenticated",
    "login: yes",
    "已登录",
)


def looks_like_login_required(*parts: str | None) -> bool:
    blob = "\n".join(p or "" for p in parts).lower()
    return any(pat.lower() in blob for pat in LOGIN_REQUIRED_PATTERNS)


def login_command_for(cli: str | None) -> str:
    name = Path(cli or "agent").name
    if name in {"cursor-agent", "agent"}:
        return "agent login"
    if name == "claude":
        return "claude auth login"
    if name == "codex":
        return "codex login"
    return f"{name} login"


def status_argv_for(cli: str) -> list[str] | None:
    if "{prompt}" in cli or " " in cli:
        return None
    name = Path(cli).name
    if name in {"cursor-agent", "agent", "claude", "codex"}:
        return [cli, "status"]
    return [cli, "status"]


def interpret_status_output(text: str, returncode: int) -> str:
    lowered = (text or "").lower()
    if any(pat in lowered for pat in LOGGED_OUT_STATUS_PATTERNS):
        return "logged_out"
    if any(pat in lowered for pat in LOGGED_IN_STATUS_PATTERNS):
        return "logged_in"
    if returncode != 0 and looks_like_login_required(text):
        return "logged_out"
    return "unknown"


def check_cli_login(cli: str | None, runner: CommandRunner | None) -> str:
    if not cli or runner is None:
        return "unknown"
    argv = status_argv_for(cli)
    if not argv:
        return "unknown"
    try:
        result = runner.run(argv, timeout=20)
    except Exception:
        return "unknown"
    return interpret_status_output((result.stdout or "") + "\n" + (result.stderr or ""), result.returncode)


def is_interactive_terminal() -> bool:
    try:
        return bool(sys.stdin.isatty() and sys.stderr.isatty())
    except Exception:
        return False


def build_login_prompt(*, cli: str | None, interactive: bool, rerun_required: bool) -> str:
    login_cmd = login_command_for(cli)
    lines = [
        "DVL 修复尚未开始：修复 Agent 还没有登录。",
        f"请先登录，例如在终端执行：{login_cmd}",
        "DVL 不会代你登录，也不会保存密码、token 或其他登录秘密。",
    ]
    if rerun_required:
        lines.append("当前修复进程无法继续。登录成功后需要重新运行 dvl verify。")
    else:
        lines.append("登录成功后，DVL 会继续处理这次已经发现的问题，不必重新开始整次验收。")
    if interactive:
        lines.append("登录完成后按回车继续。输入 cancel 取消。")
    else:
        lines.append("当前不是交互终端。DVL 会等待登录成功后继续。取消请中断本次命令。")
        if not rerun_required:
            lines.append("如果这次等待无法完成登录，再重新运行 dvl verify。")
    return "\n".join(lines)


def wait_for_repair_login(
    context: dict[str, Any],
    *,
    runner: CommandRunner | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    stdin=None,
    stderr=None,
    interactive: bool | None = None,
    poll_sec: float = 2.0,
) -> dict[str, Any]:
    """Show the login prompt and wait until login succeeds or the user cancels."""
    stdin = sys.stdin if stdin is None else stdin
    stderr = sys.stderr if stderr is None else stderr
    interactive = is_interactive_terminal() if interactive is None else interactive
    prompt = context.get("prompt") or build_login_prompt(
        cli=context.get("cli"),
        interactive=interactive,
        rerun_required=bool(context.get("rerun_required")),
    )
    print(prompt, file=stderr, flush=True)

    timeout = _wait_timeout_sec(interactive)
    started = time.monotonic()
    cli = context.get("cli")

    while True:
        status = check_cli_login(cli, runner)
        if status == "logged_in":
            return {
                "ok": True,
                "cancelled": False,
                "interactive": interactive,
                "prompt": prompt,
                "reason": "登录已完成",
            }
        if _cancel_requested():
            return {
                "ok": False,
                "cancelled": True,
                "interactive": interactive,
                "prompt": prompt,
                "reason": "用户取消登录",
            }
        if interactive:
            typed = _read_interactive_line(stdin)
            if typed is not None:
                value = typed.strip().lower()
                if value in {"cancel", "c", "取消", "q", "quit"}:
                    return {
                        "ok": False,
                        "cancelled": True,
                        "interactive": interactive,
                        "prompt": prompt,
                        "reason": "用户取消登录",
                    }
                # Empty enter or any other line: re-check status on the next loop.
        if timeout is not None and (time.monotonic() - started) >= timeout:
            return {
                "ok": False,
                "cancelled": False,
                "interactive": interactive,
                "prompt": prompt,
                "reason": "登录等待超时",
            }
        sleeper(poll_sec)


def _wait_timeout_sec(interactive: bool) -> float | None:
    raw = (os.environ.get("DVL_LOGIN_WAIT_SEC") or "").strip()
    if raw:
        try:
            value = float(raw)
        except ValueError:
            value = 0.0
        return None if value < 0 else value
    # Interactive terminals wait until login or cancel. Non-interactive runs
    # still print the prompt and wait, unless a timeout is configured.
    return None


def _cancel_requested() -> bool:
    return (os.environ.get("DVL_LOGIN_CANCEL") or "").strip() in {"1", "true", "yes"}


def _read_interactive_line(stdin) -> str | None:
    try:
        if hasattr(stdin, "fileno"):
            ready, _, _ = select.select([stdin], [], [], 0)
            if not ready:
                return None
        if hasattr(stdin, "isatty") and not stdin.isatty():
            return None
        line = stdin.readline()
        if line == "":
            return None
        return line
    except Exception:
        return None
