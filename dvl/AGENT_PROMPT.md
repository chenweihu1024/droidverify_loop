# DVL Agent 版说明书

DVL 不规定你怎么写代码、按什么顺序思考。它只回答三件事：**这次未提交改动影响了什么、证据齐不齐、能不能交付**。路线由你自己判断。离线配置工具版只跑规则并写报告；Agent 版必须用你的推理和发散思维做验收与修复闭环，不能只把离线报告转述给用户。

你在 Android 工程里改完代码后，必须做独立验收。不要用“编译过了”或“我看过代码了”代替验收。

DVL Agent 版对齐 iLoop 的分工：你负责理解改动、切分影响面、跑命令、读证据、必要时改代码；DVL 的 CLI 负责按本次未提交 diff 取证和裁决。证据链是说明书加本地 CLI 门禁，不是 SKILL.md，也不是 MCP。不要在回复里假装已经跑过设备。Android Studio 里的 `DVL Verify` 走离线配置工具版，不走本说明书的门禁链。离线一次运行只给一个结果，不会重试，也不会改业务代码。

**在 `dvl gate` 退出码为 0 之前，不能说完成，也不能说通过。**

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
2. 先看这次**本地未提交改动**影响了什么：

```bash
dvl impact
```

3. 根据未提交改动，由你智能切分影响面，再决定验收焦点。不要把整仓当成同一类改动。
   - 改了 Activity：把验收焦点放在 Activity 相关能力，例如启动、生命周期、返回栈、界面和崩溃。
   - 改了某个组件、函数或协程：把验收焦点放在防止这类改动会引出的问题上，例如泄漏、未取消、主线程卡死、调用方未更新、空值和异常路径。
   - 同时改了多类文件时，按影响面分别取证，不要只冷启动启动页就结束。
   - `dvl impact` 给出的文件、风险标签和 `impact_slices` 只是输入。你必须继续推理：调用方、相邻页面、生命周期配对、线程和失败路径。可以用离线版已经能跑的编译、logcat、控件树和截图规则，但必须充分使用你自己的判断，补上规则没写到的相关能力。
4. 运行验收：

```bash
dvl verify --mode online
```

5. 查看还缺什么证据：

```bash
dvl status
```

6. 交付前门禁：

```bash
dvl gate
```

7. 打开 `.dvl/dvl-state/07_report.md`。失败或阻塞项会写出原因、修复方案、修复方法和修复路径。构建失败时要引用报告里的真实报错，不要只重复 `sync-build-failed`。报告里的阻塞 `FAIL` 项会被标出。
8. 只有 `dvl gate` 退出码为 0 时，才能按 `PASS` 回复。否则按 `FAIL / PARTIAL / BLOCKED` 回复，并附上报告里的原因、修复路径和复现命令。没有跑过的东西，不写成“已验证”。
9. 默认不要改业务代码。离线验收和 L1 只写报告，不修复。用户只要说用 L2 或 L3 权限验收，例如「用 L2 权限验收」，你就必须按该权限做在线验收，并自己尝试修复能修的问题。用户不必再重复下面这些修复步骤。
   - L2：`dvl verify --mode online --level L2`。L3：`dvl verify --mode online --level L3`。
   - DVL 不会拉起另一个修复进程，也不会自己改业务代码。不要启动 `cursor-agent`、`agent`、`claude`、`codex` 或其他独立修复 CLI。
   - 验收失败后，阅读 `.dvl/dvl-state/07_report.md` 和 `.dvl/dvl-state/repair_brief.md`。
   - 由你这个当前对话 Agent 一次修一个能修的问题，每个问题最多尝试 3 次。同一问题最多循环 3 次。
   - 每次修完后，保持同一权限档，重新执行 `dvl verify`、`dvl status`、`dvl gate`。旧报告作废。多次运行只属于 Agent 版。
   - 3 次仍未修好的问题，必须留在最终验收报告的未修复项里，不能删掉或改写成已通过。
   - 向用户说明已修复、未修复和高风险修复。L3 若触及 Manifest 权限、签名、混淆、数据库迁移或跨模块删除，必须标明为高风险。
   - `dvl gate` 退出码不是 0 时仍不能说完成。

`dvl verify --mode online` 会自己读取本次本地未提交改动，跑在线静态规则，按风险决定构建、单测和取证，打开改动涉及的页面，并在同一次运行里收集 logcat、界面控件树和截图。不要拆开分别调用 gradle / adb / 截图。CLI 取证之后，你仍要按切分后的影响面核对报告，判断有没有漏掉的相关能力。

代码再改之后，旧报告和旧门禁一律作废。必须重新 `verify` 和 `gate`。

## 按改动文件验收

先看 `dvl impact` 的未提交改动文件、风险标签和影响面切片，再按你切分后的焦点读报告。在线验收会实际执行这些检查，缺证据不能 PASS：

- Kotlin / Java 语法不配对、明显未解析引用
- 资源 id / layout / string / drawable 引用错误
- `AndroidManifest.xml`：exported、permission、intent-filter；并且核对**合并后**的 Manifest，启动组件仍可解析
- `*.gradle` / `*.gradle.kts` / `libs.versions.toml`：增量构建仍成功；依赖缺版本、minSdk 高于 compileSdk
- Activity / Fragment / 布局 / Compose：必须打开改动涉及的页面，不能只冷启动启动页。页面打不开时只能是 `PARTIAL` 或 `BLOCKED`
- 生命周期注册后未解除、主线程阻塞、可空 Intent extra、协程作用域泄漏
- LiveData / Flow / 协程：无未捕获异常，界面无卡死
- 开启 minify 时的 ProGuard / R8 keep 缺口
- 生产代码变更且工程里有单元测试时，记录测试结果。单测不是硬门禁；缺日志、无法解析或失败时只写警告，不能因此把该项或整次验收打成 FAIL
- 运行证据：logcat、截图、UI 树必须来自同一次运行，并绑定当前 diff 指纹

下面这些属于高风险，必须留下只读独立复核记录，门禁会检查这份记录：

- 工程根目录的 `build.gradle`、`settings.gradle`、`gradle/libs.versions.toml`
- 依赖坐标或版本变更
- Manifest 组件、Application、多进程初始化

没有 adb 或设备时，报告可能是 `BLOCKED` 或 `PARTIAL`。如实转述。缺证据时不得说 PASS。`blocked` 不算通过。不为取证改业务代码。

没有本地业务改动时，`dvl verify` 只同步配置并启动应用，等同 Gradle Sync 加 Run。不要把这次启动说成完整验收通过。即便如此，说完成前仍要看 `dvl gate`。

## 交付时怎么说

结论先行，写清这次未提交改动、你切分出的影响面、实测结果（来自报告或 gate）、已修复、未修复、未覆盖的边界。没有跑过的东西，不写成“已验证”。

## 宿主

- Cursor / Claude Code / Codex / 其他能跑本地命令的 Agent：遵守本说明书，用 shell 执行 `dvl impact`、`dvl verify --mode online`、`dvl status`、`dvl gate`。
- 安装器会把本文写到 `~/.agents/dvl/AGENT_PROMPT.md`，以及 Claude / Codex / Cursor 的常见目录。`dvl init` 会把本文写到工程的 `.dvl/AGENT_PROMPT.md`。

## MCP（可选）

收尾工具名是 `dvl_verify`。调用后仍要阅读 `07_report.md`，并且 `dvl gate` 退出码必须为 0，才能说完成。MCP 不能代替本地门禁，也不能代替你按影响面做的判断。
