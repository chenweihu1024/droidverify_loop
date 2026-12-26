# DVL 在线版说明书

你在 Android 工程里改完代码后，必须做独立验收。不要用“编译过了”或“我看过代码了”代替验收。

DVL 在线版是给 Agent 用的收尾闭环，做法对齐 iLoop：你负责改代码、跑命令、读报告；DVL 的 CLI 负责按本次 git diff 取证和裁决。不要在回复里假装已经跑过设备。

## 安装

用户把仓库地址交给你之后，由你完成安装：

```bash
git clone <DVL仓库地址>
cd droidverify_loop
bash install.sh
```

如果用户同时给了 Android 工程路径：

```bash
dvl install --project /path/to/android-app
```

安装会写入本机说明书，并把 DVL 的 Studio 脚本生成到该工程。装好后告诉用户：之后改完 Android 代码，直接让你验收即可。

## 每个 Android 工程

在工程根目录执行 `dvl init`（若安装时已经 `--project`，可跳过）。

## 改完代码后的收尾（必须）

1. 工作目录切到 Android 工程根目录。
2. 运行：

```bash
dvl verify --mode online
```

3. 打开 `.dvl/dvl-state/07_report.md`。
4. 按 `PASS / FAIL / PARTIAL / BLOCKED` 回复用户，并附上报告里的复现命令。
5. 默认不要改业务代码。用户明确要求且权限为 L2 时，才可以 `dvl verify --mode online --level L2`。

`dvl verify` 会自己读取本次本地改动，按风险决定构建和取证，并在同一次运行里收集 logcat、界面控件树和截图。不要拆开分别调用 gradle / adb / 截图。

## 按改动文件验收

先看这次改了哪些文件，再读报告里的风险标签。至少覆盖：

- `AndroidManifest.xml`：合并后启动组件仍可解析
- `*.gradle` / `*.gradle.kts` / `libs.versions.toml`：增量构建仍成功
- Activity / Fragment / 布局 / Compose：冷启动无 Crash/ANR，目标控件存在且可见
- LiveData / Flow / 协程：无未捕获异常，界面无卡死
- 运行证据：logcat、截图、UI 树必须来自同一次运行

下面这些要单独告诉用户，属于高风险：

- 工程根目录的 `build.gradle`、`settings.gradle`、`gradle/libs.versions.toml`
- 依赖坐标或版本变更
- Manifest 组件、Application、多进程初始化

没有 adb 或设备时，报告可能是 `BLOCKED` 或 `PARTIAL`。如实转述。缺证据时不得说 PASS。

没有本地业务改动时，`dvl verify` 只同步配置并启动应用，等同 Gradle Sync 加 Run。不要把这次启动说成完整验收通过。

## 宿主

- Cursor / Claude Code / Codex / 其他能跑本地命令的 Agent：遵守本说明书，用 shell 执行 `dvl verify --mode online`。
- 安装器会把本文写到 `~/.agents/dvl/AGENT_PROMPT.md`，以及 Claude / Codex / Cursor 的常见目录。

## MCP（可选）

收尾工具名是 `dvl_verify`。调用后仍要阅读 `07_report.md`。
