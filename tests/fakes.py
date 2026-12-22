"""可编排的假命令执行器：单测不依赖 git 以外的 Android 工具链时可替换全部 CLI。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from dvl.models import CommandResult


class FakeRunner:
    def __init__(self):
        self.calls: list[list[str]] = []
        self.handlers: list[tuple[Callable[[list[str]], bool], Callable[[list[str]], CommandResult]]] = []
        self.which_map: dict[str, str | None] = {}
        self.spawned: list[list[str]] = []
        self.files_to_write: dict[str, bytes] = {}

    def on(self, predicate: Callable[[list[str]], bool], handler: Callable[[list[str]], CommandResult]) -> None:
        self.handlers.append((predicate, handler))

    def which(self, name: str) -> str | None:
        if name in self.which_map:
            return self.which_map[name]
        return f"/fake/{name}"

    def spawn_background(self, argv, cwd=None, env=None) -> None:
        self.spawned.append(list(argv))

    def run(self, argv, *, cwd=None, timeout=None, env=None, binary=False) -> CommandResult:
        argv = list(argv)
        self.calls.append(argv)
        for pred, handler in self.handlers:
            if pred(argv):
                result = handler(argv)
                if binary and result.binary_stdout is None and result.stdout:
                    result.binary_stdout = result.stdout.encode("utf-8")
                return result
        return CommandResult(argv=argv, returncode=0, stdout="", stderr="")


def argv_has(*parts: str):
    def pred(argv: list[str]) -> bool:
        joined = " ".join(argv)
        return all(p in joined for p in parts)

    return pred


PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x00\x03\x00\x01\x00\x05\xfe\xd4\xef\x00\x00\x00\x00IEND\xaeB`\x82"
)

SAMPLE_UI_XML = """<?xml version="1.0" encoding="UTF-8"?>
<hierarchy>
  <node resource-id="com.example.app:id/tv_title" text="DVL sample" class="android.widget.TextView"
        clickable="false" content-desc="" bounds="[0,0][200,80]"/>
</hierarchy>
"""


def write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
