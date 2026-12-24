# DroidVerify Loop 使用教程

这份说明写给第一次使用的人。你不需要先了解 DVL 内部怎么工作。

DVL 做的事情很简单：你改完 Android 代码后，运行一条命令。它会编译工程、尽量在手机或模拟器上打开应用、写出一份验收报告。

报告文件固定在：

```text
.dvl/dvl-state/07_report.md
```

下面有两条路，选一条即可：

- 路 A：在终端里操作
- 路 B：在 Android Studio 里点一下运行

两条路最后都执行同一条命令：`dvl verify`。

截图说明：下面的命令行截图和 Android Studio 截图，都是在编写本教程的电脑上真实操作后截下来的。演示工程没有连接手机，所以报告结论是 `BLOCKED`，阻塞原因是 `ENV_DEVICE`。这表示“编译检查做了，但没有设备完成运行验收”，不是一次真机通过。你自己的电脑如果接了已授权的手机或模拟器，才可能得到运行后的 `PASS` 或 `FAIL`。

---

## 开始前请确认

1. 电脑已安装 Python 3.10 或更高版本。在终端输入 `python3 --version`，能看到版本号即可。
2. 你已经有一份 DVL 代码，以及一个 Android 工程。
3. Android 工程根目录里通常能看到 `gradlew`、`settings.gradle` 或 `settings.gradle.kts`。
4. 如果要做真机或模拟器验收，还需要：
   - 已安装 `adb`
   - 一台已打开 USB 调试、并点过“允许”的手机，或一台已启动的模拟器

没有 `adb` 或设备时，DVL 仍可做初始化和编译检查，但运行验收会停在 `BLOCKED`。

---

## 路 A：命令行

### A1. 安装 DVL，并确认命令可用

1. 打开终端。
2. 进入 DVL 代码目录。把下面路径换成你电脑上的实际路径：

```bash
cd /path/to/droidverify_loop
```

3. 安装：

```bash
python3 -m pip install -e .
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

成功时，`command -v dvl` 会打印 `dvl` 的路径，`dvl --help` 会列出 `init`、`verify`、`mcp`、`studio-setup`。

![真实截图：安装 DVL 并查看帮助](docs/images/01-install-dvl.png)

如果失败：

- 提示 `python3: command not found`：先安装 Python 3.10+。
- 提示 `dvl: command not found`：执行上面的 `export PATH=...`，或改用 `python3 -m dvl --help`。
- 安装时报权限错误：不要用 `sudo` 硬装到系统目录。继续用当前用户的 `pip install -e .`，然后把 `$HOME/.local/bin` 加进 PATH。

### A2. 进入 Android 工程根目录并初始化

1. 进入你的 Android 工程根目录，不要停在 `app/` 里面：

```bash
cd /path/to/your-android-app
```

2. 确认自己站对了目录：

```bash
ls
```

你应该能看到 `gradlew`，以及 `settings.gradle` 或 `settings.gradle.kts`。

3. 初始化：

```bash
dvl init
```

`dvl init` 会新建 `.dvl/` 目录，不会修改 `build.gradle`。它会尝试从工程里读取真实的 `applicationId` 和启动 Activity，并写进 `.dvl/config.yaml`。

4. 检查配置：

```bash
sed -n '1,8p' .dvl/config.yaml
```

确认 `application_id` 和 `launch_activity` 是你的应用，而不是随便留下的占位值。

![真实截图：在工程根目录执行 dvl init，并查看配置](docs/images/02-dvl-init.png)

如果失败：

- 提示找不到工程：你可能不在根目录。先 `cd` 到有 `gradlew` 的那一层。
- 输出里出现 `WARNING`，或 `application_id` 仍是 `com.example.app`、但你的应用并不是这个包名：打开 `.dvl/config.yaml`，手工改成真实包名和启动 Activity，保存后再继续。
- 提示权限不够：确认你对这个工程目录有写权限。

### A3. 运行验收

1. 仍然停在 Android 工程根目录。
2. 执行：

```bash
dvl verify
```

3. 等待命令结束。它会自己调用工程里的 `./gradlew`，然后继续后面的检查，最后打印报告。

![真实截图：执行 dvl verify。演示环境没有设备，所以结论是 BLOCKED](docs/images/03-dvl-verify.png)

怎么看结果：

- 终端里出现报告正文。
- 退出码 `0` 通常表示 `PASS`。
- 退出码 `2` 表示 `FAIL`。
- 退出码 `3` 表示 `PARTIAL`，证据不够，不能当成通过。
- 退出码 `4` 表示 `BLOCKED`，常见原因是构建环境故障，或没有可用设备。

如果失败：

- 提示 `请先运行 dvl init`：回到 A2。
- 提示找不到 `./gradlew`：你不在 Android 工程根目录。
- 报告写 `BLOCKED` 且阻塞类型是 `ENV_DEVICE`：编译之后没有可用设备。连接手机并允许 USB 调试，或启动模拟器，再重新执行 `dvl verify`。
- 报告写 `BLOCKED` 且阻塞类型是 `ENV_GRADLE`：这是 Gradle 环境问题，例如网络或 Daemon 故障。先按报告里的复现命令单独跑 Gradle，不要先改业务代码。
- 报告写 `FAIL`：按报告里的复现命令再跑一次，并根据失败项检查这次改动。

### A4. 打开报告文件

1. 在工程根目录执行：

```bash
ls -l .dvl/dvl-state/07_report.md
```

2. 查看报告开头：

```bash
sed -n '1,16p' .dvl/dvl-state/07_report.md
```

也可以用编辑器直接打开 `.dvl/dvl-state/07_report.md`。

![真实截图：打开生成的 07_report.md](docs/images/04-report.png)

如果失败：

- 提示文件不存在：`dvl verify` 没有成功跑完。回到 A3，看终端报错。
- 报告是旧的：再执行一次 `dvl verify`，然后重新打开这个文件。每次验收都会更新它。

---

## 路 B：Android Studio

先完成路 A 的 A1 和 A2。Studio 只是帮你点击执行，不会代替安装和初始化。

工作目录必须是 Android 工程根目录。不要修改应用的 `build.gradle`。

### B1. 打开设置里的 External Tools

1. 用 Android Studio 打开你的 Android 工程。
2. 打开设置：
   - Windows / Linux：`File | Settings`
   - macOS：`Android Studio | Settings`
3. 在左侧找到 `Tools | External Tools`。

![真实截图：Android Studio 的 Settings 中 Tools | External Tools 页面](docs/images/05-studio-settings-external-tools.png)

如果失败：

- 找不到 Settings：确认你已经打开了工程，而不是停在欢迎页。
- 左侧没有 External Tools：在设置窗口顶部搜索框输入 `External Tools`。

### B2. 添加名为 DVL Verify 的外部工具

1. 在 External Tools 页面点击 `+`。
2. 按下面填写：

| 字段 | 填写内容 |
| --- | --- |
| Name | `DVL Verify` |
| Program | `<你的工程根目录>/.dvl/studio/dvl-verify.sh` |
| Arguments | `$ProjectFileDir$` |
| Working directory | `$ProjectFileDir$` |

3. 点击 `OK`，再点击设置窗口的 `OK`。

`$ProjectFileDir$` 会自动变成当前工程根目录，不要改成 `app` 目录。

![真实截图：Create Tool 对话框中已填入 DVL Verify 的 Program、Arguments 和 Working directory](docs/images/06-studio-create-tool.png)

![真实截图：External Tools 列表中已经出现 DVL Verify](docs/images/07-studio-tool-listed.png)

如果失败：

- 找不到 `dvl-verify.sh`：先在工程根目录执行 `dvl init`。这个脚本是初始化时生成的。
- 保存后列表是空的：确认刚才点了设置窗口的 `OK`，而不是 `Cancel`。
- 不想用脚本时，也可以把 Program 填 `dvl`，Arguments 填 `verify`，Working directory 仍填 `$ProjectFileDir$`。前提是 Studio 能找到 `dvl` 命令。

### B3. 从 Tools 菜单运行

1. 点击顶部菜单 `Tools`。
2. 打开 `External Tools`。
3. 点击 `DVL Verify`。

![真实截图：Tools | External Tools | DVL Verify](docs/images/08-studio-tools-menu.png)

如果失败：

- 菜单里没有 `DVL Verify`：回到 B2，确认工具已保存。
- 一点击就报找不到命令：检查 Program 路径是否指向当前工程下的 `.dvl/studio/dvl-verify.sh`，并且该文件有执行权限。可在终端执行 `chmod +x .dvl/studio/dvl-verify.sh`。

### B4. 在 Studio 输出面板和报告文件中查看结果

1. 运行后，Studio 底部会出现 `Run` 面板，标题为 `DVL Verify`。
2. 面板里会打印与命令行相同的报告。
3. 完整报告文件仍在：

```text
.dvl/dvl-state/07_report.md
```

![真实截图：Studio 中实际运行 DVL Verify 后的报告开头。演示环境没有设备，结论为 BLOCKED](docs/images/09-studio-run-output.png)

![真实截图：同一次 Studio 运行结束，退出码为 4](docs/images/10-studio-run-exit.png)

如果失败：

- 输出面板是空的：看 Run 面板是否选中了 `DVL Verify`。
- 报告结论是 `BLOCKED` / `ENV_DEVICE`：Studio 已经成功调用了 DVL，但当前没有可用设备。接上手机或启动模拟器后再运行一次。
- 你在运行下拉框里找不到 `DVL Verify`：这是正常的。默认一键入口是 `Tools | External Tools | DVL Verify`。如果工程里已经有 `.idea/` 目录，也可以在工程根目录执行 `dvl studio-setup --write-idea`，然后重新打开工程，再查看运行配置。

---

## 给 Cursor、Claude Code、Codex 的用法

1. 先完成路 A 的安装和 `dvl init`。
2. 把仓库里的 `AGENT_PROMPT.md`，或工程里的 `.dvl/AGENT_PROMPT.md`，交给正在改代码的 Agent。
3. 要求它在改完 Android 代码后做这三件事：
   1. 进入 Android 工程根目录
   2. 运行 `dvl verify`
   3. 打开并展示 `.dvl/dvl-state/07_report.md`

如果宿主使用 MCP：

```bash
dvl mcp --project /path/to/your-android-app
```

收尾只调用 `dvl_verify`，然后阅读返回的报告。不要拆开分别调用编译、安装或截图工具。

---

## 哪些步骤需要 adb 和设备

- 安装 DVL、`dvl init`、Gradle 编译检查：不需要手机。
- 安装 APK、启动应用、抓日志、导出界面控件树、截图：需要 `adb`，以及一台已授权的手机或模拟器。

没有设备时，请把 `BLOCKED` 理解成“还没完成运行验收”，不要理解成“应用已经在真机上通过”。

---

## 常用命令速查

```bash
dvl init
dvl verify
dvl verify --base main
dvl verify --level L2
dvl studio-setup --write-idea
```

默认权限是 L1：只验收，不改业务代码。
