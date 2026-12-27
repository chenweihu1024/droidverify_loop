"""7 步验收状态机。

决策：每一步都先落盘再进入下一步。这样进程中断后可以续跑，Verifier 也能只读这些文件，
而不依赖执行者内存里的“我觉得已经测过了”。
构建环境故障和设备缺失会短路到报告，避免带着假故障进入修复循环。
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dvl.agents.planner import plan_checks
from dvl.agents.repair_loop import prepare_host_repair, should_prepare_repair_brief
from dvl.agents.reviewer import needs_independent_review, review_high_risk
from dvl.agents.verifier import ReadOnlyEvidence, verify
from dvl.circuit_breaker import check_circuit_breaker
from dvl.config import lessons_path, load_config, state_dir
from dvl.gate import evaluate_gate, write_gate
from dvl.models import to_dict
from dvl.policy import normalize_level
from dvl.runner import CommandRunner, SubprocessRunner
from dvl.tools.adb_tool import AdbTool
from dvl.tools.android_static import inspect_manifest_merge, inspect_r8_usage
from dvl.tools.build_log import preserve_build_log
from dvl.tools.fingerprint import diff_fingerprint
from dvl.tools.git_tool import GitTool
from dvl.tools.gradle_tool import GradleTool, check_env_fault
from dvl.tools.manifest_judge import judge_merged_manifest
from dvl.tools.online_rules import run_online_rules
from dvl.tools.page_targets import collect_page_targets
from dvl.tools.perf_tool import PerfTool
from dvl.tools.playbook_store import PlaybookStore
from dvl.tools.fix_advice import enrich_verdict, extract_gradle_errors
from dvl.tools.report_open import run_report_path
from dvl.tools.report_tool import render_markdown
from dvl.tools.ui_tool import UiTool
from dvl.tools.unit_tests import find_unit_test_files, judge_test_log, production_code_changed


def _now_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def error_signature(text: str) -> str:
    # 去掉路径行号和 PID，让同一根因在不同轮次得到同一指纹。
    cleaned = []
    for line in (text or "").splitlines():
        if "error:" in line.lower() or "FAILED" in line or "FATAL" in line or "Exception" in line:
            cleaned.append(line.strip())
    blob = "\n".join(cleaned[:20]) or (text or "")[:500]
    return hashlib.sha256(blob.encode("utf-8", "replace")).hexdigest()[:16]


class StateMachine:
    def __init__(
        self,
        project_root: Path,
        runner: CommandRunner | None = None,
        sleeper=time.sleep,
        agent_model: str | None = None,
    ):
        self.project_root = project_root.resolve()
        self.runner = runner or SubprocessRunner()
        self.sleeper = sleeper
        self.agent_model = agent_model
        self.config = load_config(self.project_root)
        self.state = state_dir(self.project_root)
        self.state.mkdir(parents=True, exist_ok=True)

    def run(
        self,
        base: str = "HEAD",
        level: str | None = None,
        resume: bool = True,
        mode: str = "offline",
        agent_model: str | None = None,
    ) -> dict[str, Any]:
        self.mode = "online" if mode == "online" else "offline"
        if agent_model:
            self.agent_model = agent_model
        level = normalize_level(level, self.config["policy"]["permission_level"])
        # 离线配置工具版一次运行只给一个结果，不续跑上次 loop，也不进入修复重试。
        if self.mode == "offline":
            resume = False
        loop_path = self.state / "loop.json"
        loop = {"round": 0, "hashes": [], "run_id": _now_id()}
        if resume and loop_path.exists():
            try:
                loop = json.loads(loop_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass

        self.base = base
        last_verdict: dict[str, Any] | None = None
        repair_enabled = self.mode == "online" and level in {"L2", "L3"}

        loop["round"] = int(loop.get("round") or 0) + 1
        run_id = loop.get("run_id") or _now_id()
        verdict = self._run_once(run_id=run_id, round_no=loop["round"], base=base, level=level)
        last_verdict = verdict
        hashes = list(loop.get("hashes") or [])
        # 多次运行和熔断循环只属于 Agent 版。离线一次运行就是最终结果。
        if self.mode == "online" and not repair_enabled:
            breaker = check_circuit_breaker(
                verdict.get("error_signature_hash"),
                hashes,
                loop["round"],
            )
            if breaker["tripped"] and verdict.get("status") in {"FAIL", "BLOCKED", "PARTIAL"}:
                verdict["next_action"] = "ESCALATE_TO_HUMAN"
                verdict.setdefault("notes", []).extend(breaker["reasons"])
        if verdict.get("error_signature_hash"):
            hashes.append(verdict["error_signature_hash"])
        loop["hashes"] = hashes
        loop["last_status"] = verdict.get("status")
        _write_json(loop_path, loop)

        build = {}
        build_path = self.state / "03_build_evidence.json"
        if build_path.exists():
            try:
                build = json.loads(build_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                build = {}

        previous_repair = (self.state / "l2_l3_repair.json").exists()
        follow_up = (
            self.mode == "online"
            and level in {"L2", "L3"}
            and previous_repair
            and verdict.get("status") in {"PASS", "FAIL"}
        )
        if should_prepare_repair_brief(self.mode, level, verdict, build) or follow_up:
            scope = self._load_scope()
            max_attempts = int(self.config["policy"].get("max_repair_attempts") or 3)
            verdict, repair_summary = prepare_host_repair(
                project_root=self.project_root,
                state_dir=self.state,
                verdict=verdict,
                scope=scope,
                level=level,
                max_attempts=max_attempts,
            )
            last_verdict = verdict
            _write_json(self.state / "06_verdict.json", verdict)
            self._write_report(verdict)
            if verdict.get("status") != "PASS" and repair_summary.get("unfixed"):
                verdict["next_action"] = "ESCALATE_TO_HUMAN"
                _write_json(self.state / "06_verdict.json", verdict)
                self._write_report(verdict)
            elif verdict.get("status") != "PASS" and repair_summary.get("pending"):
                verdict["next_action"] = "HOST_AGENT_FIX"
                _write_json(self.state / "06_verdict.json", verdict)
                self._write_report(verdict)
        elif self.mode == "offline" and level in {"L2", "L3"}:
            verdict.setdefault("notes", [])
            verdict["notes"] = list(verdict.get("notes") or []) + [
                "离线配置工具版不改业务代码，也不把修复交给独立进程。"
            ]
            last_verdict = verdict
            self._write_report(verdict)
        elif level == "L3" and verdict.get("status") == "FAIL" and self.mode != "online":
            verdict["next_action"] = "ESCALATE_TO_HUMAN"
            verdict.setdefault("notes", []).append("L3：需人工确认后才能改代码，已停止")
            last_verdict = verdict
            self._write_report(verdict)

        assert last_verdict is not None
        if self.mode == "online":
            last_verdict = self._apply_online_gate(last_verdict)
        return last_verdict

    def _load_scope(self):
        from dvl.models import ChangeScope, ChangedFile

        scope_data = json.loads((self.state / "01_change_scope.json").read_text(encoding="utf-8"))
        return ChangeScope(
            base=scope_data["base"],
            files=[ChangedFile(**f) for f in scope_data["files"]],
            risk_tags=scope_data["risk_tags"],
            diff_text=scope_data.get("diff_text", ""),
        )

    def _run_once(self, run_id: str, round_no: int, base: str, level: str) -> dict[str, Any]:
        # 每轮清空运行时证据目录内容，但保留目录本身，避免旧截图冒充新证据。
        runtime_dir = self.state / "05_runtime_evidence"
        runtime_dir.mkdir(parents=True, exist_ok=True)

        scope = self._step1_change(run_id, base)
        # 没有本地改动时，点击 DVL 应等同 Gradle Sync + Run：同步配置并启动，不做一次“空验收 PASS”。
        if not scope.files:
            return self._sync_and_launch(run_id, scope)
        # L3 不在这里短路整次验收：只读取证仍然有价值。高风险只阻止后续自动改代码。
        static_rules = None
        if self.mode == "online":
            static_rules = run_online_rules(self.project_root, scope)
            static_rules["run_id"] = run_id
            static_rules["diff_fingerprint"] = getattr(scope, "diff_fingerprint", None)
            _write_json(self.state / "02_static_rules.json", static_rules)
        self._step2_plan(run_id, scope)
        build = self._step3_build(run_id, scope)
        if self.mode == "online":
            self._step3_online_tests(run_id, scope, build)
        repro = build.get("repro_command") or "./gradlew assembleDebug --stacktrace"

        if build.get("blocked_env"):
            evidence = ReadOnlyEvidence(self.state)
            verdict = verify(evidence, run_id, round_no, repro)
            payload = to_dict(verdict)
            payload["diff_fingerprint"] = getattr(scope, "diff_fingerprint", None)
            _write_json(self.state / "06_verdict.json", payload)
            self._step7_close(payload, scope)
            return payload

        device = self._step4_device(run_id, build)
        if device.get("ok"):
            self._step5_runtime(run_id, device, scope)
            if "UI_CHANGED" in scope.risk_tags or any(f.category == "compose" for f in scope.files):
                self._maybe_perf(device)
        else:
            skipped = {"run_id": run_id, "skipped": True, "reason": "no device"}
            if self.mode == "online":
                skipped["pages"] = [
                    {**page, "opened": False, "reason": "no device"}
                    for page in collect_page_targets(
                        self.project_root,
                        scope,
                        application_id=self.config["project"]["application_id"],
                        launch_activity=self.config["project"]["launch_activity"],
                    )
                ]
            _write_json(self.state / "05_runtime_evidence" / "summary.json", skipped)

        if self.mode == "online" and needs_independent_review(scope):
            review = review_high_risk(
                self.project_root,
                scope,
                diff_fingerprint=getattr(scope, "diff_fingerprint", "") or "",
                build=build,
                manifest_judgment=build.get("manifest_judgment"),
                static_rules=static_rules,
            )
            review["run_id"] = run_id
            _write_json(self.state / "06_review.json", review)

        component = self._component()
        if device.get("serial"):
            repro = f"adb -s {device['serial']} shell am start -n {component}"
        evidence = ReadOnlyEvidence(self.state)
        verdict_obj = verify(evidence, run_id, round_no, repro)
        payload = to_dict(verdict_obj)
        payload["mode"] = self.mode
        payload["diff_fingerprint"] = getattr(scope, "diff_fingerprint", None)
        high_risk = [t for t in scope.risk_tags if t in {"PROJECT_GRADLE_CHANGED", "DEPENDENCY_CHANGED", "MANIFEST_CHANGED", "MULTIPROCESS_OR_INIT"}]
        if high_risk:
            payload.setdefault("notes", [])
            payload["notes"] = list(payload.get("notes") or []) + [
                "高风险改动: " + ", ".join(high_risk) + "。工程级 Gradle、依赖、Manifest 或初始化变更需要额外确认构建与启动证据。"
            ]
        _write_json(self.state / "06_verdict.json", payload)
        self._step7_close(payload, scope)
        return payload

    def _sync_and_launch(self, run_id: str, scope) -> dict[str, Any]:
        """无 diff 时只同步并启动。Gradle 成功只说明能编过，启动成功只说明能打开。"""
        self._step2_plan(run_id, scope)
        build = self._step3_build(run_id, scope)
        repro = build.get("repro_command") or "./gradlew assembleDebug --stacktrace"
        if not build.get("success"):
            status = "BLOCKED" if build.get("blocked_env") else "FAIL"
            error_lines = extract_gradle_errors(str(build.get("log") or ""))
            reason = "没有本地改动，但同步/构建失败。"
            if error_lines:
                reason = reason + " " + " | ".join(error_lines)
            payload = {
                "run_id": run_id,
                "round": 1,
                "status": status,
                "blocker_type": "ENV_GRADLE" if build.get("blocked_env") else "BUILD",
                "next_action": "ESCALATE" if build.get("blocked_env") else "FIX",
                "error_signature_hash": "sync-build-failed",
                "repro_command": repro,
                "checks": [{
                    "id": "sync-build",
                    "requirement": "无本地改动时同步并构建",
                    "evidence_type": ["gradle"],
                    "result": "FAIL" if status == "FAIL" else "BLOCKED",
                    "reason": reason,
                }],
                "summary": reason,
                "mode": self.mode,
            }
            _write_json(self.state / "06_verdict.json", payload)
            self._step7_close(payload, scope)
            return payload

        device = self._step4_device(run_id, build)
        launched = False
        if device.get("ok"):
            # 无改动时只启动，等同 Studio 的 Run；不把这次启动冒充成一次完整验收取证。
            adb = AdbTool(self.runner, self.config, sleeper=self.sleeper)
            component = self._component()
            launch = adb.launch_and_capture_log(
                device["serial"],
                self.config["project"]["application_id"],
                component,
            )
            launched = launch.get("launch_code") == 0 and not launch.get("crash")
            repro = f"adb -s {device['serial']} shell am start -n {component}"
            if launch.get("crash"):
                status = "FAIL"
                blocker = "RUNTIME"
            elif launched:
                status = "PASS"
                blocker = "NONE"
            else:
                status = "FAIL"
                blocker = "RUNTIME"
        else:
            status = "BLOCKED"
            blocker = "ENV_DEVICE"
        payload = {
            "run_id": run_id,
            "round": 1,
            "status": status,
            "blocker_type": blocker,
            "next_action": "READY" if status == "PASS" else ("FIX" if status == "FAIL" else "ESCALATE"),
            "error_signature_hash": None if status == "PASS" else ("sync-launch-failed" if status == "FAIL" else "sync-no-device"),
            "repro_command": repro,
            "checks": [
                {
                    "id": "sync-launch",
                    "requirement": "无本地改动：同步配置并启动应用",
                    "evidence_type": ["gradle"],
                    "result": "PASS" if status == "PASS" else status,
                    "reason": "没有本地改动，已按 Gradle Sync + Run 同步并启动。" if status == "PASS" else (
                        "构建已完成，但启动失败或发生崩溃。" if status == "FAIL" else "构建已完成，但没有可用设备，未能启动应用。"
                    ),
                }
            ],
            "summary": (
                "没有本地改动，已按 Gradle Sync + Run 同步并启动。"
                if status == "PASS"
                else ("构建已完成，但启动失败或发生崩溃。" if status == "FAIL" else "构建已完成，但没有可用设备，未能启动应用。")
            ),
            "mode": self.mode,
            "diff_fingerprint": getattr(scope, "diff_fingerprint", None),
            "notes": [
                "本次没有检测到业务代码改动，因此只同步配置并启动应用，没有做完整运行验收。"
            ],
        }
        _write_json(self.state / "06_verdict.json", payload)
        self._step7_close(payload, scope)
        return payload

    def _component(self) -> str:
        app_id = self.config["project"]["application_id"]
        activity = self.config["project"]["launch_activity"]
        if activity.startswith("."):
            return f"{app_id}/{app_id}{activity}"
        if "/" in activity:
            return activity
        return f"{app_id}/{activity}"

    def _step1_change(self, run_id: str, base: str):
        git = GitTool(self.runner, self.project_root)
        scope = git.get_diff(base=base, include_untracked=True)
        fingerprint = diff_fingerprint(self.runner, self.project_root, base=base)
        scope.diff_fingerprint = fingerprint
        payload = to_dict(scope)
        payload["run_id"] = run_id
        payload["diff_fingerprint"] = fingerprint
        _write_json(self.state / "01_change_scope.json", payload)
        _write_json(self.state / "progress.json", {"run_id": run_id, "step": 1})
        return scope

    def _step2_plan(self, run_id: str, scope):
        store = PlaybookStore(lessons_path(self.project_root))
        lessons = store.recall(scope.risk_tags)
        plan = plan_checks(
            scope,
            lessons,
            self.config["project"]["launch_activity"],
            self.config["project"]["application_id"],
            mode=self.mode,
        )
        payload = to_dict(plan)
        payload["run_id"] = run_id
        payload["mode"] = self.mode
        high_risk = [t for t in scope.risk_tags if t in {"PROJECT_GRADLE_CHANGED", "DEPENDENCY_CHANGED", "MANIFEST_CHANGED", "MULTIPROCESS_OR_INIT"}]
        payload["high_risk"] = high_risk
        payload["diff_fingerprint"] = getattr(scope, "diff_fingerprint", None)
        payload["current_fingerprint"] = getattr(scope, "diff_fingerprint", None)
        if self.mode == "online":
            pages = collect_page_targets(
                self.project_root,
                scope,
                application_id=self.config["project"]["application_id"],
                launch_activity=self.config["project"]["launch_activity"],
            )
            payload["pages"] = pages
            payload["require_ui_tree"] = any(
                "ui_tree" in (c.evidence_type or []) for c in plan.checks
            )
            payload["require_tests"] = production_code_changed([f.path for f in scope.files]) and bool(
                find_unit_test_files(self.project_root)
            )
            payload["require_review"] = needs_independent_review(scope)
        _write_json(self.state / "02_verify_plan.json", payload)
        _write_json(self.state / "progress.json", {"run_id": run_id, "step": 2})
        return plan

    def _step3_build(self, run_id: str, scope) -> dict[str, Any]:
        gradle = GradleTool(self.runner, self.project_root, self.config)
        module = self.config["project"]["module"]
        variant = self.config["project"]["variant"]
        assemble = gradle.assemble_task(module, variant)
        tasks = [assemble]
        # 按风险加静态任务：Manifest/资源问题在 lint 和 merger 里比在运行时更便宜。
        if any(t in scope.risk_tags for t in ("MANIFEST_CHANGED", "RESOURCE_DELETED", "UI_CHANGED")):
            tasks.append(gradle.lint_task(module, variant))
        result = gradle.run(tasks)
        log = result.combined
        env = check_env_fault(log)
        success = result.returncode == 0 and env is None
        payload = {
            "run_id": run_id,
            "tasks": tasks,
            "returncode": result.returncode,
            "success": success,
            "timed_out": result.timed_out,
            "blocked_env": bool(env),
            "blocker_type": (env or {}).get("blocker_type"),
            "env_fault": env,
            "log": preserve_build_log(log),
            "compiler_errors": extract_gradle_errors(log, limit=40),
            "log_path": str(self.state / "03_build_log.txt"),
            "repro_command": gradle.repro_command(tasks),
            "manifest_merge": inspect_manifest_merge(self.project_root, variant),
            "r8": inspect_r8_usage(self.project_root, variant),
            "error_signature_hash": None if success else error_signature(log),
        }
        if self.mode == "online" and success:
            payload["manifest_judgment"] = judge_merged_manifest(
                self.project_root,
                variant=variant,
                application_id=self.config["project"]["application_id"],
                launch_activity=self.config["project"]["launch_activity"],
            )
        elif self.mode == "online":
            payload["manifest_judgment"] = {
                "available": False,
                "launch_resolves": False,
                "reason": "构建未成功，未核对合并 Manifest",
            }
        (self.state / "03_build_log.txt").write_text(log, encoding="utf-8")
        _write_json(self.state / "03_build_evidence.json", payload)
        _write_json(self.state / "progress.json", {"run_id": run_id, "step": 3})
        return payload

    def _step3_online_tests(self, run_id: str, scope, build: dict) -> dict[str, Any]:
        test_files = find_unit_test_files(self.project_root)
        required = production_code_changed([f.path for f in scope.files]) and bool(test_files)
        payload: dict[str, Any] = {
            "run_id": run_id,
            "required": required,
            "test_files": test_files,
            "ran": False,
            "ok": not required,
            "log": "",
            "reason": "工程没有单元测试，本次不要求测试日志" if not test_files else "本次没有生产代码变更",
        }
        if not required:
            _write_json(self.state / "03_test_evidence.json", payload)
            return payload
        if not build.get("success"):
            payload["reason"] = "构建未成功，单元测试未跑"
            payload["ok"] = False
            _write_json(self.state / "03_test_evidence.json", payload)
            return payload
        gradle = GradleTool(self.runner, self.project_root, self.config)
        task = gradle.unit_test_task(self.config["project"]["module"], self.config["project"]["variant"])
        result = gradle.run([task])
        log = result.combined
        judged = judge_test_log(log, result.returncode)
        env = check_env_fault(log)
        payload.update(
            {
                "ran": True,
                "task": task,
                "returncode": result.returncode,
                "log": preserve_build_log(log),
                "ok": bool(judged["ok"]) and env is None,
                "ran_count": judged["ran"],
                "reason": "测试被环境故障挡住" if env else judged["reason"],
                "blocked_env": bool(env),
                "repro_command": gradle.repro_command([task]),
            }
        )
        if env:
            payload["ok"] = False
        _write_json(self.state / "03_test_evidence.json", payload)
        (self.state / "03_test_log.txt").write_text(log, encoding="utf-8")
        return payload

    def _open_changed_pages(self, serial, adb, ui, runtime_dir, scope, launch) -> list[dict[str, Any]]:
        targets = collect_page_targets(
            self.project_root,
            scope,
            application_id=self.config["project"]["application_id"],
            launch_activity=self.config["project"]["launch_activity"],
        )
        launch_component = self._component()
        opened_launch = launch.get("launch_code") == 0 and not launch.get("crash")
        pages: list[dict[str, Any]] = []
        for target in targets:
            record = dict(target)
            component = target.get("component")
            if not component:
                record["opened"] = False
                record["reason"] = "找不到可启动的宿主页面"
                pages.append(record)
                continue
            if component == launch_component and opened_launch:
                record["opened"] = True
                record["reason"] = "启动页已打开"
                pages.append(record)
                continue
            started = adb.launch_and_capture_log(
                serial,
                self.config["project"]["application_id"],
                component,
            )
            ok = started.get("launch_code") == 0 and not started.get("crash")
            if ok:
                dump = ui.dump_hierarchy(serial, runtime_dir / f"uidump_{target['name']}.xml")
                shot = ui.screenshot(serial, runtime_dir / f"screenshot_{target['name']}.png")
                record["ui_ok"] = dump.get("ok")
                record["screenshot_ok"] = shot.get("ok")
                record["opened"] = bool(dump.get("ok") and shot.get("ok"))
                record["reason"] = "页面已打开" if record["opened"] else "页面启动后缺少 UI 树或截图"
            else:
                record["opened"] = False
                record["reason"] = "页面启动失败或崩溃"
            pages.append(record)
        return pages

    def _apply_online_gate(self, verdict: dict[str, Any]) -> dict[str, Any]:
        gate = evaluate_gate(self.project_root, base=getattr(self, "base", "HEAD"), runner=self.runner)
        write_gate(self.project_root, gate)
        verdict["gate"] = gate
        if verdict.get("status") == "PASS" and not gate.get("passed"):
            verdict["status"] = "PARTIAL"
            verdict["next_action"] = "ESCALATE_TO_HUMAN"
            verdict.setdefault("notes", [])
            verdict["notes"] = list(verdict.get("notes") or []) + [
                "门禁未通过: " + "; ".join((gate.get("missing") or []) + (gate.get("blockers") or []))
            ]
            self._write_report(verdict)
        else:
            self._write_report(verdict)
        return verdict

    def _step4_device(self, run_id: str, build: dict) -> dict[str, Any]:
        adb = AdbTool(self.runner, self.config, sleeper=self.sleeper)
        prep = adb.prepare_device()
        payload = {"run_id": run_id, **prep}
        if prep.get("ok") and build.get("success"):
            apk = adb.find_apk(
                self.project_root,
                self.config["project"]["module"],
                self.config["project"]["variant"],
            )
            payload["apk"] = str(apk) if apk else None
            if apk:
                install = adb.install(prep["serial"], str(apk), reinstall=True)
                payload["install_code"] = install.returncode
                payload["install_log"] = install.combined[-4000:]
                payload["prepare_state"] = adb.prepare_state(
                    prep["serial"],
                    self.config["project"]["application_id"],
                    clear_data=bool(self.config["device"].get("clear_data_before_test")),
                )
            else:
                payload["ok"] = False
                payload["blocker_type"] = "ENV_DEVICE"
                payload.setdefault("notes", []).append("构建声称成功但未找到 APK，无法安装取证")
        _write_json(self.state / "04_device_context.json", payload)
        _write_json(self.state / "progress.json", {"run_id": run_id, "step": 4})
        return payload

    def _step5_runtime(self, run_id: str, device: dict, scope=None) -> dict[str, Any]:
        serial = device["serial"]
        adb = AdbTool(self.runner, self.config, sleeper=self.sleeper)
        ui = UiTool(self.runner, adb_bin=adb.adb_bin())
        runtime_dir = self.state / "05_runtime_evidence"
        launch = adb.launch_and_capture_log(
            serial,
            self.config["project"]["application_id"],
            self._component(),
        )
        (runtime_dir / "logcat.txt").write_text(launch.get("logcat") or "", encoding="utf-8")
        ui_dump = ui.dump_hierarchy(serial, runtime_dir / "uidump.xml")
        shot = ui.screenshot(serial, runtime_dir / "screenshot.png")
        pages = []
        if self.mode == "online" and scope is not None:
            pages = self._open_changed_pages(serial, adb, ui, runtime_dir, scope, launch)
        summary = {
            "run_id": run_id,
            "serial": serial,
            "pid": launch.get("pid"),
            "run_window_start": launch.get("run_window_start"),
            "run_window_end": launch.get("run_window_end"),
            "logcat": launch.get("logcat"),
            "crash": launch.get("crash"),
            "anr": launch.get("anr"),
            "strictmode": launch.get("strictmode"),
            "ui_ok": ui_dump.get("ok"),
            "ui_nodes": ui_dump.get("nodes"),
            "screenshot_ok": shot.get("ok"),
            "screenshot_path": shot.get("path"),
            "pages": pages,
            "error_signature_hash": error_signature(launch.get("logcat") or "")
            if launch.get("crash") or launch.get("anr")
            else None,
        }
        _write_json(runtime_dir / "summary.json", summary)
        _write_json(self.state / "progress.json", {"run_id": run_id, "step": 5})
        return summary

    def _maybe_perf(self, device: dict) -> None:
        adb = AdbTool(self.runner, self.config, sleeper=self.sleeper)
        perf = PerfTool(self.runner, adb_bin=adb.adb_bin())
        data = perf.collect_startup_and_gfx(
            device["serial"],
            self.config["project"]["application_id"],
            self._component(),
        )
        summary_path = self.state / "05_runtime_evidence" / "summary.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        summary["perf"] = data
        _write_json(summary_path, summary)
        _write_json(self.state / "05_runtime_evidence" / "perf.json", data)

    def _step7_close(self, verdict: dict, scope) -> None:
        self._write_report(verdict)
        # 只沉淀“典型 Android 隐蔽坑”，避免把普通编译错误写进错题本造成噪音。
        interesting = {"DI_CHANGED", "REFLECTION_OR_SERIALIZATION", "RESOURCE_DELETED", "MANIFEST_CHANGED"}
        if verdict.get("status") == "FAIL" and interesting & set(scope.risk_tags):
            store = PlaybookStore(lessons_path(self.project_root))
            store.append(
                {
                    "title": "验收失败的隐蔽风险回归",
                    "tags": sorted(interesting & set(scope.risk_tags)),
                    "check": "复查本次失败相关的 DI/R8/资源/Manifest 运行时证据",
                    "evidence_type": ["logcat", "ui_tree", "screenshot"],
                    "run_id": verdict.get("run_id"),
                    "status": verdict.get("status"),
                }
            )
        _write_json(self.state / "progress.json", {"run_id": verdict.get("run_id"), "step": 7})

    def _write_report(self, verdict: dict) -> None:
        enriched = enrich_verdict(verdict, self.state)
        verdict.clear()
        verdict.update(enriched)
        _write_json(self.state / "06_verdict.json", verdict)
        md = render_markdown(verdict, self.state, extra={"mode": self.mode})
        (self.state / "07_report.md").write_text(md, encoding="utf-8")
        run_path = run_report_path(self.state, str(verdict.get("run_id") or ""))
        run_path.parent.mkdir(parents=True, exist_ok=True)
        run_path.write_text(md, encoding="utf-8")
