"""最小 MCP stdio 服务：把 DVL 工具暴露给 Cursor / Claude Code 等宿主。

决策：MVP 不引入额外 MCP SDK，按 JSON-RPC 实现 initialize / tools/list / tools/call。
宿主只需在任务收尾调用 dvl_verify，并阅读 07_report.md。Verifier 相关工具保持只读。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable

from dvl.circuit_breaker import check_circuit_breaker
from dvl.config import lessons_path, load_config, state_dir
from dvl.init_cmd import init_project
from dvl.models import to_dict
from dvl.runner import SubprocessRunner
from dvl.state_machine import StateMachine
from dvl.tools.adb_tool import AdbTool
from dvl.tools.android_static import classify_files, inspect_manifest_merge, inspect_r8_usage
from dvl.tools.git_tool import GitTool
from dvl.tools.gradle_tool import GradleTool, check_env_fault
from dvl.tools.perf_tool import PerfTool
from dvl.tools.playbook_store import PlaybookStore
from dvl.tools.report_tool import render_markdown
from dvl.tools.ui_tool import UiTool


def _ok(id_: Any, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def _err(id_: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


class McpApp:
    def __init__(self, default_project: Path):
        self.default_project = default_project
        self.runner = SubprocessRunner()

    def tools(self) -> list[dict]:
        names = [
            ("dvl_init", "初始化 .dvl 配置"),
            ("dvl_verify", "运行完整 7 步验收并返回报告路径"),
            ("git_get_diff", "读取 git diff 与未跟踪文件"),
            ("android_static_classify_files", "按路径/内容给变更打风险标签"),
            ("playbook_recall", "按标签召回错题本"),
            ("playbook_append", "追加错题"),
            ("gradle_run", "执行 gradlew 任务"),
            ("gradle_check_env_fault", "判断构建日志是否为环境故障"),
            ("inspect_manifest_merge", "查看 Manifest Merger 产物"),
            ("inspect_r8_usage", "查看 R8 mapping/usage"),
            ("adb_list_devices", "列出 adb 设备"),
            ("adb_boot_avd_if_needed", "无设备时拉起 AVD"),
            ("adb_install", "安装 APK"),
            ("ui_dump_hierarchy", "导出 UI 树"),
            ("ui_screenshot", "截图到 dvl-state"),
            ("perf_collect_startup_and_gfx", "采集启动耗时与掉帧"),
            ("state_machine_check_circuit_breaker", "检查熔断"),
            ("report_render_markdown", "渲染 Markdown 报告"),
        ]
        return [
            {
                "name": name,
                "description": desc,
                "inputSchema": {"type": "object", "additionalProperties": True},
            }
            for name, desc in names
        ]

    def call(self, name: str, arguments: dict) -> Any:
        project = Path(arguments.get("project") or self.default_project)
        handler: dict[str, Callable[[], Any]] = {
            "dvl_init": lambda: init_project(project),
            "dvl_verify": lambda: self._verify(project, arguments),
            "git_get_diff": lambda: to_dict(
                GitTool(self.runner, project).get_diff(
                    base=arguments.get("base", "HEAD"),
                    include_untracked=arguments.get("include_untracked", True),
                )
            ),
            "android_static_classify_files": lambda: classify_files(arguments.get("diff_files") or []),
            "playbook_recall": lambda: PlaybookStore(lessons_path(project)).recall(arguments.get("tags") or []),
            "playbook_append": lambda: self._append(project, arguments),
            "gradle_run": lambda: self._gradle_run(project, arguments),
            "gradle_check_env_fault": lambda: check_env_fault(arguments.get("stderr") or arguments.get("text") or ""),
            "inspect_manifest_merge": lambda: inspect_manifest_merge(project, arguments.get("variant", "debug")),
            "inspect_r8_usage": lambda: inspect_r8_usage(project, arguments.get("variant", "debug")),
            "adb_list_devices": lambda: [d.__dict__ for d in AdbTool(self.runner, load_config(project)).list_devices()],
            "adb_boot_avd_if_needed": lambda: AdbTool(self.runner, load_config(project)).boot_avd_if_needed(
                arguments.get("avd_name")
            ),
            "adb_install": lambda: AdbTool(self.runner, load_config(project))
            .install(arguments["device_id"], arguments["apk_path"], arguments.get("reinstall", True))
            .__dict__,
            "ui_dump_hierarchy": lambda: UiTool(self.runner).dump_hierarchy(
                arguments["device_id"], state_dir(project) / "05_runtime_evidence" / "uidump.xml"
            ),
            "ui_screenshot": lambda: UiTool(self.runner).screenshot(
                arguments["device_id"], state_dir(project) / "05_runtime_evidence" / "screenshot.png"
            ),
            "perf_collect_startup_and_gfx": lambda: PerfTool(self.runner).collect_startup_and_gfx(
                arguments["device_id"], arguments["pkg"], arguments["component"]
            ),
            "state_machine_check_circuit_breaker": lambda: check_circuit_breaker(
                arguments.get("error_hash"),
                arguments.get("previous_hashes") or [],
                int(arguments.get("round_count") or 0),
            ),
            "report_render_markdown": lambda: self._render(project),
        }
        if name not in handler:
            raise KeyError(name)
        return handler[name]()

    def _verify(self, project: Path, arguments: dict) -> dict:
        machine = StateMachine(project, runner=self.runner)
        verdict = machine.run(base=arguments.get("base", "HEAD"), level=arguments.get("level"))
        return {"verdict": verdict, "report": str(state_dir(project) / "07_report.md")}

    def _append(self, project: Path, arguments: dict) -> dict:
        PlaybookStore(lessons_path(project)).append(arguments.get("lesson_entry") or arguments)
        return {"ok": True}

    def _gradle_run(self, project: Path, arguments: dict) -> dict:
        cfg = load_config(project)
        result = GradleTool(self.runner, project, cfg).run(
            arguments.get("tasks") or [],
            variant=arguments.get("variant"),
            flags=arguments.get("flags"),
        )
        return {
            "returncode": result.returncode,
            "stdout": result.stdout[-8000:],
            "stderr": result.stderr[-8000:],
            "env_fault": check_env_fault(result.combined),
        }

    def _render(self, project: Path) -> str:
        verdict_path = state_dir(project) / "06_verdict.json"
        verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
        return render_markdown(verdict, state_dir(project))


def serve_stdio(default_project: Path) -> None:
    app = McpApp(default_project)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        mid = msg.get("id")
        method = msg.get("method")
        if method == "initialize":
            resp = _ok(
                mid,
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "droidverify-loop", "version": "0.1.0"},
                },
            )
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            resp = _ok(mid, {"tools": app.tools()})
        elif method == "tools/call":
            params = msg.get("params") or {}
            try:
                result = app.call(params.get("name"), params.get("arguments") or {})
                resp = _ok(mid, {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]})
            except Exception as exc:  # noqa: BLE001 — MCP 需把错误返回给宿主，而不是让服务崩溃
                resp = _err(mid, -32000, str(exc))
        elif method == "ping":
            resp = _ok(mid, {})
        else:
            if mid is None:
                continue
            resp = _err(mid, -32601, f"unknown method {method}")
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()
