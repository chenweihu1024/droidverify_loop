"""Open the verification report written by the current run.

On macOS the user's machine has `open`, so that is the opener. When `open` is
missing, print the report path instead of failing the verify command.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Callable


def run_report_path(state_dir: Path, run_id: str | None) -> Path:
    rid = (run_id or "latest").strip() or "latest"
    return state_dir / "reports" / f"{rid}.md"


def open_verification_report(
    report_path: Path,
    *,
    which: Callable[[str], str | None] | None = None,
    runner: Callable[..., object] | None = None,
    printer: Callable[[str], None] | None = None,
) -> dict:
    path = Path(report_path).resolve()
    finder = which or shutil.which
    run = runner or subprocess.run
    emit = printer or print
    opener = finder("open")
    if opener:
        try:
            run([opener, str(path)], check=False)
            return {"opened": True, "path": str(path), "method": "open"}
        except OSError:
            pass
    emit(str(path))
    return {"opened": False, "path": str(path), "method": "print"}
