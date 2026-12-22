"""命令执行抽象。

决策：所有官方 CLI（git / gradlew / adb / emulator / uiautomator）都走同一入口。
测试注入 FakeRunner，生产环境用真实 subprocess。这样没有 Android SDK 也能验证分类、选设备和熔断逻辑。
同时在入口拦截危险命令，避免验收工具本身变成破坏源。
"""

from __future__ import annotations

import os
import shlex
import subprocess
from typing import Protocol

from dvl.models import CommandResult
from dvl.safety import assert_safe_command


class CommandRunner(Protocol):
    def run(
        self,
        argv: list[str],
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        env: dict[str, str] | None = None,
        binary: bool = False,
    ) -> CommandResult: ...

    def which(self, name: str) -> str | None: ...

    def spawn_background(
        self,
        argv: list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
    ) -> None: ...


class SubprocessRunner:
    def run(
        self,
        argv: list[str],
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        env: dict[str, str] | None = None,
        binary: bool = False,
    ) -> CommandResult:
        assert_safe_command(argv)
        merged = os.environ.copy()
        if env:
            merged.update(env)
        try:
            proc = subprocess.run(
                argv,
                cwd=cwd,
                timeout=timeout,
                env=merged,
                capture_output=True,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout or b""
            stderr = exc.stderr or b""
            return CommandResult(
                argv=list(argv),
                returncode=124,
                stdout="" if binary else stdout.decode("utf-8", "replace"),
                stderr=stderr.decode("utf-8", "replace") if isinstance(stderr, bytes) else str(stderr),
                timed_out=True,
                binary_stdout=stdout if binary and isinstance(stdout, bytes) else None,
            )
        except FileNotFoundError as exc:
            return CommandResult(
                argv=list(argv),
                returncode=127,
                stderr=str(exc),
            )
        stdout_b = proc.stdout or b""
        stderr_b = proc.stderr or b""
        return CommandResult(
            argv=list(argv),
            returncode=proc.returncode,
            stdout="" if binary else stdout_b.decode("utf-8", "replace"),
            stderr=stderr_b.decode("utf-8", "replace"),
            binary_stdout=stdout_b if binary else None,
        )

    def which(self, name: str) -> str | None:
        from shutil import which

        return which(name)

    def spawn_background(
        self,
        argv: list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        assert_safe_command(argv)
        merged = os.environ.copy()
        if env:
            merged.update(env)
        subprocess.Popen(
            argv,
            cwd=cwd,
            env=merged,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def format_cmd(argv: list[str]) -> str:
    return " ".join(shlex.quote(a) for a in argv)
