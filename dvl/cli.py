"""CLI：dvl init / verify / install / update / mcp / studio-setup / track-git。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from dvl.config import config_path
from dvl.gate import collect_impact, collect_status, evaluate_gate, write_gate
from dvl.git_ignore import disable_tracking, enable_tracking
from dvl.init_cmd import init_project
from dvl.install import install_dvl
from dvl.mcp_server import serve_stdio
from dvl.mode import resolve_mode
from dvl.state_machine import StateMachine
from dvl.studio import studio_setup
from dvl.tools.report_open import open_verification_report, run_report_path
from dvl.update import update_dvl


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dvl", description="DroidVerify Loop — Android 交付验收")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="在 Android 工程根目录生成 .dvl/config.yaml")
    p_init.add_argument("--project", default=".", help="工程根目录")

    p_verify = sub.add_parser("verify", help="按本次 git diff 跑验收；无改动时同步并启动")
    p_verify.add_argument("--project", default=".", help="工程根目录")
    p_verify.add_argument("--base", default="HEAD", help="git diff 基线，默认 HEAD（未提交变更）")
    p_verify.add_argument("--level", default=None, help="L1 / L2 / L3，默认读配置")
    p_verify.add_argument(
        "--agent-model",
        default=None,
        help="保留兼容。DVL 不再据此拉起独立修复进程；L2/L3 由当前对话 Agent 按报告修复",
    )
    p_verify.add_argument("--fresh", action="store_true", help="忽略上次 loop 状态，重新计数")
    p_verify.add_argument(
        "--mode",
        default="auto",
        choices=["auto", "offline", "online"],
        help="offline=Studio 离线配置工具验收；online=Agent 在线专项；auto=装过在线版则 online",
    )

    p_install = sub.add_parser("install", help="安装 CLI，并按需写入在线版 Agent 说明书")
    p_install.add_argument("--source", default=".", help="DVL 仓库根目录")
    p_install.add_argument("--home", default=None, help="安装目标家目录，默认当前用户")
    p_install.add_argument("--project", default=None, help="同时初始化的 Android 工程根目录")
    p_install.add_argument("--offline-only", action="store_true", help="只装离线配置工具 CLI，不写 Agent 说明书")
    p_install.add_argument("--skip-pip", action="store_true", help="跳过 pip install，供已安装环境或测试使用")

    p_update = sub.add_parser("update", help="把已安装的 DVL 同步到 GitHub main，无需手工重装")
    p_update.add_argument("--home", default=None, help="安装目标家目录，默认当前用户")
    p_update.add_argument("--skip-pip", action="store_true", help="跳过 pip install，供测试使用")

    p_mcp = sub.add_parser("mcp", help="以 Content-Length 帧的 stdio MCP Server 提供工具")
    p_mcp.add_argument("--project", default=".", help="默认工程根目录")

    p_studio = sub.add_parser("studio-setup", help="重新生成 Android Studio 运行配置和离线配置工具验收脚本")
    p_studio.add_argument("--project", default=".", help="Android 工程根目录")
    p_studio.add_argument(
        "--write-idea",
        action="store_true",
        default=True,
        help="把 DVL Verify 运行配置写进 .idea/runConfigurations/ 和 .run/（默认开启）",
    )
    p_studio.add_argument(
        "--skip-idea",
        action="store_true",
        help="只刷新 .dvl/studio/，不写 .idea/runConfigurations/",
    )

    p_track = sub.add_parser("track-git", help="允许把 DVL 文件纳入 git 跟踪")
    p_track.add_argument("--project", default=".", help="Android 工程根目录")

    p_untrack = sub.add_parser("untrack-git", help="恢复默认：git 忽略 DVL 文件")
    p_untrack.add_argument("--project", default=".", help="Android 工程根目录")

    p_impact = sub.add_parser("impact", help="查看本次改动、风险、页面和 diff 指纹")
    p_impact.add_argument("--project", default=".", help="工程根目录")
    p_impact.add_argument("--base", default="HEAD", help="git diff 基线")

    p_status = sub.add_parser("status", help="查看证据是否齐全、是否过期；只读，退出 0")
    p_status.add_argument("--project", default=".", help="工程根目录")
    p_status.add_argument("--base", default="HEAD", help="git diff 基线")

    p_gate = sub.add_parser("gate", help="交付门禁：证据齐全且结论 PASS 时退出 0")
    p_gate.add_argument("--project", default=".", help="工程根目录")
    p_gate.add_argument("--base", default="HEAD", help="git diff 基线")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "init":
        result = init_project(Path(args.project))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        for warning in result.get("warnings") or []:
            print(f"WARNING: {warning}", file=sys.stderr)
        return 0
    if args.cmd == "verify":
        root = Path(args.project)
        # 点击 DVL 时若还没配置，先同步配置，行为对齐 Gradle Sync。
        if not config_path(root).exists():
            init_project(root)
        home = Path.home()
        mode = resolve_mode(None if args.mode == "auto" else args.mode, home=home)
        machine = StateMachine(root)
        offline = mode == "offline"
        fresh = bool(args.fresh) or offline
        if fresh:
            for name in ("loop.json", "l2_l3_repair.json", "repair_brief.md"):
                path = machine.state / name
                if path.exists():
                    path.unlink()
        verdict = machine.run(
            base=args.base,
            level=args.level,
            resume=not fresh,
            mode=mode,
            agent_model=args.agent_model,
        )
        report = machine.state / "07_report.md"
        print(report.read_text(encoding="utf-8") if report.exists() else json.dumps(verdict, ensure_ascii=False, indent=2))
        if offline:
            run_report = run_report_path(machine.state, str(verdict.get("run_id") or ""))
            target = run_report if run_report.exists() else report
            opened = open_verification_report(target)
            if not opened.get("opened"):
                print(f"报告路径: {opened['path']}")
        status = verdict.get("status")
        if status == "PASS":
            return 0
        if status == "PARTIAL":
            return 3
        if status == "BLOCKED":
            return 4
        return 2
    if args.cmd == "install":
        result = install_dvl(
            source=Path(args.source),
            home=Path(args.home) if args.home else None,
            project=Path(args.project) if args.project else None,
            offline_only=args.offline_only,
            skip_pip=args.skip_pip,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "update":
        result = update_dvl(
            home=Path(args.home) if args.home else None,
            skip_pip=args.skip_pip,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    if args.cmd == "mcp":
        serve_stdio(Path(args.project))
        return 0
    if args.cmd == "studio-setup":
        result = studio_setup(Path(args.project), write_idea=not args.skip_idea)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "track-git":
        try:
            result = enable_tracking(Path(args.project))
        except FileNotFoundError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "impact":
        root = Path(args.project)
        print(json.dumps(collect_impact(root, base=args.base), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "status":
        root = Path(args.project)
        print(json.dumps(collect_status(root, base=args.base), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "gate":
        root = Path(args.project)
        payload = evaluate_gate(root, base=args.base)
        if config_path(root).exists():
            write_gate(root, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload.get("passed") else 1
    if args.cmd == "untrack-git":
        try:
            result = disable_tracking(Path(args.project))
        except FileNotFoundError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
