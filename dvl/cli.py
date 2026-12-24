"""CLI：dvl init / dvl verify / dvl mcp / dvl studio-setup。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from dvl.init_cmd import init_project
from dvl.mcp_server import serve_stdio
from dvl.state_machine import StateMachine
from dvl.studio import studio_setup


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dvl", description="DroidVerify Loop — Android 交付验收")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="在 Android 工程根目录生成 .dvl/config.yaml")
    p_init.add_argument("--project", default=".", help="工程根目录")

    p_verify = sub.add_parser("verify", help="按 7 步状态机跑一轮 L1 验收")
    p_verify.add_argument("--project", default=".", help="工程根目录")
    p_verify.add_argument("--base", default="HEAD", help="git diff 基线，默认 HEAD（未提交变更）")
    p_verify.add_argument("--level", default=None, help="L1 / L2 / L3，默认读配置")
    p_verify.add_argument("--fresh", action="store_true", help="忽略上次 loop 状态，重新计数")

    p_mcp = sub.add_parser("mcp", help="以 Content-Length 帧的 stdio MCP Server 提供工具")
    p_mcp.add_argument("--project", default=".", help="默认工程根目录")

    p_studio = sub.add_parser("studio-setup", help="生成 Android Studio External Tools / Run Configuration")
    p_studio.add_argument("--project", default=".", help="Android 工程根目录")
    p_studio.add_argument(
        "--write-idea",
        action="store_true",
        help="若工程已有 .idea/，把 DVL Verify 运行配置写进 .idea/runConfigurations/",
    )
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
        machine = StateMachine(root)
        if args.fresh:
            loop = machine.state / "loop.json"
            if loop.exists():
                loop.unlink()
        verdict = machine.run(base=args.base, level=args.level, resume=not args.fresh)
        report = machine.state / "07_report.md"
        print(report.read_text(encoding="utf-8") if report.exists() else json.dumps(verdict, ensure_ascii=False, indent=2))
        status = verdict.get("status")
        if status == "PASS":
            return 0
        if status == "PARTIAL":
            return 3
        if status == "BLOCKED":
            return 4
        return 2
    if args.cmd == "mcp":
        serve_stdio(Path(args.project))
        return 0
    if args.cmd == "studio-setup":
        result = studio_setup(Path(args.project), write_idea=args.write_idea)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
