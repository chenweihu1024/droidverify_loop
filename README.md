# DroidVerify Loop 使用教程

这份说明写给第一次使用的人。你不需要先了解 DVL 内部怎么工作。

DVL 有两个版本，执行检查的都是同一条命令 `dvl verify`：

- **离线版**：不需要 Agent。你在 Android Studio 里点一下 DVL，它先看你这次改了哪些文件，再按风险编译，并在同一次运行里抓日志、界面控件树和截图。
- **在线版**：给 Cursor、Claude Code、Codex 这类能跑本地命令的 Agent 用。安装方式和 iLoop 一样：你把一句话发给 Agent，之后改完 Android 代码，让它做收尾验收。

Gradle 自己只能说明代码能编过。Studio 的 Run 自己只能打开应用。DVL 要回答的是：这次改动有没有把应用跑坏。缺日志、缺截图或缺控件树时，结论不能是 `PASS`。

报告文件固定在：

```text
.dvl/dvl-state/07_report.md
```

截图说明：命令行截图和 Android Studio 截图，都是在编写本教程的电脑上真实操作后截下来的。演示环境没有连接手机，所以有设备要求的步骤会停在 `BLOCKED`。这表示运行检查还没做完，不是真机通过。

---

## 开始前请确认

1. 电脑已安装 Python 3.10 或更高版本。在终端输入 `python3 --version`，能看到版本号即可。
2. 你有一份 DVL 代码，以及一个 Android 工程。
3. Android 工程根目录里通常能看到 `gradlew`、`settings.gradle` 或 `settings.gradle.kts`。
4. 如果要做真机或模拟器检查，还需要 `adb`，以及一台已授权的手机或已启动的模拟器。

没有设备时，DVL 仍可初始化和编译，但运行检查会停在 `BLOCKED`。

---

## 先选安装方式

只选一条即可。

| 你的情况 | 选哪条 |
| --- | --- |
| 不用 Agent，自己在 Android Studio 里点 | 路 1：手动安装离线版 |
| 正在用 Cursor、Claude、Codex 等 Agent | 路 2：把一句话发给 Agent |

---

## 路 1：手动安装离线版（不用 Agent）

### 1.1 下载并安装 DVL

1. 打开终端。
2. 下载代码。把地址换成你拿到的仓库地址：

```bash
git clone <DVL仓库地址>
cd droidverify_loop
```

3. 只安装离线版：

```bash
bash install.sh --offline-only
```

4. 如果下一步提示找不到 `dvl`，先执行：

```bash
export PATH="$HOME/.local/bin:$PATH"
```

5. 确认安装成功：

```bash
command -v dvl
dvl --help
```

成功时，`dvl --help` 会列出 `init`、`verify`、`install`、`mcp`、`studio-setup`。

![真实截图：安装 DVL 并查看帮助](docs/images/01-install-dvl.png)

![真实截图：当前 dvl --help 已包含 install](docs/images/11-dvl-help.png)

![真实截图：离线安装写入 install-state，online 为 false](docs/images/12-offline-install.png)

如果失败：

- 提示 `python3: command not found`：先安装 Python 3.10+。
- 提示 `dvl: command not found`：执行上面的 `export PATH=...`，或改用 `python3 -m dvl --help`。
- 安装时报权限错误：不要用 `sudo`。继续用当前用户安装，然后把 `$HOME/.local/bin` 加进 PATH。

### 1.2 在 Android 工程里生成 DVL 工具

1. 进入 Android 工程根目录，不要停在 `app/` 里面：

```bash
cd /path/to/your-android-app
```

2. 确认自己站对了目录：

```bash
ls
```

你应该能看到 `gradlew`。

3. 初始化：

```bash
dvl init
```

`dvl init` 会新建 `.dvl/`，不会修改 `build.gradle`。它会尝试读取真实的 `applicationId` 和启动 Activity。

4. 检查配置：

```bash
sed -n '1,8p' .dvl/config.yaml
```

![真实截图：在工程根目录执行 dvl init，并查看配置](docs/images/02-dvl-init.png)

如果输出里有 `WARNING`，或包名明显不对：打开 `.dvl/config.yaml`，改成真实包名和启动 Activity，保存后再继续。

### 1.3 在 Android Studio 里手动加上 DVL

1. 用 Android Studio 打开你的 Android 工程。
2. 打开设置：
   - Windows / Linux：`File | Settings`
   - macOS：`Android Studio | Settings`
3. 在左侧找到 `Tools | External Tools`。

![真实截图：Android Studio 的 Settings 中 Tools | External Tools 页面](docs/images/05-studio-settings-external-tools.png)

4. 点击 `+`，按下面填写：

| 字段 | 填写内容 |
| --- | --- |
| Name | `DVL Verify` |
| Program | `<你的工程根目录>/.dvl/studio/dvl-verify.sh` |
| Arguments | `$ProjectFileDir$` |
| Working directory | `$ProjectFileDir$` |

5. 点击 `OK`，再点击设置窗口的 `OK`。

![真实截图：Create Tool 对话框中已填入 DVL Verify 的 Program、Arguments 和 Working directory](docs/images/06-studio-create-tool.png)

![真实截图：当前 External Tool 的 Program 指向 .dvl/studio/dvl-verify.sh](docs/images/15-studio-edit-tool.png)

![真实截图：External Tools 列表中已经出现 DVL Verify](docs/images/07-studio-tool-listed.png)

如果找不到 `dvl-verify.sh`：先回到 1.2 执行 `dvl init`。

### 1.4 点击 DVL 开始检查

1. 点击顶部菜单 `Tools`。
2. 打开 `External Tools`。
3. 点击 `DVL Verify`。

![真实截图：Tools | External Tools | DVL Verify](docs/images/08-studio-tools-menu.png)

![真实截图：再次打开 Tools | External Tools | DVL Verify](docs/images/16-studio-tools-menu.png)

点击之后会怎样：

- **你改过代码**：DVL 先读这次 git diff，再按风险编译。同一次运行里会抓 logcat、界面控件树和截图，检查崩溃、ANR、控件缺失或不可见等问题。最后写出报告和复现命令。
- **你没有改业务代码**：行为和 Gradle Sync 加 Run 一样。DVL 先同步配置，再编译并启动应用。报告会写明“没有本地改动”，不会把这次启动说成完整验收通过。

![真实截图：没有本地改动时执行 dvl verify。演示环境没有设备，所以停在同步启动，结论为 BLOCKED](docs/images/13-nodiff-verify.png)

![真实截图：Studio 中实际运行 DVL Verify 后的报告开头。演示环境没有设备，结论为 BLOCKED](docs/images/09-studio-run-output.png)

![真实截图：同一次 Studio 运行结束，退出码为 4](docs/images/10-studio-run-exit.png)

![真实截图：当前离线包装脚本点击后，报告显示模式 offline、轮次 1](docs/images/17-studio-run-offline.png)

![真实截图：当前 Studio 运行结束，退出码为 4](docs/images/18-studio-run-exit.png)

完整报告仍在 `.dvl/dvl-state/07_report.md`。

怎么看结果：

- `PASS`：这次检查需要的证据都在，并且没有发现失败项。
- `FAIL`：已经拿到失败证据，例如编译失败、崩溃或 ANR。
- `PARTIAL`：证据不够，不能当成通过。
- `BLOCKED`：环境挡住了，常见原因是没有设备，或 Gradle 环境故障。

---

## 路 2：让 Agent 安装全部 DVL

这条路需要一个能读取文件、执行本地命令的 Agent，例如 Cursor、Claude Code、Codex。只聊天、不能跑命令的窗口无法完成安装。

把下面这句话发给 Agent，并把仓库地址换成你拿到的地址：

> 请从 \<DVL仓库地址\> 安装全部 DVL（离线版和在线版），读取仓库里的 AGENT_PROMPT.md，并把 DVL 接入 Android Studio。安装和环境检查由你完成，完成后告诉我可以直接怎么用。

Agent 应执行的命令是：

```bash
git clone <DVL仓库地址>
cd droidverify_loop
bash install.sh
dvl install --project /path/to/your-android-app
```

![真实截图：完整安装后 online 为 true，并写出 Agent 说明书路径](docs/images/14-online-install.png)

装好之后：

1. Android Studio 里会出现 DVL 的脚本和运行配置材料。你仍可按路 1 把 External Tools 加上，然后点击 DVL。Studio 点击始终走离线版。
2. 在 Agent 改代码的会话里，收尾命令是：

```bash
dvl verify --mode online
```

在线版会按你本地改过的文件做 Android 专项检查，包括 Manifest、Gradle、Activity、Fragment、Compose、LiveData、Flow、协程、logcat、截图加控件树、ANR。如果改了工程根目录的 Gradle 配置或依赖，报告会单独标成高风险。

之后你可以直接对 Agent 说：

> 我改完了，按 DVL 做验收，并把报告结论和复现命令告诉我。

---

## 也可以只用命令行

离线或在线装好后，都可以在 Android 工程根目录执行：

```bash
dvl verify
```

- Studio 脚本会带上 `--mode offline`。
- Agent 会话应使用 `--mode online`。
- 如果不写 `--mode`：已经安装在线版时走在线专项，否则走离线检查。

![真实截图：执行 dvl verify。演示环境没有设备，所以结论是 BLOCKED](docs/images/03-dvl-verify.png)

![真实截图：打开生成的 07_report.md](docs/images/04-report.png)

如果提示还没有配置：先执行 `dvl init`。如果当前目录没有 `gradlew`：先回到工程根目录。

---

## 哪些步骤需要 adb 和设备

- 安装 DVL、`dvl init`、Gradle 编译检查：不需要手机。
- 安装 APK、启动应用、抓日志、导出界面控件树、截图：需要 `adb`，以及一台已授权的手机或模拟器。

没有设备时，请把 `BLOCKED` 理解成“还没完成运行检查”。

---

## 常用命令速查

```bash
bash install.sh --offline-only
bash install.sh
dvl install --project /path/to/your-android-app
dvl init
dvl verify --mode offline
dvl verify --mode online
dvl verify --base main
dvl studio-setup --write-idea
```

默认权限是 L1：只验收，不改业务代码。
