"""最小 MCP stdio 服务：把 DVL 工具暴露给 Cursor / Claude Code 等宿主。

决策：MCP stdio 的标准帧是 `Content-Length: N\\r\\n\\r\\n` + JSON 正文。
按行读写 JSON 时，Cursor / Claude Code 等宿主无法完成 initialize，工具面等于不可用。
收尾约定只调用 `dvl_verify`，避免宿主拆开原子工具绕过 7 步状态机。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, BinaryIO, Callable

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


def encode_framed_message(payload: dict) -> bytes:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    return header + body


def read_framed_message(stream: BinaryIO) -> dict | None:
    """读取一条 Content-Length 帧。流结束返回 None。"""
    headers: dict[str, str] = {}
    while True:
        line = stream.readline()
        if not line:
            # 已经读到半截却遇到 EOF，说明不是合法 Content-Length 帧。
            if headers:
                raise ValueError("MCP 帧缺少 Content-Length")
            return None
        if line in (b"\r\n", b"\n"):
            break
        decoded = line.decode("ascii", "replace").strip()
        if ":" not in decoded:
            continue
        key, value = decoded.split(":", 1)
        headers[key.strip().lower()] = value.strip()
    length_raw = headers.get("content-length")
    if not length_raw:
        raise ValueError("MCP 帧缺少 Content-Length")
    length = int(length_raw)
    body = stream.read(length)
    if len(body) < length:
        raise ValueError("MCP 帧正文长度不足")
    return json.loads(body.decode("utf-8"))


class McpApp:
    def __init__(self, default_project: Path):
        self.default_project = default_project
        self.runner = SubprocessRunner()

    def tools(self) -> list[dict]:
        names = [
            ("dvl_init", "初始化 .dvl 配置，并探测 applicationId 与启动 Activity"),
            ("dvl_verify", "收尾验收：运行完整 7 步状态机并返回 07_report.md 路径。宿主完成 Android 改动后应调用本工具，不要拆开原子步骤。"),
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
                "inputSchema": {
                    "type": "object",
                    "additionalProperties": True,
                    "properties": {
                        "project": {"type": "string", "description": "Android 工程根目录"},
                        "base": {"type": "string", "description": "git diff 基线，默认 HEAD"},
                        "level": {"type": "string", "description": "L1 / L2 / L3"},
                        "agent_model": {"type": "string", "description": "当前宿主 Agent 的模型，修复 Agent 必须使用同一模型"},
                    },
                },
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
        from dvl.mode import resolve_mode

        machine = StateMachine(project, runner=self.runner)
        # MCP 由 Agent 宿主调用，按在线版专项清单验收。
        verdict = machine.run(
            base=arguments.get("base", "HEAD"),
            level=arguments.get("level"),
            mode=resolve_mode(arguments.get("mode") or "online"),
            agent_model=arguments.get("agent_model"),
        )
        report = state_dir(project) / "07_report.md"
        return {
            "verdict": verdict,
            "report": str(report),
            "report_markdown": report.read_text(encoding="utf-8") if report.exists() else "",
        }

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


def handle_rpc(app: McpApp, msg: dict) -> dict | None:
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        return _ok(
            mid,
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "droidverify-loop", "version": "0.1.5"},
            },
        )
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return _ok(mid, {"tools": app.tools()})
    if method == "tools/call":
        params = msg.get("params") or {}
        try:
            result = app.call(params.get("name"), params.get("arguments") or {})
            return _ok(mid, {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]})
        except Exception as exc:  # noqa: BLE001 — MCP 需把错误返回给宿主，而不是让服务崩溃
            return _err(mid, -32000, str(exc))
    if method == "ping":
        return _ok(mid, {})
    if mid is None:
        return None
    return _err(mid, -32601, f"unknown method {method}")


def serve_stdio(default_project: Path) -> None:
    app = McpApp(default_project)
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    while True:
        try:
            msg = read_framed_message(stdin)
        except (ValueError, json.JSONDecodeError):
            break
        if msg is None:
            break
        resp = handle_rpc(app, msg)
        if resp is None:
            continue
        stdout.write(encode_framed_message(resp))
        stdout.flush()
