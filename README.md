# DroidVerify Loop（DVL）

<table>
  <tr>
    <td align="center">
      <img src="docs/images/offline.jpg" alt="离线配置工具版" width="420" />
      <br />
      离线配置工具版
    </td>
    <td align="center">
      <img src="docs/images/agent.jpg" alt="Agent 版" width="420" />
      <br />
      Agent 版
    </td>
  </tr>
</table>

DroidVerify Loop，简称 DVL，是给 Android 工程用的交付验收工具。当前版本 **0.1.5**。改完代码之后，它根据这次改动去编译、安装、启动，并收集日志、界面控件树和截图，最后写出一份能复查的报告。

它面向 Android 工程师，也面向用辅助工具改代码的个人和团队。常见问题是：代码看起来没问题，或者 Gradle 显示编译通过，合入后才发现依赖注入失败、资源缺失、界面错位、冷启动崩溃、ANR，或者其实是构建环境自己出了故障。

DVL 有两个用法，执行检查的都是同一条命令 `dvl verify`：

- **离线配置工具版**：不依赖对话助手。在 Android Studio 里点 `DVL Verify`，或在终端执行 `dvl verify --mode offline`。它只验收、写报告，**不会自动改业务代码**。一次运行只给一个结果，结束后会打开这次的验收报告，并标出阻塞 `FAIL` 项。
- **Agent 版**：给能读文件、能执行本地命令的编程助手用。改完 Android 代码后，在对话里让它按 DVL 做收尾验收。助手要根据本地未提交改动切分影响面，再用自己的推理验收，不能只转述一份离线报告。默认只验收；只有你明确要求 L2 或 L3 时，才会在出问题后由当前对话里的这个 Agent 尝试修复。

两个版本最后都调用同一套本地检查流程。缺日志、缺截图或缺控件树时，结论不能是 `PASS`。报告按这个顺序写：先写阻塞问题出在哪里，再写每次修复尝试、修了什么和代码 diff，最后写结论。同一项检查只出现一次。失败项仍会标出阻塞 `FAIL`。`PASS` 报告可以保持简短。

Android Studio 里的 `DVL Verify` 始终走离线配置工具版，并且从不改业务代码。

报告固定写在：

```text
.dvl/dvl-state/07_report.md
.dvl/dvl-state/reports/<run_id>.md
```

离线验收结束后，DVL 会打开这次运行的报告。用户机器是 macOS 时使用 `open`。如果当前环境没有 `open`，就打印报告路径。

## 版本

| 版本 | 日期 | 变更 |
| --- | --- | --- |
| 0.1.0 | 2026-10-07 | 初始版本：离线配置工具版与 Agent 版验收，Studio 运行配置，以及在线规则和证据门禁。 |
| 0.1.1 | 2026-10-28 | 失败或阻塞报告写出构建日志等原因、修复方案、修复方法和修复路径；新增 `dvl update`，已安装用户可同步远程版本。 |
| 0.1.2 | 2026-11-12 | 扫描 Gradle 文件时跳过 `.gradle` 目录和其他目录，避免把缓存目录当成文件读取导致在线验收崩溃。 |
| 0.1.3 | 2026-12-08 | 重写 README：每个功能分别写清离线配置工具版和 Agent 版怎么用；写明离线版不自动改代码，L2 自动修复只属于 Agent 版；展开 L1 / L2 / L3。 |
| 0.1.4 | 2026-12-27 | 单元测试改为记录项，不再作为硬门禁。缺日志、无法解析或失败时只写警告，该项和整次验收都不会因此变成 FAIL；`dvl gate` 也不会只因为单测退出 1。 |
| 0.1.5 | 2026-12-27 | Agent 版在 L2 / L3 验收遇到问题时，由当前对话里的 Agent 按报告修复，一次修一个问题，每个问题最多 3 次。用户只需说短句，例如「用 L2 权限验收」。报告写出已修复、未修复和高风险修复。构建日志会保留编译器真实报错。离线配置工具版和 L1 仍不改业务代码。 |

以后的修复按 0.1.6 到 0.1.9 递增，再进入 0.2.0。

## 两个版本对照

| 对照项 | 离线配置工具版 | Agent 版 |
| --- | --- | --- |
| 谁来启动 | 人在 Android Studio 点 `DVL Verify`，或自己在终端执行 | 能读文件、能跑本地命令的编程助手 |
| 是否必须有 Agent | 不需要 | 需要 |
| 对话里怎么说 | 不用对话。Studio 点 Run，或自己执行命令 | 改完代码后说：`我改完了，按 DVL 做验收，并把报告结论和复现命令告诉我。` |
| 命令 | `dvl verify --mode offline` | `dvl impact`、`dvl verify --mode online`、`dvl status`、`dvl gate` |
| 检查什么 | 按本次改动编译，收集 logcat、控件树和截图，检查崩溃、ANR、控件缺失或不可见 | 离线配置工具版的运行取证，再加上在线专项规则和门禁 |
| 新的在线规则 | 不跑 | 会跑：语法、资源引用、Manifest、生命周期、主线程阻塞、Intent extra、协程泄漏、R8 keep、依赖和 minSdk |
| 页面级证据 | 冷启动启动页并取证 | 改动的 Activity、Fragment 或页面必须打开；打不开只能是 `PARTIAL` 或 `BLOCKED` |
| Manifest 合并 | 构建时记录合并产物，不作为单独门禁 | 核对合并后的 Manifest，启动组件必须仍可解析 |
| 测试 | 不跑单元测试 | 会记录单元测试结果，但不是硬门禁。该项不会是 `FAIL`，也不能单独让整次验收或 `dvl gate` 失败 |
| 独立复核 | 不要求 | 根 Gradle、依赖、Manifest 组件、Application 变更必须留下只读复核记录 |
| impact / status / gate | 不走这条链 | 必须走。`dvl gate` 退出码不是 0 就不能说完成 |
| 自动改代码 | 不能。只写报告和修复说明，由人自己改 | 默认也不能。只有用户明确要求 L2 或 L3 时，才由当前对话里的这个 Agent 按报告修复说明改代码，一次修一个问题 |
| 运行次数 | 一次运行只给一个结果，不重试 | 多次运行只属于 Agent 版。L2 / L3 修复后要重新验收，同一问题最多 3 次 |
| 报告 | 结束后自动打开本次报告。先写阻塞问题，再写修复尝试和 diff，最后写结论。同一检查只出现一次，并标出阻塞 `FAIL` 项 | 同样按这个顺序读报告，并按影响面判断有没有漏验 |
| 影响面 | 按本次改动做通用编译和运行取证 | 助手根据未提交改动切分影响面。改了 Activity 就聚焦 Activity 能力；改了组件、函数或协程，就聚焦防止相关问题 |
| 何时可以说 PASS | 必验项都有同一次运行的证据，并且没有发现失败 | 同样要求证据齐全，并且 `dvl gate` 退出 0。缺证据、页面没打开、复核缺失、或取证后又改了代码，都不能说 PASS。单元测试只记录，不单独挡住 PASS |

---

## 它解决什么问题

只看代码，或只看“编译通过”，经常会漏掉这些情况：

- Hilt / Dagger 绑定缺失，编译阶段不一定报错
- R8 误删了反射或序列化要用的类
- Manifest 合并后，启动组件对不上
- 界面控件缺失、不可见或被挡住
- 冷启动崩溃、ANR、主线程卡住
- Gradle Daemon 消失、内存不足、依赖下载失败、设备掉线。这些是环境问题，不是业务代码写坏了

DVL 的做法是：先看这次 `git diff` 改了什么，再按风险决定查什么，然后到真机或模拟器上取证。写代码的一方不能只凭自己的判断宣布通过。

---

## 每个功能怎么用

下面按功能分别写离线配置工具版和 Agent 版。Agent 版都要给出你在对话里说的原句。

### 安装

**离线配置工具版**

1. 确认 Python 3.10 或更高版本：`python3 --version`
2. 下载并只安装离线配置工具版：

```bash
git clone <DVL仓库地址>
cd droidverify_loop
bash install.sh --offline-only
```

3. 如果终端找不到 `dvl`：`export PATH="$HOME/.local/bin:$PATH"`
4. 进入 Android 工程根目录后执行 `dvl init`

**Agent 版**

把下面这句话发给能跑本地命令的编程助手，并把仓库地址换成你拿到的地址：

> 请从 \<DVL仓库地址\> 安装全部 DVL（离线配置工具版和 Agent 版），读取仓库里的 AGENT_PROMPT.md，并把 DVL 接入 Android Studio。安装和环境检查由你完成，完成后告诉我可以直接怎么用。

对应命令是：

```bash
git clone <DVL仓库地址>
cd droidverify_loop
bash install.sh
dvl install --project /path/to/your-android-app
```

只聊天、不能跑命令的窗口无法完成 Agent 版安装。

### 更新已安装的 DVL

**离线配置工具版** 和 **Agent 版** 都用同一条命令，不必手工重装：

```bash
dvl update
```

`dvl update` 会读取 `~/.dvl/install-state.json` 里记录的安装源。如果当时是从本地 clone 安装，并且这个目录还在，它就在该 clone 里获取远程 `main` 并快进，再重新安装。如果本地源已经不在，它会从 https://github.com/chenweihu1024/droidverify_loop 的 `main` 更新到 `~/.dvl/src/droidverify_loop`，再安装到本机。

Agent 版用户也可以在对话里说：

> 请执行 dvl update，把本机 DVL 更新到最新版本，完成后告诉我现在的版本。

### 初始化 Android 工程

**离线配置工具版**

```bash
cd /path/to/your-android-app
dvl init
```

`dvl init` 会写入 `.dvl/config.yaml`，并生成 Studio 运行配置。如果输出里有警告，先改配置再继续。

**Agent 版**

安装时如果已经带了 `--project`，这一步可以跳过。否则在对话里说：

> 请在 /path/to/your-android-app 执行 dvl init，并告诉我配置里的包名和启动 Activity 是否正确。

### 改完代码后做验收

**离线配置工具版**

在 Android Studio 运行配置里选择 `DVL Verify`，再点 **Run**。不要点 Debug。这个配置是 Shell Script，Debug 会显示 Not applicable。

也可以在工程根目录执行：

```bash
dvl verify --mode offline
```

验收结束后，DVL 会打开这次运行的报告。报告在 `.dvl/dvl-state/07_report.md`，同一次运行还会留下 `.dvl/dvl-state/reports/<run_id>.md`。阻塞 `FAIL` 项会在报告里标出。离线配置工具版只验收一次，不重试，也不改业务代码。报告会给出原因和修复说明，改代码由你自己完成。

**Agent 版**

装好之后，改完 Android 代码，直接说：

> 我改完了，按 DVL 做验收，并把报告结论和复现命令告诉我。

助手应在工程根目录执行：

```bash
dvl impact
dvl verify --mode online
dvl status
dvl gate
```

然后阅读 `.dvl/dvl-state/07_report.md`。助手必须先根据本地未提交改动切分影响面：改了 Activity，就聚焦 Activity 相关能力；改了组件、函数或协程，就聚焦防止相关问题。它可以借用离线版的规则检查，但必须用自己的推理和发散思维核对，不能只把报告原文转述给你。没有跑过的检查，不能写成已经验证。缺证据时不能说通过。**`dvl gate` 退出码不是 0 时，不能说完成。**

默认的 Agent 验收是 L1，只验收，不改业务代码。

### 没有本地改动时

**离线配置工具版**

没有业务改动时，`DVL Verify` 或 `dvl verify --mode offline` 只同步配置并启动应用，作用相当于 Gradle Sync 加 Run。报告会写明这次没有做完整验收。它仍然不会改业务代码。

**Agent 版**

在对话里说：

> 我没有改业务代码，按 DVL 同步并启动应用，把结果告诉我。

助手仍应跑在线收尾命令，并说明这次只是同步和启动，不能把这次启动说成完整验收通过。说完成前仍要看 `dvl gate`。

### 看报告

**离线配置工具版**

`dvl verify --mode offline` 结束后会自动打开这次运行的报告。macOS 上使用 `open`；没有 `open` 时打印报告路径。报告先写阻塞问题出在哪里，再写修复尝试；离线版没有修复尝试。最后写结论。如果结论是 `FAIL`，阻塞 `FAIL` 项会在报告里标出。同一项检查只出现一次。构建失败时，原因里会带上 Gradle 日志中的真实报错。离线配置工具版到此为止，一次运行只给一个结果，不会重试，也不会按这些说明自动改代码。

**Agent 版**

在对话里说：

> 请打开这次的 DVL 报告，把结论、失败原因、修复路径和复现命令告诉我。没有跑过的检查不要写成已经验证。

助手要按这次未提交改动的影响面阅读报告，不能只复述离线规则的结论。报告会先给出阻塞问题，再按次列出修复尝试、修了什么和代码 diff，最后给出结论。`dvl gate` 退出码不是 0 时，助手不能说完成。

### 在线专项规则

**离线配置工具版**

不跑这些规则。它只做通用编译和运行取证。

**Agent 版**

`dvl verify --mode online` 会真正执行这些规则，并影响裁决：

- Kotlin / Java 语法不配对，以及明显未解析的引用
- 资源 id、layout、string、drawable 引用错误
- Manifest 的 exported、permission、intent-filter
- 生命周期注册后没有对应解除
- 主线程阻塞、可空 Intent extra、协程作用域泄漏
- 开启 minify 时的 ProGuard / R8 keep 缺口
- 依赖缺版本，或 minSdk 高于 compileSdk
- LiveData、Flow、协程路径上的崩溃和卡死
- logcat、截图、界面控件树、ANR

日常验收仍用这句：

> 我改完了，按 DVL 做验收，并把报告结论和复现命令告诉我。

### 页面、Manifest、测试和独立复核

**离线配置工具版**

- 页面：冷启动启动页并取证
- Manifest：构建时记录合并产物，不作为单独门禁
- 测试：不跑单元测试
- 独立复核：不要求

**Agent 版**

- 页面：改动的 Activity、Fragment、布局或 Compose 页面必须打开，不能只冷启动首页。打不开只能是 `PARTIAL` 或 `BLOCKED`
- Manifest：构建后读取合并 Manifest，确认启动组件仍可解析
- 测试：生产代码有变更且工程里已有单元测试时，会跑这些测试并记录结果。单测不是硬门禁。日志显示成功就记下成功；日志缺失、无法解析或失败时，报告里写警告，这一项不会是 `FAIL`，整次验收和 `dvl gate` 也不会只因为单测失败
- 独立复核：改了工程根目录的 Gradle、依赖、Manifest 组件或 Application 时，必须留下只读复核记录

这些都包含在默认的 Agent 验收对话里，不必另说一句。

### 自动修复

**离线配置工具版不能自动尝试修复代码。** Studio 的 `DVL Verify` 和 `dvl verify --mode offline` 都只验收、写报告。即使报告里已经写了修复方案，也要由人自己改。

**Agent 版** 默认同样不改代码。只有你明确要求 L2 或 L3 时，验收遇到问题才会写出修复说明。DVL 自己没有模型，也不会拉起另一个修复进程。当前对话里的这个 Agent 会按说明书自己尝试修复能修的问题：一次修一个，每个问题最多尝试 3 次。3 次仍未清除的问题会留在最终验收报告的未修复项里。最终报告必须说明哪些项已修好、哪些项没修好，以及有没有发生高风险修复。多次验收和修复循环只属于 Agent 版。

用户只需说短句，不必每次重复修复步骤。这些步骤已经写进 `AGENT_PROMPT.md`，以及 `dvl init` 写到工程里的 `.dvl/AGENT_PROMPT.md`。

L2 对话里说：

> 用 L2 权限验收

L3 对话里说：

> 用 L3 权限验收

助手应执行 `dvl verify --mode online --level L2`。L3 把 `--level L2` 换成 `--level L3`。发现问题后，助手读取报告和修复说明，自己尝试修复，然后重新跑 `dvl verify`、`dvl status`、`dvl gate`。离线配置工具版和 Studio 的 `DVL Verify` 仍然不能改业务代码。详见下面的权限一节。

### 没有设备或构建环境故障

**离线配置工具版**

没有 `adb` 或设备时，编译检查仍可进行，运行检查会停在 `BLOCKED`。环境故障不会被当成业务代码缺陷去改。

**Agent 版**

在对话里说：

> 如果 DVL 报告是 BLOCKED，请说明是环境问题还是设备问题，不要改业务代码，并把复现命令告诉我。

---

## Android Studio 运行配置

`dvl init` 会在 Android 工程里自动写出运行配置，不用再单独执行 `dvl studio-setup`，也不用手写 External Tools。

初始化会生成这些文件：

- `.dvl/config.yaml`：工程配置
- `.dvl/lessons.jsonl`：错题本
- `.dvl/AGENT_PROMPT.md`：Agent 版说明书
- `.dvl/studio/dvl-verify.sh`：离线验收脚本
- `.dvl/studio/external-tools.xml`：备用的 External Tools 配置
- `.dvl/studio/DVL_Verify.run.xml`：运行配置底稿
- `.run/DVL_Verify.run.xml`：打开工程后 Studio 能读到的共享运行配置
- `.idea/runConfigurations/DVL_Verify.xml`：出现在 Run 按钮旁边的 `DVL Verify`

如果当时还没有 `.idea/`，`dvl init` 仍会先把上述文件写好。之后用 Android Studio 打开这个工程，运行配置下拉框里会出现 `DVL Verify`。

用法：

1. 用 Android Studio 打开已经执行过 `dvl init` 的工程。
2. 在窗口上方、Run 按钮旁边的运行配置下拉框里选择 `DVL Verify`。
3. 点 **Run**。

这个配置会调用 `.dvl/studio/dvl-verify.sh`。脚本在工程根目录执行：

```bash
dvl verify --mode offline --fresh
```

也就是每次点击都重新做一次离线验收，不沿用上一次的验收状态。一次点击只给一个结果，不会进入修复或重试循环。结束后会打开这次的报告。它始终走离线配置工具版，从不改业务代码。没有业务改动时，它会同步配置并启动应用。

---

## 一次验收怎么走

每次验收按固定 7 步进行。每一步先把结果写到 `.dvl/dvl-state/`，中断后可以接着看现场。

```text
1 看这次改了什么
2 列出这次必须检查的项目
3 编译，并区分是代码失败还是环境失败
4 找到设备，安装新包
5 启动应用，收集日志、控件树和截图
6 只根据这些证据逐条判定
7 写出报告；同一原因反复失败就停下来
```

1. **变更解析**：读取 `git diff` 和未跟踪文件。`.dvl/`、`.idea/`、构建目录不算业务改动。
2. **验收清单**：改了界面，就要看控件树和截图；改了启动流程，就要看冷启动和 logcat；删了资源，就要确认对应页面还能打开。历史错题命中时，同一条回归项只追加一次。
3. **构建检查**：执行目标变体的增量构建。Manifest、资源或界面有改动时，再跑相应的静态检查。环境故障标记为阻塞。
4. **设备准备**：优先使用配置里指定的设备，其次是在线真机，再次是已启动的模拟器。没有在线设备时，可以自动拉起本地模拟器。设备未授权时，会提示解锁手机并允许 USB 调试。
5. **运行取证**：清空旧日志，启动应用，按进程收集 logcat，导出界面控件树，保存截图。检查崩溃、ANR、控件是否存在且可见。
6. **独立判定**：核对证据是否来自同一次运行、必验项是否齐全、有没有隐藏的崩溃或界面问题。
7. **报告和止损**：写出 Markdown 报告。报告先写阻塞问题，再写每次修复尝试和代码 diff，最后写结论。同一项检查只出现一次。离线配置工具版到这里结束：打开本次报告，标出阻塞 `FAIL` 项，一次运行只给一个结果。Agent 版默认也在这里结束。只有在线 L2 或 L3 遇到失败时，才会把问题和修复说明写进报告，交给当前对话 Agent 一次修一个问题；每个问题最多 3 次，仍未清除就留在最终报告的未修复项里，交给人看。

---

## 结论怎么看

| 结论 | 含义 |
| --- | --- |
| `PASS` | 必验项都有同一次运行的证据，并且没有发现失败 |
| `FAIL` | 已经拿到失败证据，例如编译失败、崩溃或 ANR |
| `PARTIAL` | 证据不够，不能当成通过 |
| `BLOCKED` | 被构建环境或设备问题挡住，运行验收没有完成 |

`FAIL`、`PARTIAL`、`BLOCKED` 的报告都应带有可复制的 `./gradlew` 或 `adb` 命令。

退出码：

- `0`：`PASS`
- `2`：`FAIL`
- `3`：`PARTIAL`
- `4`：`BLOCKED`

---

## 权限

权限档决定验收之后能不能改业务代码。离线配置工具版始终按“只验收、不改代码”使用。Studio 的 `DVL Verify` 固定走 `--mode offline`，不会进入修复。L2 / L3 只给 Agent 版，并且必须由用户明确要求。DVL 不会拉起独立修复进程。

默认配置是：

```yaml
policy:
  permission_level: "L1"
  max_fix_rounds: 2
```

### L1：只验收，不改代码

- **谁可以用**：离线配置工具版的所有使用者；Agent 版的默认档。
- **命令**：
  - 离线：`dvl verify --mode offline`
  - Agent：`dvl verify --mode online`
  - 也可以写 `--level L1`
- **允许改什么**：什么业务代码都不改。只写 `.dvl/` 下的配置、证据和报告。
- **何时停止**：一轮验收结束后就停。离线版一次运行只给一个结果，不重试。失败时只给出原因、修复方案、修复方法和修复路径。
- **对话示例**（Agent 版）：

> 我改完了，按 DVL 做验收，并把报告结论和复现命令告诉我。不要改业务代码。

### L2：由当前对话 Agent 按修复说明改代码，仅 Agent 版

- **谁可以用**：只有 Agent 版，并且用户明确要求。离线配置工具版和 Studio 的 `DVL Verify` 不使用 L2，也不会改业务代码。
- **命令**：

```bash
dvl verify --mode online --level L2
```

- **怎么修**：验收失败后，DVL 把每个问题、文件和编译错误写进报告和 `.dvl/dvl-state/repair_brief.md`。当前对话里的这个 Agent 按说明一次只修一个问题。每个问题最多尝试 3 次。修完后重新跑 `dvl verify`、`dvl status`、`dvl gate`。
- **模型**：DVL 进程里没有模型，也不会假装另一个进程已经改过代码。改代码的是当前对话里的这个 Agent。
- **何时停止**：
  - 当前问题修好后，重新取证，再处理下一个问题
  - 某个问题 3 次仍未清除：停止重试该问题，把它留在最终验收报告的未修复项里
  - 构建失败被判定为环境故障：不改业务代码
- **报告**：必须写出已修复的项、未能修复的项，以及是否发生过高风险修复。
- **对话示例**：用户只需说短句。修复步骤由 Agent 按说明书执行。

> 用 L2 权限验收

### L3：同样由当前对话 Agent 修复，但高风险必须标出

- **谁可以用**：离线配置工具版可以用 L3 做只读验收，仍然不改代码。Agent 版在用户明确要求 L3 时，由当前对话 Agent 按修复说明改代码。
- **命令**：
  - 离线：`dvl verify --mode offline --level L3`
  - Agent：`dvl verify --mode online --level L3`
- **怎么修**：与 L2 相同，一次一个问题，每个问题最多 3 次。改代码的仍是当前对话里的这个 Agent。
- **高风险**：如果修复触及 Manifest 权限、签名、混淆、数据库迁移或跨模块删除，报告必须把它标成高风险修复，不能当成普通修复悄悄带过。
- **对话示例**（Agent 版）：用户只需说短句。修复步骤由 Agent 按说明书执行。

> 用 L3 权限验收

---

## 工程配置

在 Android 工程根目录执行 `dvl init` 后，配置文件是 `.dvl/config.yaml`。示例：

```yaml
project:
  module: ":app"
  variant: "debug"
  application_id: "com.example.app"
  launch_activity: ".MainActivity"

gradle:
  wrapper: "./gradlew"
  extra_flags: ["--stacktrace"]
  timeout_sec: 300

device:
  strategy: "auto"
  preferred_serial: ""
  auto_boot_avd: true
  default_avd_name: ""
  clear_data_before_test: false

policy:
  permission_level: "L1"
  max_fix_rounds: 2
```

默认情况下，DVL 文件不进入 git。`dvl init` 会在工程 `.gitignore` 里加上独立区块，并同时写入本地 `.git/info/exclude`。这样 `git add` 不会带上这些路径，你原来的 `.gitignore` 规则也会保留：

- `.dvl/`：配置、错题本、Studio 脚本、报告、截图、日志
- `.run/DVL_Verify.run.xml`
- `.idea/runConfigurations/DVL_Verify.xml`

如果要把这些文件提交给团队，先打开跟踪：

```bash
dvl track-git
```

恢复默认忽略：

```bash
dvl untrack-git
```

设备选择顺序是：

1. 配置里指定的序列号
2. 在线真机
3. 已启动的模拟器
4. 自动拉起本地模拟器
5. 都没有时，保留构建结果，结论记为 `BLOCKED`，原因是 `ENV_DEVICE`

DVL 不读取 Android Studio 工具栏里当前选中的设备。Studio 的 `DVL Verify` 是 Shell Script，点 Run 后由 DVL 自己按上面的顺序找设备。

---

## 使用前请确认

1. Python 3.10 或更高版本。
2. 一份 DVL 代码，以及一个 Android 工程。
3. 工程根目录里有 `gradlew`。
4. 如果要做真机或模拟器检查，还需要 `adb`，以及一台已授权的手机或已启动的模拟器。

安装 DVL、`dvl init`、Gradle 编译检查不需要手机。安装应用、启动、抓日志、导出控件树和截图需要设备。

默认不会执行 `rm -rf`，不会清空无关设备数据，也不会改签名或发布配置。状态和截图只写在 `.dvl/dvl-state/`。

---

## 常用命令

```bash
bash install.sh --offline-only
bash install.sh
dvl install --project /path/to/your-android-app
dvl update
dvl init
dvl verify --mode offline
dvl verify --mode online
dvl verify --mode online --level L2
dvl verify --mode online --level L3
dvl impact
dvl status
dvl gate
dvl verify --base main
dvl studio-setup
dvl track-git
dvl untrack-git
```

如果宿主使用 MCP，服务命令是：

```bash
dvl mcp --project /path/to/your-android-app
```

收尾工具名是 `dvl_verify`。调用后仍要阅读返回的报告，并且 `dvl gate` 退出码必须为 0，才能说完成。
