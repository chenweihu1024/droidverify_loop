"""把失败或阻塞的检查补成可执行的修复说明。

决策：报告不能只写 FAIL 或 sync-build-failed。开发者需要看到构建日志里的真实报错，
以及改哪份文件、跑哪条命令。PASS 项保持简短。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

FAILED_RESULTS = {"FAIL", "PARTIAL", "BLOCKED", "WARN"}

GRADLE_ERROR_RE = re.compile(
    r"(^e: |^error:|FAILURE: Build failed|What went wrong:|Execution failed for task|"
    r"AAPT:|Android resource linking failed|Could not |Unresolved reference|"
    r"cannot find symbol|error: resource|Caused by:|SDK location not found|"
    r"Daemon disappeared|OutOfMemoryError|Could not resolve)",
    re.I,
)
FILE_LINE_RE = re.compile(
    r"(?:e:\s+)?(?:file://)?((?:[A-Za-z]:)?[^:\s]+\.(?:kt|java|xml|gradle|kts|properties)):(\d+)",
    re.I,
)
CRASH_LINE_RE = re.compile(r"FATAL EXCEPTION|AndroidRuntime|Process:|Caused by:|Exception:", re.I)
ANR_LINE_RE = re.compile(r"ANR in |Input dispatching timed out|Reason:", re.I)

ONLINE_FIX = {
    "syntax": ("补全或删掉不配对的括号、花括号，使该文件能通过编译。", "打开报错文件，按编译器指出的位置改语法。"),
    "unresolved": ("去掉 TODO()、FIXME_UNRESOLVED 或未解析引用，改成真实实现。", "在该文件里补上缺失符号或删除未完成标记。"),
    "resource_id": ("把引用改成布局里真实存在的 id，或在布局中补上 @+id。", "对照 res/layout 和该源文件的 R.id / @id 引用。"),
    "resource_name": ("补上缺失的 layout、string 或 drawable，或改回已有资源名。", "在 res/ 下创建或修正对应资源文件。"),
    "lifecycle": ("在 onDestroy、onStop 或对应生命周期里解除注册。", "为 register/addObserver/bindService 补上对称的 unregister/remove/unbind。"),
    "main_thread": ("把 sleep、阻塞 get()、runBlocking 移出主线程。", "改到后台线程或协程，并避免在 onCreate 里卡住界面。"),
    "intent_extra": ("先判空再使用 Intent extra，去掉 !! 和非空直接取属性。", "用安全调用或默认值读取 extra。"),
    "coroutine_leak": ("把协程绑到 lifecycleScope/viewModelScope，或在销毁时 cancel。", "替换 GlobalScope 或未取消的 CoroutineScope。"),
    "r8_keep": ("为反射或序列化类型补 keep 规则。", "在 proguard-rules.pro 或 consumer rules 里增加 -keep。"),
    "sdk_break": ("让 minSdk 不高于 compileSdk。", "改模块或根工程的 compileSdk / minSdk。"),
    "dependency": ("给缺少版本的依赖补上版本号，或改走 version catalog。", "编辑对应 build.gradle 或 libs.versions.toml。"),
    "manifest_exported": ("给带 intent-filter 的组件声明 android:exported，LAUNCHER 不能是 false。", "改 AndroidManifest.xml 里对应 Activity。"),
    "manifest_intent": ("给 intent-filter 补上 action。", "改 AndroidManifest.xml 里对应 intent-filter。"),
    "manifest_permission": ("把用到的权限写成 uses-permission。", "改 AndroidManifest.xml。"),
}


def extract_gradle_errors(log: str, limit: int = 12) -> list[str]:
    lines = [line.rstrip() for line in (log or "").splitlines()]
    hits = [line.strip() for line in lines if line.strip() and GRADLE_ERROR_RE.search(line)]
    if hits:
        return hits[:limit]
    nonempty = [line.strip() for line in lines if line.strip()]
    return nonempty[-limit:]


def extract_matching_lines(text: str, pattern: re.Pattern[str], limit: int = 8) -> list[str]:
    hits = [line.strip() for line in (text or "").splitlines() if line.strip() and pattern.search(line)]
    return hits[:limit]


def gradle_fix_path(log: str, repro_command: str) -> str:
    match = FILE_LINE_RE.search(log or "")
    command = repro_command or "./gradlew assembleDebug --stacktrace"
    if match:
        return f"{match.group(1)}:{match.group(2)}；然后重跑 `{command}`"
    return f"查看 `.dvl/dvl-state/03_build_evidence.json` 的 log，并重跑 `{command}`"


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def load_evidence(evidence_dir: Path) -> dict[str, Any]:
    runtime = _read_json(evidence_dir / "05_runtime_evidence" / "summary.json")
    logcat_file = evidence_dir / "05_runtime_evidence" / "logcat.txt"
    if not runtime.get("logcat") and logcat_file.is_file():
        runtime["logcat"] = logcat_file.read_text(encoding="utf-8", errors="replace")
    return {
        "build": _read_json(evidence_dir / "03_build_evidence.json"),
        "device": _read_json(evidence_dir / "04_device_context.json"),
        "runtime": runtime,
        "static_rules": _read_json(evidence_dir / "02_static_rules.json"),
        "tests": _read_json(evidence_dir / "03_test_evidence.json"),
        "review": _read_json(evidence_dir / "06_review.json"),
        "plan": _read_json(evidence_dir / "02_verify_plan.json"),
    }


def _join_reason(prefix: str, lines: list[str]) -> str:
    if not lines:
        return prefix
    return prefix + " " + " | ".join(lines)


def advise_check(check: dict[str, Any], evidence: dict[str, Any], repro_command: str) -> dict[str, Any]:
    result = str(check.get("result") or check.get("status") or "")
    if result not in FAILED_RESULTS:
        return check

    needed = list(check.get("evidence_type") or [])
    build = evidence.get("build") or {}
    device = evidence.get("device") or {}
    runtime = evidence.get("runtime") or {}
    static_rules = evidence.get("static_rules") or {}
    tests = evidence.get("tests") or {}
    review = evidence.get("review") or {}
    reason = str(check.get("reason") or "")
    log = str(build.get("log") or "")
    gradle_errors = extract_gradle_errors(log)
    repro = repro_command or build.get("repro_command") or "./gradlew assembleDebug --stacktrace"

    plan = "根据本次证据定位失败点，改对应文件或环境后重跑验收。"
    method = "先看原因里的原始报错，再改修复路径指出的文件或命令。"
    path = f"重跑 `{repro}`"

    if check.get("id") in {"sync-build", "build"} or needed == ["gradle"] or (
        not build.get("success") and "gradle" in needed
    ):
        if gradle_errors:
            reason = _join_reason("构建失败。", gradle_errors)
        elif not reason or reason in {"没有本地改动，但同步/构建失败。", "增量构建失败"}:
            reason = "构建失败，但日志里没有提取到更具体的报错行。请打开构建证据里的完整 log。"
        if build.get("blocked_env"):
            plan = "这是环境或网络故障，先恢复 Gradle、SDK 或依赖下载，不要改业务代码。"
            method = "按日志处理 JDK、ANDROID_HOME、代理、磁盘或 Gradle Daemon，然后重跑构建。"
            path = f"本机 SDK/JDK/网络配置；`./gradlew --stop`；然后 `{repro}`"
        else:
            plan = "按构建日志改导致失败的源码、资源或 Gradle 配置，直到 assemble 成功。"
            method = "打开报错文件和行号，修正未解析引用、资源缺失、依赖或 Manifest 问题。"
            path = gradle_fix_path(log, repro)
    elif device.get("blocker_type") == "ENV_DEVICE" or "没有可用设备" in reason or "无可用设备" in reason:
        reason = reason or "没有可用设备，运行时证据缺失。"
        notes = device.get("notes") or []
        if notes:
            reason = _join_reason(reason, [str(n) for n in notes])
        plan = "接上已授权真机或启动模拟器，再重新验收。"
        method = "确认 `adb devices` 能看到 device 状态，必要时在 `.dvl/config.yaml` 指定序列号或默认模拟器。"
        path = "本机 adb / 模拟器；`.dvl/config.yaml` 的 device.preferred_serial 或 default_avd_name"
    elif "static_rules" in needed:
        blocking = static_rules.get("blocking") or []
        first = blocking[0] if blocking else {}
        rule = str(first.get("rule") or "")
        finding_path = str(first.get("path") or "")
        message = str(first.get("message") or reason)
        extra = [f"{item.get('path')}: {item.get('message')}" for item in blocking[:6]]
        reason = _join_reason("在线规则未通过。", extra or [message])
        mapped = ONLINE_FIX.get(rule)
        if mapped:
            plan, method = mapped
        else:
            plan = "按在线规则指出的文件和问题逐条修改。"
            method = "打开 findings 里的 path，按 message 修正后再跑 `dvl verify --mode online`。"
        path = finding_path or "`.dvl/dvl-state/02_static_rules.json`"
    elif "ui_tree" in needed or "找不到目标控件" in reason or "不可见" in reason or "重叠" in reason:
        plan = "让目标控件出现在当前页面，并且可见、可点、不互相遮挡。"
        method = "对照 UI 树和截图，改布局、可见性或文案绑定。"
        path = "相关 layout / Compose 页面；`.dvl/dvl-state/05_runtime_evidence/uidump.xml`"
    elif "page" in needed or "页面未能打开" in reason:
        plan = "让改动页面能从启动入口打开，并留下 UI 树和截图。"
        method = "检查页面组件是否在合并 Manifest 中导出，以及启动参数是否齐全。"
        path = "改动的 Activity/Fragment；合并 Manifest；`.dvl/dvl-state/05_runtime_evidence/summary.json`"
    elif "manifest_merge" in needed:
        judgment = build.get("manifest_judgment") or {}
        reason = judgment.get("reason") or reason or "合并 Manifest 核对失败。"
        plan = "保证构建产出合并 Manifest，并且启动组件仍能解析。"
        method = "先让 assemble 成功生成 merged manifest，再核对 applicationId 和 launch activity。"
        path = "app/build/intermediates/merged_manifest/；`.dvl/config.yaml` 的 launch_activity"
    elif "unit_tests" in needed:
        test_log = str(tests.get("log") or "")
        test_errors = extract_gradle_errors(test_log) or extract_matching_lines(test_log, re.compile(r"FAILED|failed|FAILURE", re.I))
        reason = _join_reason(tests.get("reason") or reason or "单元测试未通过。", test_errors)
        plan = "先让已有单元测试跑起来并且全部通过。"
        method = "打开测试日志，修正失败用例或测试任务配置。"
        path = tests.get("repro_command") or "模块的 testDebugUnitTest；`.dvl/dvl-state/03_test_log.txt`"
    elif "review" in needed:
        reason = reason or "高风险改动的独立复核未通过或缺失。"
        plan = "补齐根 Gradle、依赖、Manifest 或 Application 变更的只读复核记录。"
        method = "重新跑 `dvl verify --mode online`，确认 `.dvl/dvl-state/06_review.json` 已写入。"
        path = "`.dvl/dvl-state/06_review.json`"
    elif runtime.get("crash") or "Crash" in reason or "FATAL" in reason:
        crash_lines = extract_matching_lines(str(runtime.get("logcat") or ""), CRASH_LINE_RE)
        reason = _join_reason("运行崩溃。", crash_lines or [reason])
        plan = "根据崩溃栈修复启动或页面打开时的异常，再重新取证。"
        method = "打开 logcat 里的 FATAL EXCEPTION，定位抛错类和行号后改对应代码。"
        path = gradle_fix_path(str(runtime.get("logcat") or ""), "adb logcat -d")
        if path.startswith("查看"):
            path = "`.dvl/dvl-state/05_runtime_evidence/logcat.txt` 中的崩溃栈对应源文件"
    elif runtime.get("anr") or "ANR" in reason:
        anr_lines = extract_matching_lines(str(runtime.get("logcat") or ""), ANR_LINE_RE)
        reason = _join_reason("运行出现 ANR。", anr_lines or [reason])
        plan = "消除主线程阻塞，让启动和页面切换在超时前完成。"
        method = "查看 ANR 日志里的主线程栈，去掉主线程 IO、锁等待或死循环。"
        path = "`.dvl/dvl-state/05_runtime_evidence/logcat.txt`；主线程相关 Activity/Application 代码"
    elif "缺少证据" in reason or result == "PARTIAL":
        missing = reason
        plan = "补齐缺失证据后重跑同一次验收，缺证据不能判 PASS。"
        method = "按缺失项重新采集构建日志、logcat、控件树、截图、页面、测试或复核记录。"
        path = "`.dvl/dvl-state/` 下对应证据文件；然后重跑 `dvl verify`"
        reason = missing
    elif result == "BLOCKED":
        plan = "先排除环境阻塞，再重新验收。"
        method = "按阻塞类型恢复 Gradle、设备或本机工具链。"
        path = f"本机环境；然后 `{repro}`"

    updated = dict(check)
    updated["reason"] = reason
    updated["fix_plan"] = plan
    updated["fix_method"] = method
    updated["fix_path"] = path
    return updated


def enrich_verdict(verdict: dict[str, Any], evidence_dir: Path) -> dict[str, Any]:
    evidence = load_evidence(evidence_dir)
    repro = str(verdict.get("repro_command") or "")
    checks = list(verdict.get("checks") or [])
    status = str(verdict.get("status") or "")

    if status in FAILED_RESULTS and not checks:
        build = evidence.get("build") or {}
        checks = [
            {
                "id": "build" if not build.get("success") else "runtime",
                "requirement": "失败或阻塞项必须给出原因和修复路径",
                "evidence_type": ["gradle"] if not build.get("success") else ["logcat"],
                "result": status,
                "reason": verdict.get("summary") or "验收未通过",
            }
        ]

    gate = verdict.get("gate") or {}
    if gate and not gate.get("passed"):
        missing = list(gate.get("missing") or []) + list(gate.get("blockers") or [])
        checks.append(
            {
                "id": "gate",
                "requirement": "在线门禁：证据齐全、指纹匹配且结论 PASS",
                "evidence_type": ["review"],
                "result": "FAIL" if status == "FAIL" else "PARTIAL",
                "reason": "门禁未通过: " + ("; ".join(missing) if missing else "证据不完整或结论不是 PASS"),
            }
        )

    enriched = [advise_check(check, evidence, repro) for check in checks]
    verdict = dict(verdict)
    verdict["checks"] = enriched

    if status in FAILED_RESULTS:
        first = next((c for c in enriched if str(c.get("result")) in FAILED_RESULTS), None)
        if first and first.get("reason"):
            summary = str(verdict.get("summary") or "")
            if (not summary) or summary in {
                "没有本地改动，但同步/构建失败。",
                "构建已完成，但启动失败或发生崩溃。",
                "构建已完成，但没有可用设备，未能启动应用。",
            }:
                verdict["summary"] = first["reason"]
    return verdict
