"""Keep compiler errors visible after Gradle logs are shortened.

Decision: Gradle often prints the Kotlin/Java error first and then a long
FAILURE / stacktrace tail. Saving only the last N characters hid the real
compiler error from both the report and the repair loop.
"""

from __future__ import annotations

from dvl.tools.fix_advice import extract_gradle_errors

DEFAULT_LOG_LIMIT = 20000


def preserve_build_log(log: str, limit: int = DEFAULT_LOG_LIMIT) -> str:
    text = log or ""
    if len(text) <= limit:
        return text
    errors = extract_gradle_errors(text, limit=40)
    tail = text[-limit:]
    missing = [line for line in errors if line and line not in tail]
    if not missing:
        return tail
    header = "\n".join(missing)
    return header + "\n...\n" + tail
