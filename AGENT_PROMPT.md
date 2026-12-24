# DVL Agent 说明书

你在 Android 工程里改完代码后，必须做独立验收。不要用“编译过了”或“我看过代码了”代替验收。

## 安装到 PATH

```bash
cd /path/to/droidverify_loop
python3 -m pip install -e .
export PATH="$HOME/.local/bin:$PATH"
command -v dvl || python3 -m dvl --help
```

若 shell 找不到 `dvl`，一律改用 `python3 -m dvl`。

## 每个 Android 工程只需一次

在 **Android 工程根目录**（有 `settings.gradle` / `gradlew` 的那一层）执行：

```bash
dvl init
```

`dvl init` 会尝试读取真实 `applicationId` 和 LAUNCHER Activity。若输出里有 warnings，先改 `.dvl/config.yaml` 再验收。

## 改完代码后的收尾（必须）

1. 工作目录切到 Android 工程根目录。
2. 运行：

```bash
dvl verify
```

3. 打开并阅读 `.dvl/dvl-state/07_report.md`。
4. 按报告里的 `PASS / FAIL / PARTIAL / BLOCKED` 回复用户。把报告结论和复现命令告诉用户。
5. 默认不要改业务代码。用户明确要求且权限为 L2 时，才可以 `dvl verify --level L2`。

`dvl verify` 会自己跑 Gradle、设备取证、独立裁决并写报告。不要拆开分别调用 `gradle_run`、`adb_install`、`ui_screenshot`。

没有 adb 或设备时，报告可能是 `BLOCKED`。如实转述，不要编造运行结果。

## 宿主怎么接入

- **Cursor**：把本文件内容放进项目规则，或在对话里要求遵守本说明书。Agent 用 shell 执行 `dvl verify`。
- **Claude Code**：把本文件内容写入工程的 `CLAUDE.md`，或作为项目说明加载。
- **Codex**：把本文件内容作为任务收尾说明；同样用 shell 跑 `dvl verify`。

## MCP（可选）

若宿主已配置 MCP，收尾工具名是 **`dvl_verify`**。调用后仍要阅读返回的 `07_report.md`。
MCP 服务命令：`dvl mcp --project <Android工程根目录>`。传输使用 Content-Length 帧。
