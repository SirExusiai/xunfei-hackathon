# XJTU Agent CLI 使用说明

## 第一次使用

1. 把整个 `xjtu` 文件夹放到固定位置，保留同级 `_internal`。这是终端程序，双击不会显示常驻窗口。
2. 将可执行文件所在目录加入用户 PATH，重启终端和 Agent。也可直接在该目录打开终端，Windows PowerShell 用 `.\xjtu.exe`，Linux 和 macOS 用 `./xjtu` 代替下文的 `xjtu`。
3. 用 `xjtu --mock schedule week --json` 试运行。查询真实课表时运行 `xjtu schedule week`，需要登录时由本人运行 `xjtu auth login --service attendance --qr` 并用移动交通大学扫码。

直接使用已有登录。多账号用 `--profile 别名` 指定账号，直连与 WebVPN 会话分开保存。请保管好登录信息、二维码和个人查询结果。

## 接入 Agent

将包内 `skills/xjtu-campus` 整个目录复制到项目的 `.agents/skills/`（Codex）、`.claude/skills/`（Claude Code）或工作区的 `skills/`（OpenClaw）。Kimi Code 可在解压目录运行 `kimi --skills-dir ./skills`。重新打开会话，试着说“结合下周课表、考试和未完成作业，帮我安排复习计划”。

## 提交作业文件

原生包包含 Playwright 驱动，请在有图形桌面和 Edge、Chrome 或受支持 Chromium 的电脑上运行。可用 `xjtu doctor --browser --json` 离线检查上传组件。

1. 用 `xjtu lms assignments list --pending` 查作业编号。需登录时用 `xjtu auth login --service lms --qr`。
2. 把示例编号和文件替换为本人目标，执行 `xjtu lms assignments submit 201 --file 报告.pdf --preview --json`。
3. 本人核对账号、作业、文件和影响后，将 `--preview` 换成 `--confirm --preview-id 预览编号`，编号取自 `meta.action.preview_id`。十分钟内只执行一次。
4. 若回执未确认，先用 `xjtu lms assignments show 201` 核对。需要手动操作时用 `xjtu lms assignments submit 201 --open`。不要自动重复上传。

## 兼容性和许可

Windows 和 macOS 未做发行者签名或 Apple 公证。扫码需要桌面环境，系统钥匙串依赖本机后端。程序基于 XJTUToolBox 开发，采用 GPLv3。请保留 LICENSE、THIRD_PARTY.md 与第三方许可。对应源码及构建脚本见 [GitHub Releases](https://github.com/SirExusiai/xunfei-hackathon/releases) 中相同版本的源码包。
