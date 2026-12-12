# XJTU Agent CLI 使用说明

这是 GitHub 发行版 v0.1，内含 CLI 0.4.0。保留整个 xjtu 文件夹，程序依赖同级的 _internal 目录。压缩包不包含账号或登录记录。

## 开始使用

1. 将压缩包完整解压到自己的固定目录。把包含 xjtu.exe（Windows）或 xjtu（Linux、macOS）的目录加入用户 PATH。重新打开终端和 Agent。
2. 运行 `xjtu --version` 和 `xjtu --mock schedule week --next --json`。未配置 PATH 时，在解压后的 xjtu 目录用 Windows PowerShell 的 `.\xjtu.exe` 或 Linux、macOS 的 `./xjtu` 代替 `xjtu`。
3. 本人在终端运行 `xjtu auth login --qr` 并用移动交通大学扫码。需要校内网络时可以用 `xjtu auth login --service library --network webvpn --qr`。校园卡等需要密码的服务请本人在本机登录。
4. 运行 `xjtu schedule today`、`xjtu lms assignments list --pending` 或 `xjtu --help`。使用 `xjtu auth logout` 退出当前别名。

## 接入 Agent

将包内 skills/xjtu-campus 整个目录复制到 Agent 的技能目录。Codex 项目用 .agents/skills/，Claude Code 项目用 .claude/skills/，OpenClaw 工作区用 skills/。Kimi Code 可用 `kimi --skills-dir ./skills` 指向技能父目录。确保 Agent 可以从 PATH 调用 xjtu，重启会话后即可说“结合下周课表、考试和未完成作业，帮我安排复习计划”。

先用 `xjtu schema --json` 离线查看命令树。要使用虚构数据，请让 Agent 每次带上 `--mock`。真实预约、取消、评教等操作须经本人预览和确认。付款留在校方页面办理。

## 使用范围和许可

- 本版为命令行程序。扫码弹窗需要图形桌面。可选系统钥匙串依赖可用的本机后端。Windows 和 macOS 包未做发行者代码签名或 Apple 公证。若系统拦截，请使用 Python 安装包。
- 本版支持用 `xjtu lms assignments submit 作业编号 --open` 在校方网页提交。自动上传文件的 --file 模式需使用 Python 安装包，另装 browser 扩展与 Chromium。
- 保管好本机数据目录。不要共享会话数据库、二维码、验证码或个人查询结果。
- 项目基于 XJTUToolBox，采用 GPLv3。请保留 LICENSE、THIRD_PARTY.md 和第三方许可。对应源码和构建脚本见 https://github.com/SirExusiai/xunfei-hackathon/tree/v0.1 。
