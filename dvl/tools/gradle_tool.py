"""gradle_tool：封装项目自带 ./gradlew，并识别环境假故障。

决策：编译失败不等于业务代码坏了。Daemon 消失、OOM、依赖解析失败应标 BLOCKED_ENV，
禁止后续修复器去改业务代码。这是 DVL 和通用“看到报错就改代码”工具的分界线。
"""

from __future__ import annotations

import re
from pathlib import Path

from dvl.models import CommandResult
from dvl.runner import CommandRunner, format_cmd

# 这些模式来自 Gradle/AGP 常见环境故障，而不是 Kotlin 编译错误。
ENV_FAULT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ENV_GRADLE", re.compile(r"Daemon disappeared|Gradle build daemon disappeared", re.I)),
    ("ENV_GRADLE", re.compile(r"OutOfMemoryError|Java heap space|GC overhead limit", re.I)),
    ("ENV_GRADLE", re.compile(r"Could not resolve|Could not GET|UnknownHostException|Connection timed out|Network is unreachable", re.I)),
    ("ENV_GRADLE", re.compile(r"Read timed out|SSLHandshakeException|PKIX path building failed", re.I)),
    ("ENV_GRADLE", re.compile(r"SDK location not found|ANDROID_HOME|failed to find target with hash string", re.I)),
    ("ENV_GRADLE", re.compile(r"License for package .* not accepted", re.I)),
]


def check_env_fault(text: str) -> dict | None:
    for blocker, pattern in ENV_FAULT_PATTERNS:
        match = pattern.search(text or "")
        if match:
            return {
                "blocked": True,
                "blocker_type": blocker,
                "matched": match.group(0),
                "reason": "构建失败匹配环境/缓存/网络故障特征，禁止改业务代码",
            }
    return None


class GradleTool:
    def __init__(self, runner: CommandRunner, project_root: Path, config: dict):
        self.runner = runner
        self.project_root = project_root
        self.config = config

    def wrapper_path(self) -> Path:
        wrapper = self.config["gradle"]["wrapper"]
        path = Path(wrapper)
        if not path.is_absolute():
            path = self.project_root / wrapper
        return path

    def run(self, tasks: list[str], variant: str | None = None, flags: list[str] | None = None) -> CommandResult:
        wrapper = self.wrapper_path()
        extra = list(self.config["gradle"].get("extra_flags") or [])
        if flags:
            extra.extend(flags)
        argv = [str(wrapper), *tasks, *extra]
        timeout = float(self.config["gradle"].get("timeout_sec") or 300)
        if not wrapper.exists():
            return CommandResult(
                argv=argv,
                returncode=127,
                stderr=f"找不到 Gradle Wrapper: {wrapper}",
            )
        return self.runner.run(argv, cwd=str(self.project_root), timeout=timeout)

    def assemble_task(self, module: str, variant: str) -> str:
        # :app + debug -> :app:assembleDebug。增量构建只验证本次交付真正要装的包。
        cap = variant[:1].upper() + variant[1:]
        mod = module if module.startswith(":") else f":{module}"
        return f"{mod}:assemble{cap}"

    def lint_task(self, module: str, variant: str) -> str:
        cap = variant[:1].upper() + variant[1:]
        mod = module if module.startswith(":") else f":{module}"
        return f"{mod}:lint{cap}"

    def unit_test_task(self, module: str, variant: str) -> str:
        cap = variant[:1].upper() + variant[1:]
        mod = module if module.startswith(":") else f":{module}"
        return f"{mod}:test{cap}UnitTest"

    def repro_command(self, tasks: list[str]) -> str:
        extra = self.config["gradle"].get("extra_flags") or []
        return format_cmd([self.config["gradle"]["wrapper"], *tasks, *extra])
