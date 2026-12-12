## XJTU Agent CLI v0.6.0

基于 [XJTUToolBox](https://github.com/yan-xiaoo/XJTUToolBox) 开发。按使用方式和系统选一个压缩包。

| 系统 | Agent 技能包（内含 CLI） | 独立终端程序 |
| --- | --- | --- |
| Windows x64 | `xjtu-campus-windows-x64.zip` | `xjtu-windows-x64.zip` |
| Linux x64 | `xjtu-campus-linux-x64.tar.gz` | `xjtu-linux-x64.tar.gz` |
| macOS Apple Silicon | `xjtu-campus-macos-arm64.tar.gz` | `xjtu-macos-arm64.tar.gz` |

**使用 Agent** 时，完整解压并将 `xjtu-campus` 放入技能目录，如 Codex 的 `.agents/skills/`。重开会话说“查一下下周课表”。无需安装 Python 或配置 PATH。升级时替换整个旧技能目录，会话独立保存在本机。

**使用终端** 时，在解压目录运行 `./xjtu schedule today --auto-login`，Windows PowerShell 用 `.\xjtu.exe schedule today --auto-login`。省略 `--auto-login` 可禁止查询主动打开登录窗口。

- 需要验证时本人在桌面扫码或输入凭据，验证后自动补查原只读项。聚合查询最多发起一次交互登录。
- `agenda --next-week` 查询下周一至周日，区分无安排、范围外和部分数据缺失。按站点复用直连或学校 WebVPN 会话。
- 图书馆预约和换座会核对区域及座位号，区分校方明确提示、复查为空和复查失败。结果不明时只查当前预约，不重复提交。
- 修正本科评教单选题和矩阵题的评分方向，提交前请核对选项与预览。
- 提交作业、预约和评教仍需预览并明确确认。作业上传需要本机支持的浏览器。
- 下载课件、附件或回放时可用 `lms progress --output 原路径` 查询进度。传输中断时只重试当前文件一次。

请核对 `SHA256SUMS`，只安装可信来源的文件。Windows 和 macOS 程序未做发行者签名或 Apple 公证。

[使用说明](https://github.com/SirExusiai/xunfei-hackathon/blob/v0.6.0/README.md) · [对应源码和构建脚本](https://github.com/SirExusiai/xunfei-hackathon/tree/v0.6.0) · [GPLv3](https://github.com/SirExusiai/xunfei-hackathon/blob/v0.6.0/LICENSE)
