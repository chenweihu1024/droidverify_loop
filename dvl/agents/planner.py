"""planner_agent：只读生成验收清单。

决策：MVP 不绑死某一家 LLM。用风险标签到取证方式的确定性映射，保证同样 Diff 得到同样必验项。
这比“让模型自由发挥测什么”更不容易漏掉 Crash/UI 这类非退出码故障。
若未来接入 LLM，也只能在此映射之上增补，不能删掉硬性取证项。
"""

from __future__ import annotations

from dvl.models import AcceptanceCheck, ChangeScope, VerifyPlan


def plan_checks(
    scope: ChangeScope,
    lessons: list[dict],
    launch_activity: str,
    application_id: str,
    mode: str = "offline",
) -> VerifyPlan:
    checks: list[AcceptanceCheck] = []
    idx = 1
    seen_requirements: set[str] = set()

    def add(requirement: str, evidence: list[str], target: str = "", source: str = "planner") -> None:
        nonlocal idx
        key = (requirement or "").strip()
        if not key or key in seen_requirements:
            return
        seen_requirements.add(key)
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

    # 在线版按 iLoop 的“按改动取证”补 Android 专项。离线版仍做通用运行取证，但不把这些专项全部展开。
    if mode == "online":
        if "ACTIVITY_CHANGED" in tags:
            add("改动的 Activity 能启动，且无 Crash/ANR", ["logcat", "ui_tree", "screenshot"])
        if "FRAGMENT_CHANGED" in tags:
            add("Fragment 相关页面控件可见，事务后无崩溃", ["logcat", "ui_tree", "screenshot"])
        if "COMPOSE_CHANGED" in tags:
            add("Compose 页面语义节点可见，无布局遮挡", ["ui_tree", "screenshot"])
        if "LIVEDATA_CHANGED" in tags:
            add("LiveData 更新后界面无崩溃，关键控件仍可见", ["logcat", "ui_tree"])
        if "FLOW_CHANGED" in tags or "COROUTINE_CHANGED" in tags:
            add("Flow/协程路径无未捕获异常或主线程卡死", ["logcat"])
        if "PROJECT_GRADLE_CHANGED" in tags or "DEPENDENCY_CHANGED" in tags:
            add("工程级 Gradle 或依赖变更后仍能完成增量构建", ["gradle"])
        add("在线静态规则已执行，且没有阻断问题", ["static_rules"])
        add("合并 Manifest 中启动组件仍可解析", ["manifest_merge"])
        add("改动涉及的页面已经打开并留下运行证据", ["page", "logcat", "screenshot"])
        add("生产代码变更时记录单元测试结果；单测不是硬门禁", ["unit_tests"])
        if tags & {"PROJECT_GRADLE_CHANGED", "DEPENDENCY_CHANGED", "MANIFEST_CHANGED", "MULTIPROCESS_OR_INIT"}:
            add("高风险改动已完成只读独立复核", ["review"])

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
