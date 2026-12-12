# 贡献指南

## 登记任务

- 新功能使用「功能需求」表单，写清目标、具体需求和验收标准。
- 缺陷使用「缺陷报告」表单，说明复现步骤、预期和实际表现。分享日志或截图前先移除敏感信息。

## 开发和提交

1. 从 `main` 创建工作分支，例如 `feature/12-voice-input` 或 `fix/23-startup`。
2. 围绕关联 Issue 提交改动，在本地验证功能并运行下方测试。
3. 将工作分支推送到 GitHub，向 `main` 发起 PR。
4. 在 PR 模板中填写实现的功能和关联 Issue（`#编号`）。若合并后需要关闭 Issue，使用 `Closes #编号`。勾选确认清单的全部项目并保留起止标记。

## 本地测试

在项目目录使用 Python 3.11 或更高版本运行。

```console
python -m pip install ".[live]"
python -m unittest discover -s tests -v
```

测试使用虚构数据和本地 HTTP 回放，无需校园账号。`Repository sanity` 会检查仓库结构和误跟踪的本地文件，构建并安装 CLI，再运行这些测试。可选的 Playwright 浏览器测试需单独配置。

## 本地数据

登录二维码、验证码、会话数据库、Cookie、账号资料、校园导出内容以及真实配置仅保存在本地。如果要把状态目录放在仓库内，可把 `XJTU_STATE_DIR` 设为 `.xjtu-agent`。导出文件和含个人数据的截图可放入预先创建的 `local-exports/`。两处目录均已加入忽略规则。

共享配置示例时，使用 `.env.example` 和占位值。提交前用 `git diff --cached --name-only` 核对要提交的文件，用 `git ls-files -ci --exclude-standard` 检查是否误跟踪了本地文件。

## 审核和合并

- 合并需要通过 `PR checklist` 和 `Repository sanity`，并解决所有审查对话。作者可以在满足条件后合并自己的 PR。
- 调整 PR 描述里的确认单或推送新提交后，GitHub Actions 会重新检查。
- 使用 Squash Merge 合并。GitHub 会自动清理已合并的远程工作分支。
