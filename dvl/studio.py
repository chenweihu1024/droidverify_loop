"""生成 Android Studio 可导入的 External Tools / Run Configuration。

决策：PRD 第八节要求 MVP 不做 IDE 插件。Studio 的 External Tools 和 Shell Script
本质上是“在指定工作目录执行一条本地命令”。因此只要生成配置，让工作目录固定为
Android 工程根，并调用 `dvl verify`，一键就会走完整 7 步并写出报告。
导入格式随 Studio 版本可能不完全兼容，所以同时给出包装脚本和手工填写步骤。
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from dvl.config import dvl_dir

STUDIO_DIRNAME = "studio"
WRAPPER_NAME = "dvl-verify.sh"
EXTERNAL_TOOLS_NAME = "external-tools.xml"
RUN_CONFIG_NAME = "DVL_Verify.run.xml"
IDEA_RUN_CONFIG_NAME = "DVL_Verify.xml"
SHARED_RUN_DIRNAME = ".run"


def studio_dir(project_root: Path) -> Path:
    return dvl_dir(project_root) / STUDIO_DIRNAME


def wrapper_script_text() -> str:
    return """#!/usr/bin/env bash
# Android Studio 从桌面启动时，PATH 经常不含 ~/.local/bin。
# 先找 dvl，找不到再退回 python3 -m dvl。工作目录由调用方设为工程根。
set -euo pipefail
ROOT="${1:-.}"
cd "$ROOT"
# Studio 按钮走离线版：不依赖 Agent。没有本地改动时，verify 会退化成同步配置并启动应用。
# --fresh：每次点击都是一次新的验收，避免沿用上次 loop 的旧 run_id 和轮次。
if command -v dvl >/dev/null 2>&1; then
  exec dvl verify --project "$ROOT" --mode offline --fresh
fi
exec python3 -m dvl verify --project "$ROOT" --mode offline --fresh
"""


def external_tools_xml(wrapper_abs: str) -> str:
    # $ProjectFileDir$ 是 External Tools 宏，展开为当前打开工程的根目录。
    return f"""<toolSet name="External Tools">
  <tool name="DVL Verify" description="Run dvl verify from the Android project root" showInMainMenu="true" showInEditor="false" showInProject="true" showInSearchPopup="true" disabled="false" useConsole="true" showConsoleOnStdOut="true" showConsoleOnStdErr="true" synchronizeAfterRun="true">
    <exec>
      <option name="COMMAND" value="{wrapper_abs}" />
      <option name="PARAMETERS" value="$ProjectFileDir$" />
      <option name="WORKING_DIRECTORY" value="$ProjectFileDir$" />
    </exec>
  </tool>
</toolSet>
"""


def run_configuration_xml(wrapper_abs: str) -> str:
    # Shell Script 运行配置可复制到 .idea/runConfigurations/，出现在 Studio 运行下拉框。
    return f"""<component name="ProjectRunConfigurationManager">
  <configuration default="false" name="DVL Verify" type="ShConfigurationType" factoryName="Shell Script">
    <option name="SCRIPT_TEXT" value="" />
    <option name="INDEPENDENT_SCRIPT_PATH" value="true" />
    <option name="SCRIPT_PATH" value="{wrapper_abs}" />
    <option name="SCRIPT_OPTIONS" value="$PROJECT_DIR$" />
    <option name="INDEPENDENT_SCRIPT_WORKING_DIRECTORY" value="true" />
    <option name="SCRIPT_WORKING_DIRECTORY" value="$PROJECT_DIR$" />
    <option name="INDEPENDENT_INTERPRETER_PATH" value="true" />
    <option name="INTERPRETER_PATH" value="/bin/bash" />
    <option name="EXECUTE_IN_TERMINAL" value="false" />
    <option name="EXECUTE_SCRIPT_FILE" value="true" />
    <envs />
    <method v="2" />
  </configuration>
</component>
"""


def shared_run_configuration_path(project_root: Path) -> Path:
    return project_root / SHARED_RUN_DIRNAME / RUN_CONFIG_NAME


def idea_run_configuration_path(project_root: Path) -> Path:
    return project_root / ".idea" / "runConfigurations" / IDEA_RUN_CONFIG_NAME


def write_studio_files(project_root: Path, write_idea: bool = True) -> dict:
    root = project_root.resolve()
    out = studio_dir(root)
    out.mkdir(parents=True, exist_ok=True)

    wrapper = out / WRAPPER_NAME
    wrapper.write_text(wrapper_script_text(), encoding="utf-8")
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)

    wrapper_abs = str(wrapper)
    tools_path = out / EXTERNAL_TOOLS_NAME
    tools_path.write_text(external_tools_xml(wrapper_abs), encoding="utf-8")
    run_path = out / RUN_CONFIG_NAME
    run_xml = run_configuration_xml(wrapper_abs)
    run_path.write_text(run_xml, encoding="utf-8")

    written = [str(wrapper), str(tools_path), str(run_path)]
    shared_copy = None
    idea_copy = None
    # `.run/` 是 Studio / IDEA 打开工程时会读取的共享运行配置，不依赖用户先生成 .idea。
    shared_dest = shared_run_configuration_path(root)
    shared_dest.parent.mkdir(parents=True, exist_ok=True)
    shared_dest.write_text(run_xml, encoding="utf-8")
    shared_copy = str(shared_dest)
    written.append(shared_copy)

    # 运行按钮旁的下拉框读取 .idea/runConfigurations。没有 .idea 时也先写好，打开工程即可用。
    if write_idea:
        dest = idea_run_configuration_path(root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(run_xml, encoding="utf-8")
        idea_copy = str(dest)
        written.append(idea_copy)

    return {
        "studio_dir": str(out),
        "wrapper": wrapper_abs,
        "external_tools": str(tools_path),
        "run_configuration": str(run_path),
        "shared_run_configuration": shared_copy,
        "idea_run_configuration": idea_copy,
        "written": written,
        "working_directory": str(root),
        "manual_external_tools": {
            "menu": "File | Settings | Tools | External Tools  (macOS: Android Studio | Settings | Tools | External Tools)",
            "name": "DVL Verify",
            "program": wrapper_abs,
            "arguments": "$ProjectFileDir$",
            "working_directory": "$ProjectFileDir$",
        },
    }


def studio_setup(project_root: Path, write_idea: bool = True) -> dict:
    root = project_root.resolve()
    if not dvl_dir(root).exists():
        raise FileNotFoundError(f"未找到 {dvl_dir(root)}，请先在工程根目录运行 dvl init")
    result = write_studio_files(root, write_idea=write_idea)
    result["project_root"] = str(root)
    result["path_hint"] = os.environ.get("PATH", "")
    return result
