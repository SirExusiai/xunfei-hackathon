# XJTU Agent CLI 使用说明

## 用 Agent

下载 `xjtu-campus-` 开头的对应系统压缩包。把解压出的整个 `xjtu-campus` 放进 Agent 的技能目录，保留 `SKILL.md`、`references` 和 `scripts`。无需配置 PATH、安装 Python 或启动服务。

- Codex 放到用户主目录或项目下的 `.agents/skills/`。
- Claude Code 放到用户主目录或项目下的 `.claude/skills/`。
- OpenClaw 放到工作区的 `skills/`。
- Kimi Code 放到项目下的 `skills/`，在项目目录运行 `kimi --skills-dir ./skills`。

重新打开会话后说“查一下下周课表”。允许 Agent 在本机运行随包程序。需要登录时本人在本机窗口用移动交通大学扫码确认或输入凭据，命令会继续查询。登录信息保存在本机用户目录，不随技能包分发。多账号请告诉 Agent 要使用的别名。

## 用终端

独立 CLI 压缩包解压后，在 `xjtu` 文件夹中打开终端。使用技能包时，程序在 `scripts/xjtu`。保留同级 `_internal`，不要只移动可执行文件。下面命令里的 `xjtu`，在 Windows PowerShell 用 `.\xjtu.exe`，Linux 和 macOS 用 `./xjtu`。也可以将此目录加入 PATH。

试试 `xjtu schedule week --next --auto-login`。已有会话直接用，缺登录时最多发起一次本机验证。取消时关闭窗口。无人值守时省略 `--auto-login`。

## 下载课件

直接告诉 Agent 课程名和保存位置。需要手动查进度时用 `xjtu lms progress --output 原文件路径`，可区分检查资料、传输文件、打包和进程中断。等待超时先查进度，避免重复启动。

## 提交作业文件

原生包包含 Playwright 驱动，请在有图形桌面和 Edge、Chrome 或受支持 Chromium 的电脑上运行。可用 `xjtu doctor --browser --json` 离线检查上传组件。

1. 用 `xjtu lms assignments list --pending` 查作业编号。需登录时用 `xjtu auth login --service lms --qr`。
2. 把示例编号和文件替换为本人目标，执行 `xjtu lms assignments submit 201 --file 报告.pdf --preview --json`。
3. 本人核对账号、作业、文件和影响后，将 `--preview` 换成 `--confirm --preview-id 预览编号`，编号取自 `meta.action.preview_id`。十分钟内只执行一次。
4. 若回执未确认，先用 `xjtu lms assignments show 201` 核对。需要手动操作时用 `xjtu lms assignments submit 201 --open`。不要自动重复上传。

## 兼容性和许可

Windows 和 macOS 未做发行者签名或 Apple 公证。扫码需要桌面环境，系统钥匙串依赖本机后端。程序基于 XJTUToolBox 开发，采用 GPLv3。请保留 LICENSE、THIRD_PARTY.md 与第三方许可。对应源码及构建脚本见 [GitHub Releases](https://github.com/SirExusiai/xunfei-hackathon/releases) 中相同版本的源码包。
