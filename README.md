# DroidVerify Loop (DVL)

DVL 是面向 Android 工程的交付后验收工具。它不替代写代码的 Agent，而是在改动之后用 **git diff → 构建 → 设备取证 → 独立裁决** 给出 `PASS / FAIL / PARTIAL / BLOCKED`。

默认权限是 **L1**：只验收，不改业务代码。MVP 不提供 Android Studio 插件。人和 Agent 都走同一条命令：`dvl verify`。

## 1. 安装并把 `dvl` 放到 PATH

需要 Python 3.10+。本仓库不捆绑 Android SDK。

```bash
cd /path/to/droidverify_loop
bash scripts/install.sh
# 或
python3 -m pip install -e .
```

若当前 shell 找不到 `dvl`：

```bash
export PATH="$HOME/.local/bin:$PATH"
# 仍然找不到时：
python3 -m dvl --help
```

**为什么这一步有效：** 后面无论是终端、Android Studio 外部工具，还是 Cursor / Claude Code / Codex，真正执行的都是本机这条 CLI。先保证命令能被找到，一键入口才有东西可调。

真机/模拟器验收还需要本机可找到：`git`、工程里的 `./gradlew`、`adb`，以及可选的 `emulator`。

## 2. 在 Android 工程根目录初始化

```bash
cd /path/to/your-android-app
dvl init
```

会生成：

- `.dvl/config.yaml`：模块、包名、启动 Activity、设备策略、权限档
- `.dvl/lessons.jsonl`：团队错题本（建议提交）
- `.dvl/AGENT_PROMPT.md`：给 Agent 的收尾说明书
- `.dvl/studio/`：Studio 包装脚本、External Tools XML、Run Configuration XML
- `.dvl/dvl-state/`：本次运行状态、日志、截图（已写入 `.gitignore`）

`dvl init` 会只读 `build.gradle` / `build.gradle.kts` 和 `AndroidManifest.xml`，尝试填入真实 `applicationId` 与 LAUNCHER Activity。它不修改 `build.gradle`。若探测失败，配置保留占位值，并在命令输出里给出 WARNING，这时需要手工改 `.dvl/config.yaml`。

**为什么这一步有效：** 验收要启动正确的包和入口 Activity。把项目差异收敛到 `.dvl/config.yaml`，业务 Gradle 保持原样。

## 3. 配置 Android Studio 一键验收

工作目录必须是 Android 工程根目录。不要改应用的 `build.gradle`。

### 方式 A：手工添加 External Tools（导入失败时用这个）

菜单路径：

- Windows / Linux：`File | Settings | Tools | External Tools`
- macOS：`Android Studio | Settings | Tools | External Tools`

点 `+`，填写：

| 字段 | 值 |
| --- | --- |
| Name | `DVL Verify` |
| Program | `<工程根>/.dvl/studio/dvl-verify.sh` |
| Arguments | `$ProjectFileDir$` |
| Working directory | `$ProjectFileDir$` |

保存后，可在 `Tools | External Tools | DVL Verify` 运行。

若不想用包装脚本，也可以：

- Program：`dvl`（或 `python3`）
- Arguments：`verify`（或 `-m dvl verify`）
- Working directory：`$ProjectFileDir$`

### 方式 B：导入 / 复制运行配置

`dvl init` 已生成 `.dvl/studio/DVL_Verify.run.xml`。若工程已有 `.idea/`，可执行：

```bash
dvl studio-setup --project /path/to/your-android-app --write-idea
```

这会把运行配置写到 `.idea/runConfigurations/DVL_Verify.xml`。重新打开工程后，运行下拉框里应出现 `DVL Verify`。

External Tools 的 XML 在 `.dvl/studio/external-tools.xml`。不同 Android Studio 版本对直接导入该文件的支持不一致；导入失败时回到方式 A 手工填写。

**为什么 Studio 能调用本地 CLI：** External Tools 和 Shell Script Run Configuration 只是 IDE 代你在指定目录执行一条命令。DVL 本来就是本地 CLI，所以不必做插件市场里的 Android Studio 插件。工作目录必须是工程根，因为 `./gradlew`、`.dvl/config.yaml` 和报告路径都相对这个根目录解析。

## 4. 一键运行，并到固定位置看报告

在工程根目录执行下面任意一种：

```bash
dvl verify
```

或在 Android Studio 里点 `DVL Verify`。

`dvl verify` 会按顺序做完：读 git diff、生成验收清单、跑 Gradle、准备设备、取证、独立裁决、写报告。报告文件在：

```text
.dvl/dvl-state/07_report.md
```

CLI 和 Studio 输出面板也会打印同一份报告。`FAIL` / `PARTIAL` / `BLOCKED` 都带可复制的 `./gradlew` 或 `adb` 复现命令。

**为什么一条命令能覆盖 Gradle 到报告：** 7 步状态机已经写在 `dvl verify` 里。Studio 按钮和 Agent 都不重新实现编译或截图，只负责启动这条命令。

**哪些步骤仍然需要 adb 和设备：** 第 3 步构建可以在只有 JDK / `./gradlew` 时进行。第 4–5 步安装 APK、启动 Activity、抓 logcat、dump UI 树、截图，必须有 `adb` 以及已授权真机或模拟器。没有设备时，报告会停在 `BLOCKED / ENV_DEVICE`，这不是一次真机 PASS。

其它常用参数：

```bash
dvl verify --base main
dvl verify --level L2
dvl verify --level L3
```

## 5. Agent 怎么用

把仓库里的 `AGENT_PROMPT.md`（或工程内 `.dvl/AGENT_PROMPT.md`）交给 Cursor、Claude Code 或 Codex。要求它在改完 Android 代码后：

1. 进入 Android 工程根目录
2. 运行 `dvl verify`
3. 阅读并展示 `.dvl/dvl-state/07_report.md`

**为什么 Agent 入口有效：** 这些宿主本来就会读说明、跑本地命令。把“改完必须验收、以报告为准”写成短说明书，比让模型临场决定跑哪些 `adb` 命令更不容易跳过取证。

若宿主走 MCP：

```bash
dvl mcp --project /path/to/your-android-app
```

MCP stdio 使用 `Content-Length` 帧。收尾只调用 **`dvl_verify`**，然后阅读返回的报告。不要拆开调用 `gradle_run`、`adb_install`、`ui_screenshot`。

Cursor MCP 配置示例：

```json
{
  "mcpServers": {
    "dvl": {
      "command": "dvl",
      "args": ["mcp", "--project", "/path/to/your-android-app"]
    }
  }
}
```

## 七步状态机：每一步做什么，以及为什么这样设计有效

每一次 `dvl verify` 都把中间结果落到 `.dvl/dvl-state/`。这样做的原因是：验收结论必须能被另一个角色复查，而不能只存在于执行者的对话记忆里。

### 第 1 步：变更解析

读取 `git diff` 和未跟踪文件，按路径与关键字打上 `DI_CHANGED`、`MANIFEST_CHANGED`、`RESOURCE_DELETED`、`UI_CHANGED` 等标签，写入 `01_change_scope.json`。

**为什么有效：** 先定界再测试，避免每次都假装做了全量回归，也避免漏掉新建但尚未 `git add` 的页面。

### 第 2 步：验收清单生成

把风险标签映射成最少但有区分度的必验项，并为每项绑定取证方式（构建日志、logcat、UI 树、截图）。若错题本命中同类标签，自动追加回归项。结果写入 `02_verify_plan.json`。

**为什么有效：** 清单先于执行存在。后面的独立裁决只能按清单核对，不能临时把“编译过了”解释成“验收过了”。

### 第 3 步：构建与静态 Gate

调用项目自己的 `./gradlew` 做目标 Variant 增量构建；Manifest / 资源 / UI 变更时追加 lint。若日志匹配 `Daemon disappeared`、`OutOfMemoryError`、`Could not resolve` 等特征，标记 `BLOCKED_ENV`。

**为什么有效：** Android 构建失败经常是 Daemon、缓存或镜像问题。先隔离环境故障，才能避免修复器把业务代码改坏。

### 第 4 步：设备与环境准备

按固定优先级选设备：指定序列号 → 在线真机 → 已启动模拟器 → 自动拉起本地 AVD。`unauthorized` / `offline` 会先 `adb reconnect`。找不到 APK 或没有任何设备时，保留第 3 步结果，标记 `BLOCKED`（`ENV_DEVICE`）。

**为什么有效：** 设备选择可复现。没有设备时明确说“编译过了但没法跑”，而不是让流程崩溃或假装通过。

### 第 5 步：定向运行与取证

清空 logcat，启动目标 Activity，按 PID 抓日志，检查 Crash / ANR / StrictMode；`uiautomator dump` 导出控件树；`screencap` 截图。列表或 Compose 改动时再采集 `am start -W` 与 `gfxinfo`。产物在 `05_runtime_evidence/`。

**为什么有效：** Hilt 缺绑定、资源缺失、冷启动崩溃、控件不可见，通常不会让 `assembleDebug` 失败。必须看到同一运行窗口里的运行时证据。

### 第 6 步：独立验收裁决

Verifier 只读状态目录，不接收修复过程，也不能改业务代码。它核对四件事：证据是否来自同一 `run_id`、清单项是否都有证据、有没有隐藏 Crash/UI 异常、失败能否归因。缺任何必验证据时只能给 `PARTIAL`，**禁止 `PASS`**。

**为什么有效：** 把“做事的人”和“判卷的人”拆开，堵住用读代码或残缺日志宣布成功的路径。

### 第 7 步：报告、熔断与错题本

生成 Markdown 报告。若进入自动修复循环：同一 `error_signature_hash` 连续失败 2 次，或总轮次达到 3，立即停手。典型 DI / R8 / 资源 / Manifest 失败会追加到 `.dvl/lessons.jsonl`。

**为什么有效：** 熔断防止在同一根因上反复改代码；错题本让下一次同类 Diff 自动带回必验项。

## 权限与安全

| 档位 | 行为 |
| --- | --- |
| L1（默认） | 只读验收，零代码修改 |
| L2 | 仅当失败属于白名单编译/依赖/资源缺失，且修补落在本次 Diff 文件内 |
| L3 | 需要改代码时暂停，输出计划，等待人工确认 |

始终拒绝：`rm -rf`、清空无关设备数据、修改签名或 release 配置。状态与截图只写在 `.dvl/dvl-state/`。

## 测试

单测使用假的 git/gradle/adb 执行器，不需要真机或 Android SDK：

```bash
python3 -m pytest -q
```

仓库内 `fixtures/sample-android-app` 是夹具工程，带假 `gradlew`。可在无 SDK 环境下验证初始化和构建阶段；没有 `adb` 时，完整 `dvl verify` 会在设备步骤给出 `BLOCKED / ENV_DEVICE`，这是预期降级，不是一次真机 PASS。

## 本环境限制

若运行机器没有 Android Studio、Android SDK、`adb` 或可安装的示例应用，DVL 仍可用单测证明：包名探测、MCP Content-Length 帧、Studio 配置生成、环境故障分类、设备选择优先级、缺证据不得 PASS、熔断规则。它不会编造 Studio 点击成功或真机 logcat、截图、冷启动结果。
