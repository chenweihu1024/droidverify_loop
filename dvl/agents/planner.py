"""planner_agent：只读生成验收清单。

决策：MVP 不绑死某一家 LLM。用风险标签到取证方式的确定性映射，保证同样 Diff 得到同样必验项。
这比“让模型自由发挥测什么”更不容易漏掉 Crash/UI 这类非退出码故障。
若未来接入 LLM，也只能在此映射之上增补，不能删掉硬性取证项。
"""

from __future__ import annotations

from dvl.models import AcceptanceCheck, ChangeScope, VerifyPlan


def plan_checks(scope: ChangeScope, lessons: list[dict], launch_activity: str, application_id: str) -> VerifyPlan:
    checks: list[AcceptanceCheck] = []
    idx = 1

    def add(requirement: str, evidence: list[str], target: str = "", source: str = "planner") -> None:
        nonlocal idx
        checks.append(
            AcceptanceCheck(
                id=f"chk_{idx:02d}",
                requirement=requirement,
                evidence_type=evidence,
                target=target,
                source=source,
            )
        )
        idx += 1

    # 任何代码变更都至少要证明：能编过，且冷启动不崩。这是合入底线。
    add("目标 Variant 增量构建成功", ["gradle"], target="assemble")
    add(
        f"冷启动 {application_id}/{launch_activity} 无 Crash/ANR",
        ["logcat", "screenshot"],
        target=launch_activity,
    )

    tags = set(scope.risk_tags)
    categories = {f.category for f in scope.files}

    if "UI_CHANGED" in tags or categories & {"compose", "layout"}:
        add("改动相关界面的目标控件存在、可见、未遮挡", ["ui_tree", "screenshot"], target="root")
    if "DI_CHANGED" in tags:
        add("Hilt/Dagger 启动无 MissingBinding 或初始化崩溃", ["logcat"])
    if "REFLECTION_OR_SERIALIZATION" in tags:
        add("序列化/反射路径在运行时可用，R8 未误删关键类", ["logcat", "gradle"])
    if "MANIFEST_CHANGED" in tags:
        add("Manifest 合并后启动组件仍可解析", ["gradle", "logcat"])
    if "RESOURCE_DELETED" in tags:
        add("资源删除后对应页面仍能打开且无 Resources.NotFound", ["logcat", "ui_tree", "screenshot"])
    if "MULTIPROCESS_OR_INIT" in tags:
        add("Application/多进程初始化无崩溃", ["logcat"])
    if any("RecyclerView" in (f.path + f.category) or f.category == "compose" for f in scope.files):
        add("列表或 Compose 页面无明显掉帧异常（按需 gfxinfo）", ["perf"])

    recalled = []
    for lesson in lessons:
        recalled.append(lesson)
        add(
            lesson.get("check") or lesson.get("title") or "历史错题回归",
            lesson.get("evidence_type") or ["logcat"],
            target=lesson.get("target") or "",
            source="lesson",
        )

    return VerifyPlan(checks=checks, recalled_lessons=recalled)
