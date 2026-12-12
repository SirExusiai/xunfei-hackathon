## XJTU Agent CLI v0.5.0

基于 [XJTUToolBox](https://github.com/yan-xiaoo/XJTUToolBox) 开发。本次统一了 Release 标签与 CLI 版本。v0.1 发行包内的 CLI 为 0.4.0。

### 下载

- [Windows x64](https://github.com/SirExusiai/xunfei-hackathon/releases/download/v0.5.0/xjtu-windows-x64.zip)
- [macOS Apple Silicon](https://github.com/SirExusiai/xunfei-hackathon/releases/download/v0.5.0/xjtu-macos-arm64.tar.gz)
- [Linux x64](https://github.com/SirExusiai/xunfei-hackathon/releases/download/v0.5.0/xjtu-linux-x64.tar.gz)
- [中文 Agent Skill](https://github.com/SirExusiai/xunfei-hackathon/releases/download/v0.5.0/xjtu-campus-skill.zip) · [Python Wheel](https://github.com/SirExusiai/xunfei-hackathon/releases/download/v0.5.0/xjtu_agent_cli-0.5.0-py3-none-any.whl) · [SHA256SUMS](https://github.com/SirExusiai/xunfei-hackathon/releases/download/v0.5.0/SHA256SUMS)

原生包无需另装 Python。请完整解压到新目录，保留 `_internal`，把可执行文件所在目录加入 PATH。升级时同步替换 Agent 使用的整个 `xjtu-campus` 目录并重开会话。已有会话保留在本机，通常无需重新登录。

### 主要变化

- **原生包支持自动交作业文件**。内置 Playwright 驱动，使用本机 Edge、Chrome 或受支持的 Chromium。自动提交需要图形桌面。文件预览与本人确认缺一不可，提交后复查校方记录。仍支持 `--open` 手动交付。
- **减少首次查询等待**。常用查询直接执行，76 条命令及参数随包分发。每周随查询返回本地版本，业务提示认证问题后才检查对应网络的登录状态。
- **改进旧会话兼容性**。异常记录不阻塞其他网络的读取。明确拒绝冲突的账号或网络参数。多网络状态汇总保留可用结果，并标注异常网络。

### 试用

```console
xjtu --mock schedule week --json
xjtu doctor --browser --json
xjtu lms assignments list --pending
```

将以下示例换成自己的编号和文件。先执行预览，确认账号、作业和文件正确后，再用本次返回的 `meta.action.preview_id` 替换“预览编号”，执行第二条。

```console
xjtu lms assignments submit 201 --file 报告.pdf --preview --json
xjtu lms assignments submit 201 --file 报告.pdf --confirm --preview-id 预览编号 --json
```

结果不明时先查看校方记录，不重复提交。此版本使用模拟数据和离线浏览器表单验证，未用真实账号提交作业。Windows 和 macOS 包未做发行者签名或 Apple 公证。

[安装和使用](https://github.com/SirExusiai/xunfei-hackathon/blob/v0.5.0/README.md) · [命令参考](https://github.com/SirExusiai/xunfei-hackathon/blob/v0.5.0/skills/xjtu-campus/references/commands.md) · [对应源码和构建脚本](https://github.com/SirExusiai/xunfei-hackathon/tree/v0.5.0) · [GPLv3](https://github.com/SirExusiai/xunfei-hackathon/blob/v0.5.0/LICENSE)
