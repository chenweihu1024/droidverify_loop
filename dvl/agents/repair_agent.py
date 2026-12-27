"""Spawn an independent repair agent that uses the current host model.

Decision: DVL itself has no model. The host agent that is running verification
owns the model. The repair process must inherit that model instead of picking a
hardcoded different one. Offline mode never calls this module.
"""

from __future__ import annotations

import json
import os
import shlex
from pathlib import Path
from typing import Any, Callable

from dvl.agents.repair_login import check_cli_login, looks_like_login_required
from dvl.runner import CommandRunner, SubprocessRunner
from dvl.safety import assert_safe_command

RepairFn = Callable[[dict[str, Any]], dict[str, Any]]

# Hosts publish the active model under different names. DVL_AGENT_MODEL is the
# explicit override the verifying agent should set to its own model.
MODEL_ENV_KEYS = (
    "DVL_AGENT_MODEL",
    "CURSOR_MODEL",
    "CURSOR_AGENT_MODEL",
    "CLAUDE_MODEL",
    "ANTHROPIC_MODEL",
    "OPENAI_MODEL",
    "CODEX_MODEL",
    "GROK_MODEL",
    "XAI_MODEL",
)

AGENT_CLI_CANDIDATES = (
    "cursor-agent",
    "agent",
    "claude",
    "codex",
)


def resolve_current_model(explicit: str | None = None, env: dict[str, str] | None = None) -> dict[str, str | None]:
    """Return the model of the agent currently running verification.

    Never substitutes a hardcoded fallback model. If nothing is published, the
    spawned CLI is launched without --model so it inherits the host default.
    """
    if explicit and str(explicit).strip():
        return {"model": str(explicit).strip(), "source": "cli"}
    source_env = env if env is not None else os.environ
    for key in MODEL_ENV_KEYS:
        value = str(source_env.get(key) or "").strip()
        if value:
            return {"model": value, "source": key}
    return {"model": None, "source": "inherit"}


def detect_agent_cli(which: Callable[[str], str | None]) -> str | None:
    custom = (os.environ.get("DVL_REPAIR_AGENT") or "").strip()
    if custom:
        return custom
    for name in AGENT_CLI_CANDIDATES:
        found = which(name)
        if found:
            return found
    return None


def build_repair_argv(
    *,
    cli: str,
    model: str | None,
    prompt_path: Path,
    project_root: Path,
    request_path: Path,
) -> list[str]:
    if "{prompt}" in cli or "{model}" in cli or " " in cli:
        rendered = cli.format(
            model=model or "",
            prompt=str(prompt_path),
            project=str(project_root),
            request=str(request_path),
        )
        argv = shlex.split(rendered)
        if argv:
            return argv
    name = Path(cli).name
    prompt_text = prompt_path.read_text(encoding="utf-8")
    if name in {"cursor-agent", "agent"}:
        argv = [cli, "-p", "--force"]
        if model:
            argv.extend(["--model", model])
        argv.append(prompt_text)
        return argv
    if name == "claude":
        argv = [cli, "-p"]
        if model:
            argv.extend(["--model", model])
        argv.append(prompt_text)
        return argv
    if name == "codex":
        argv = [cli, "exec"]
        if model:
            argv.extend(["--model", model])
        argv.append(prompt_text)
        return argv
    argv = [cli]
    if model:
        argv.extend(["--model", model])
    argv.append(str(prompt_path))
    return argv


def write_repair_prompt(path: Path, request: dict[str, Any]) -> None:
    problem = request.get("problem") or {}
    model = request.get("model") or "(inherit current host model; do not switch to a different model)"
    lines = [
        "You are an independent DVL repair agent.",
        "Fix only the single problem below. Do not start unrelated refactors.",
        "Do not claim verification passed. DVL will re-run verification after you finish.",
        f"Use this model only: {model}",
        "Do not switch to a different model.",
        "",
        f"Project: {request.get('project')}",
        f"Permission level: {request.get('level')}",
        f"Attempt: {request.get('attempt')} / {request.get('max_attempts')}",
        f"Problem id: {problem.get('id')}",
        f"Problem: {problem.get('summary')}",
        f"File: {problem.get('file') or ''}",
        f"Line: {problem.get('line') or ''}",
        "",
        "Actual compiler / verification error:",
        str(problem.get("detail") or problem.get("summary") or ""),
        "",
        "Full build log path:",
        str(request.get("build_log_path") or ""),
        "",
        "Compiler errors extracted from the full log:",
        "\n".join(request.get("compiler_errors") or []) or "(none extracted)",
        "",
        "If the fix touches Manifest permission, signing, obfuscation, database migration,",
        "or cross-module deletion, still make the minimal fix, but say that it is high-risk.",
        "Read the request JSON at:",
        str(request.get("request_path") or ""),
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def spawn_repair_agent(
    request: dict[str, Any],
    *,
    runner: CommandRunner | None = None,
    timeout: float = 600,
) -> dict[str, Any]:
    """Launch a separate agent process for one repair attempt."""
    runner = runner or SubprocessRunner()
    project_root = Path(request["project"])
    state = Path(request["state_dir"])
    repair_dir = state / "repair"
    repair_dir.mkdir(parents=True, exist_ok=True)
    problem_id = str((request.get("problem") or {}).get("id") or "problem")
    attempt = int(request.get("attempt") or 1)
    prompt_path = repair_dir / f"{problem_id}-attempt-{attempt}.md"
    request_path = repair_dir / f"{problem_id}-attempt-{attempt}.json"
    request = dict(request)
    request["request_path"] = str(request_path)
    request_path.write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
    write_repair_prompt(prompt_path, request)

    cli = detect_agent_cli(runner.which)
    model_info = {
        "model": request.get("model"),
        "source": request.get("model_source"),
    }
    if not cli:
        return {
            "spawned": False,
            "ok": False,
            "reason": "找不到可拉起的修复 Agent CLI。请设置 DVL_REPAIR_AGENT，或安装 cursor-agent / claude / codex。",
            "model": model_info["model"],
            "model_source": model_info["source"],
            "prompt_path": str(prompt_path),
            "request_path": str(request_path),
        }

    if check_cli_login(cli, runner) == "logged_out":
        return {
            "spawned": False,
            "ok": False,
            "login_required": True,
            "cli": cli,
            "reason": "修复 Agent 尚未登录",
            "model": model_info["model"],
            "model_source": model_info["source"],
            "prompt_path": str(prompt_path),
            "request_path": str(request_path),
        }

    argv = build_repair_argv(
        cli=cli,
        model=request.get("model"),
        prompt_path=prompt_path,
        project_root=project_root,
        request_path=request_path,
    )
    assert_safe_command(argv)
    env = os.environ.copy()
    if request.get("model"):
        env["DVL_AGENT_MODEL"] = str(request["model"])
    result = runner.run(argv, cwd=str(project_root), timeout=timeout, env=env)
    login_required = result.returncode != 0 and looks_like_login_required(result.stdout, result.stderr)
    return {
        "spawned": not login_required,
        "ok": result.returncode == 0 and not login_required,
        "login_required": login_required,
        "returncode": result.returncode,
        "argv": argv[:6],
        "cli": cli,
        "model": model_info["model"],
        "model_source": model_info["source"],
        "prompt_path": str(prompt_path),
        "request_path": str(request_path),
        "stdout": (result.stdout or "")[-4000:],
        "stderr": (result.stderr or "")[-4000:],
        "reason": (
            "修复 Agent 尚未登录"
            if login_required
            else (None if result.returncode == 0 else "修复 Agent 退出码非 0")
        ),
    }
