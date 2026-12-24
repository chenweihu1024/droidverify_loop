"""dvl init：只新增 .dvl/，不改业务 Gradle。"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from dvl.config import DEFAULT_CONFIG, config_path, dvl_dir, dump_config, lessons_path, state_dir
from dvl.detect import detect_android_project
from dvl.studio import write_studio_files

GITIGNORE_LINE = ".dvl/dvl-state/"

AGENT_PROMPT_NAME = "AGENT_PROMPT.md"


def bundled_agent_prompt() -> str:
    here = Path(__file__).resolve().parent
    # 安装后说明书在包旁；开发态则回退到仓库根目录。
    candidates = [here / AGENT_PROMPT_NAME, here.parent / AGENT_PROMPT_NAME]
    for path in candidates:
        if path.is_file():
            return path.read_text(encoding="utf-8")
    return (
        "改完 Android 代码后，在工程根目录运行 `dvl verify`，"
        "并阅读 `.dvl/dvl-state/07_report.md`。收尾不要拆开调用 gradle/adb 原子步骤。\n"
    )


def init_project(project_root: Path) -> dict:
    root = project_root.resolve()
    dvl_dir(root).mkdir(parents=True, exist_ok=True)
    state_dir(root).mkdir(parents=True, exist_ok=True)
    cfg_path = config_path(root)
    created: list[str] = []
    detection = detect_android_project(root)
    wrote_config = False

    if not cfg_path.exists():
        config = deepcopy(DEFAULT_CONFIG)
        # 只在探测成功时覆盖占位值；失败则留下示例值，并在返回结果里写明原因。
        if detection.get("module"):
            config["project"]["module"] = detection["module"]
        if detection.get("application_id"):
            config["project"]["application_id"] = detection["application_id"]
        if detection.get("launch_activity"):
            config["project"]["launch_activity"] = detection["launch_activity"]
        cfg_path.write_text(dump_config(config), encoding="utf-8")
        created.append(str(cfg_path))
        wrote_config = True

    lessons = lessons_path(root)
    if not lessons.exists():
        lessons.write_text("", encoding="utf-8")
        created.append(str(lessons))

    prompt_path = dvl_dir(root) / AGENT_PROMPT_NAME
    if not prompt_path.exists():
        prompt_path.write_text(bundled_agent_prompt(), encoding="utf-8")
        created.append(str(prompt_path))

    studio = write_studio_files(root, write_idea=False)
    created.extend(studio["written"])

    gitignore = root / ".gitignore"
    existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    if GITIGNORE_LINE not in existing.splitlines():
        prefix = "" if existing.endswith("\n") or existing == "" else "\n"
        gitignore.write_text(existing + prefix + GITIGNORE_LINE + "\n", encoding="utf-8")
        created.append(str(gitignore))

    return {
        "project_root": str(root),
        "created": created,
        "config": str(cfg_path),
        "wrote_config": wrote_config,
        "detection": detection,
        "studio": studio,
        "warnings": detection.get("warnings") or [],
    }
