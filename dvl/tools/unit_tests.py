"""发现并判定工程单元测试。结果写入报告，但不作为硬门禁。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

TEST_COUNT_RE = re.compile(
    r"(\d+)\s+tests?\s+completed|Tests run:\s*(\d+)|Ran\s+(\d+)\s+tests?",
    re.I,
)
TEST_FAIL_RE = re.compile(
    r"(\d+)\s+tests?\s+completed,\s+[1-9]\d*\s+failed|There were failing tests|FAILED|Failures:\s*[1-9]",
    re.I,
)
ZERO_TEST_RE = re.compile(r"NO-SOURCE|0\s+tests?\s+completed|Tests run:\s*0\b", re.I)
TEST_TASK_RE = re.compile(r">\s*Task\s+\S*test\S*UnitTest\b", re.I)


def find_unit_test_files(project_root: Path) -> list[str]:
    found: list[str] = []
    for pattern in ("**/src/test/**/*.kt", "**/src/test/**/*.java", "**/src/testDebug/**/*.kt", "**/src/testDebug/**/*.java"):
        for path in project_root.glob(pattern):
            if "build" in path.parts:
                continue
            found.append(str(path.relative_to(project_root)))
    return sorted(set(found))


def production_code_changed(paths: list[str]) -> bool:
    for path in paths:
        lower = path.replace("\\", "/").lower()
        if "/src/test" in f"/{lower}" or lower.startswith("src/test"):
            continue
        if lower.endswith((".kt", ".java", ".xml", ".gradle", ".gradle.kts")) or lower.endswith("libs.versions.toml"):
            return True
        if "/src/main/" in f"/{lower}":
            return True
    return False


def judge_test_log(log: str, returncode: int) -> dict[str, Any]:
    text = log or ""
    counts = []
    for match in TEST_COUNT_RE.finditer(text):
        counts.extend(int(g) for g in match.groups() if g)
    ran = max(counts) if counts else 0
    task_ran = bool(TEST_TASK_RE.search(text))
    build_ok = "BUILD SUCCESSFUL" in text
    failed = bool(TEST_FAIL_RE.search(text)) or returncode != 0
    # Gradle 经常只打印 "> Task :app:testDebugUnitTest" 和 BUILD SUCCESSFUL，没有 tests completed。
    task_success = task_ran and build_ok and returncode == 0 and not failed
    if ran == 0 and task_success:
        ran = 1
    zero = ran == 0 or bool(ZERO_TEST_RE.search(text) and ran == 0 and not task_success)
    ok = returncode == 0 and not failed and (ran > 0 or task_success) and (build_ok or ran > 0)
    parsed = bool(counts) or task_ran or bool(ZERO_TEST_RE.search(text)) or failed
    reason = "单元测试已真实执行且全部通过"
    if returncode != 0 or failed:
        reason = "单元测试失败"
    elif not parsed:
        reason = "测试日志无法解析出执行结果"
    elif zero or ran == 0:
        reason = "测试日志里没有实际执行的测试"
    elif "BUILD SUCCESSFUL" not in text and returncode == 0:
        ok = ran > 0 and not failed
        reason = "单元测试已真实执行且全部通过" if ok else reason
    return {
        "ok": ok,
        "ran": ran,
        "failed": failed,
        "zero_tests": zero or ran == 0,
        "parsed": parsed,
        "task_ran": task_ran,
        "reason": reason,
    }
