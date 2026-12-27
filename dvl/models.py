"""验收闭环用到的结构化数据。字段名与 PRD 第九节对齐，便于报告和 MCP 直接消费。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


def to_dict(obj: Any) -> Any:
    if hasattr(obj, "__dataclass_fields__"):
        return {k: to_dict(v) for k, v in asdict(obj).items()}
    if isinstance(obj, list):
        return [to_dict(v) for v in obj]
    if isinstance(obj, dict):
        return {k: to_dict(v) for k, v in obj.items()}
    return obj


@dataclass
class CommandResult:
    argv: list[str]
    returncode: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    binary_stdout: bytes | None = None

    @property
    def combined(self) -> str:
        return f"{self.stdout}\n{self.stderr}"


@dataclass
class ChangedFile:
    path: str
    status: str  # A/M/D/R/? 
    category: str
    risk_tags: list[str] = field(default_factory=list)


@dataclass
class ChangeScope:
    base: str
    files: list[ChangedFile]
    risk_tags: list[str]
    diff_text: str = ""
    diff_fingerprint: str = ""


@dataclass
class AcceptanceCheck:
    id: str
    requirement: str
    evidence_type: list[str]
    target: str = ""
    forbidden: list[str] = field(default_factory=lambda: ["Crash", "ANR", "StrictMode"])
    source: str = "planner"  # planner | lesson


@dataclass
class VerifyPlan:
    checks: list[AcceptanceCheck]
    recalled_lessons: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class CheckVerdict:
    id: str
    requirement: str
    evidence_type: list[str]
    result: str
    reason: str
    fix_plan: str = ""
    fix_method: str = ""
    fix_path: str = ""


@dataclass
class Verdict:
    run_id: str
    round: int
    status: str
    blocker_type: str
    checks: list[CheckVerdict]
    repro_command: str
    error_signature_hash: str | None
    next_action: str
    notes: list[str] = field(default_factory=list)
