# DroidVerify Loop (DVL)

DVL 是面向 Android 工程的交付后验收工具。它不替代写代码的 Agent，而是在改动之后用 **git diff → 构建 → 设备取证 → 独立裁决** 给出 `PASS / FAIL / PARTIAL / BLOCKED`。

默认权限是 **L1**：只验收，不改业务代码。

## 安装

需要 Python 3.10+。本仓库不捆绑 Android SDK。

```bash
cd /path/to/droidverify_loop
python3 -m pip install -e .
```

安装后可使用 `dvl` 命令。若当前 shell 找不到脚本，也可以：

```bash
python3 -m dvl --help
```

真机/模拟器验收需要本机已安装并可在 PATH 中找到：

- `git`
- 目标 Android 工程里的 `./gradlew`
- `adb`（Android SDK Platform-Tools）
- 可选：`emulator`（无在线设备时自动拉起 AVD）

## 在 Android 工程中初始化

DVL 不修改 `build.gradle`，只新增 `.dvl/`：

```bash
cd /path/to/your-android-app
dvl init
```

会生成：

- `.dvl/config.yaml`：模块、包名、启动 Activity、设备策略、权限档
- `.dvl/lessons.jsonl`：团队错题本（建议提交）
- `.dvl/dvl-state/`：本次运行状态、日志、截图（已写入 `.gitignore`）

按工程实际情况编辑 `application_id`、`launch_activity`、`module`。

## 运行验收

```bash
# 基于当前未提交变更做 L1 验收
dvl verify

# 对比指定基线
dvl verify --base main

# 受限自动修复（仅白名单编译/依赖/资源缺失，最多 2 轮）
dvl verify --level L2

# 高风险档：只读取证可以做，一旦需要改代码就停下来等人确认
dvl verify --level L3
```

报告写在 `.dvl/dvl-state/07_report.md`。`FAIL` / `PARTIAL` / `BLOCKED` 都会带可复制的 `./gradlew` 或 `adb` 复现命令。

作为 AI 工具收尾钩子时，可启动 MCP：

```bash
dvl mcp --project /path/to/your-android-app
```

宿主应在改完代码后调用 `dvl_verify`，并展示报告结论。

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

若运行机器没有 Android SDK、`adb` 或可安装的示例应用，DVL 仍可用单测证明：环境故障分类、设备选择优先级、缺证据不得 PASS、熔断规则。它不会编造真机 logcat、截图或冷启动结果。
