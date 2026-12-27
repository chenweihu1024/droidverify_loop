"""在线版证据链：impact / status / gate。

gate 退出码 0 只在证据齐全、指纹仍对应当前 diff、且结论为 PASS 时出现。
status 只读，永远退出 0。impact 只报告这次改了什么。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dvl.config import load_config, state_dir
from dvl.runner import CommandRunner, SubprocessRunner
from dvl.tools.fingerprint import diff_fingerprint
from dvl.tools.git_tool import GitTool
from dvl.tools.unit_tests import find_unit_test_files, production_code_changed


def collect_impact(project_root: Path, base: str = "HEAD", runner: CommandRunner | None = None) -> dict[str, Any]:
    runner = runner or SubprocessRunner()
    git = GitTool(runner, project_root)
    scope = git.get_diff(base=base, include_untracked=True)
    fingerprint = diff_fingerprint(runner, project_root, base=base)
    pages = []
    try:
        from dvl.tools.page_targets import collect_page_targets

        cfg = load_config(project_root)
        pages = collect_page_targets(
            project_root,
            scope,
            application_id=cfg["project"]["application_id"],
            launch_activity=cfg["project"]["launch_activity"],
        )
    except FileNotFoundError:
        pages = []
    high_risk = [
        tag
        for tag in scope.risk_tags
        if tag in {"PROJECT_GRADLE_CHANGED", "DEPENDENCY_CHANGED", "MANIFEST_CHANGED", "MULTIPROCESS_OR_INIT"}
    ]
    return {
        "schema": "dvl-impact/v1",
        "project_root": str(project_root.resolve()),
        "base": base,
        "diff_fingerprint": fingerprint,
        "changed_files": [f.path for f in scope.files],
        "risk_tags": scope.risk_tags,
        "high_risk": high_risk,
        "pages": pages,
        "unit_tests": find_unit_test_files(project_root),
        "production_changed": production_code_changed([f.path for f in scope.files]),
        "uncommitted": True,
        "impact_slices": slice_impact(scope),
    }


SLICE_FOCUS = {
    "ACTIVITY_CHANGED": ("activity", "Activity 启动、生命周期、返回栈、界面和崩溃"),
    "FRAGMENT_CHANGED": ("fragment", "Fragment 页面、事务、控件可见性和崩溃"),
    "COMPOSE_CHANGED": ("compose", "Compose 语义节点、布局遮挡和重组"),
    "LIVEDATA_CHANGED": ("livedata", "LiveData 更新后的界面和崩溃"),
    "FLOW_CHANGED": ("flow", "Flow 收集、取消和界面更新"),
    "COROUTINE_CHANGED": ("coroutine", "协程取消、泄漏、异常和主线程卡死"),
    "MANIFEST_CHANGED": ("manifest", "组件注册、exported、permission 和启动组件"),
    "UI_CHANGED": ("ui", "布局、控件可见性和截图"),
    "DI_CHANGED": ("di", "依赖注入绑定和启动初始化"),
    "PROJECT_GRADLE_CHANGED": ("gradle", "工程级构建和依赖解析"),
    "DEPENDENCY_CHANGED": ("dependency", "依赖坐标、版本和构建结果"),
    "MULTIPROCESS_OR_INIT": ("init", "Application 和多进程初始化"),
    "RESOURCE_DELETED": ("resource", "被删资源对应页面和 Resources.NotFound"),
    "REFLECTION_OR_SERIALIZATION": ("r8", "反射、序列化和 R8 keep"),
}


def slice_impact(scope) -> list[dict]:
    """按未提交改动给出影响面切片，供 Agent 再做推理，不代替 Agent 判断。"""
    files_by_tag: dict[str, list[str]] = {tag: [] for tag in SLICE_FOCUS}
    for changed in scope.files:
        for tag in changed.risk_tags or []:
            if tag in files_by_tag and changed.path not in files_by_tag[tag]:
                files_by_tag[tag].append(changed.path)
    slices: list[dict] = []
    for tag, (kind, focus) in SLICE_FOCUS.items():
        paths = files_by_tag.get(tag) or []
        if not paths and tag not in (scope.risk_tags or []):
            continue
        if not paths:
            paths = [f.path for f in scope.files]
        slices.append(
            {
                "kind": kind,
                "risk_tag": tag,
                "files": paths,
                "focus": focus,
            }
        )
    return slices


def collect_status(project_root: Path, base: str = "HEAD", runner: CommandRunner | None = None) -> dict[str, Any]:
    runner = runner or SubprocessRunner()
    state = state_dir(project_root)
    current = diff_fingerprint(runner, project_root, base=base)
    verdict = _read_json(state / "06_verdict.json")
    gate = _read_json(state / "08_gate.json")
    stored = None
    if verdict:
        stored = verdict.get("diff_fingerprint")
    stale = bool(stored and stored != current)
    missing = list((gate or {}).get("missing") or [])
    if not verdict:
        missing = ["尚未运行 dvl verify --mode online"]
    return {
        "schema": "dvl-status/v1",
        "diff_fingerprint": current,
        "stored_fingerprint": stored,
        "stale": stale,
        "last_status": (verdict or {}).get("status"),
        "missing": missing if not stale else ["代码在取证后又改过，旧报告作废"] + missing,
        "gate_passed": bool((gate or {}).get("passed")) and not stale,
        "next": "重新运行 dvl verify --mode online，再执行 dvl gate" if stale or not verdict else "执行 dvl gate",
    }


def evaluate_gate(project_root: Path, base: str = "HEAD", runner: CommandRunner | None = None) -> dict[str, Any]:
    runner = runner or SubprocessRunner()
    state = state_dir(project_root)
    current = diff_fingerprint(runner, project_root, base=base)
    verdict = _read_json(state / "06_verdict.json") or {}
    plan = _read_json(state / "02_verify_plan.json") or {}
    build = _read_json(state / "03_build_evidence.json") or {}
    runtime = _read_json(state / "05_runtime_evidence" / "summary.json") or {}
    static_rules = _read_json(state / "02_static_rules.json") or {}
    review = _read_json(state / "06_review.json") or {}
    scope = _read_json(state / "01_change_scope.json") or {}
    missing: list[str] = []
    blockers: list[str] = []

    stored = verdict.get("diff_fingerprint") or scope.get("diff_fingerprint")
    if not verdict:
        missing.append("没有验收裁决")
    if stored and stored != current:
        blockers.append("代码在取证后又改过，旧报告作废")
    if not stored:
        missing.append("证据没有绑定当前 diff 指纹")

    mode = verdict.get("mode") or plan.get("mode") or "offline"
    if mode == "online":
        if scope.get("files"):
            if not static_rules.get("ran"):
                missing.append("在线静态规则没有执行")
            if static_rules.get("blocking"):
                blockers.append("在线静态规则发现阻断问题")
            if not build:
                missing.append("缺少构建证据")
            elif build.get("success") and not (build.get("manifest_judgment") or {}).get("available"):
                missing.append("缺少合并 Manifest 证据")
            elif build.get("success") and not (build.get("manifest_judgment") or {}).get("launch_resolves"):
                blockers.append("合并 Manifest 中启动组件无法解析")
            pages = runtime.get("pages") or []
            needed_pages = plan.get("pages") or []
            if needed_pages:
                opened = {p.get("name") for p in pages if p.get("opened")}
                for target in needed_pages:
                    if target.get("name") not in opened:
                        missing.append(f"页面未打开: {target.get('kind')} {target.get('name')}")
            if not runtime.get("logcat"):
                missing.append("缺少 logcat")
            if not runtime.get("screenshot_ok"):
                missing.append("缺少截图")
            if plan.get("require_ui_tree") and not runtime.get("ui_ok"):
                missing.append("缺少 UI 树")
            high_risk = plan.get("high_risk") or []
            if high_risk:
                if not review.get("recorded"):
                    missing.append("高风险改动缺少独立复核记录")
                elif review.get("diff_fingerprint") != current:
                    blockers.append("独立复核记录与当前 diff 不一致")
                elif review.get("status") != "pass":
                    blockers.append("独立复核未通过")

    status = verdict.get("status")
    if status and status != "PASS":
        blockers.append(f"验收结论是 {status}，不是 PASS")
    if status == "PASS" and (missing or blockers):
        # 结论自称 PASS，但门禁证据不够，仍然不能放行。
        pass

    passed = not missing and not blockers and status == "PASS" and stored == current
    payload = {
        "schema": "dvl-gate/v1",
        "passed": passed,
        "diff_fingerprint": current,
        "stored_fingerprint": stored,
        "status": status,
        "missing": missing,
        "blockers": blockers,
        "mode": mode,
    }
    return payload


def write_gate(project_root: Path, payload: dict[str, Any]) -> Path:
    path = state_dir(project_root) / "08_gate.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None
