# XJTU Agent CLI

XJTU Agent CLI 是基于 [XJTUToolBox](https://github.com/yan-xiaoo/XJTUToolBox) 开发的独立比赛作品。项目复用 XJTUToolBox 的校园认证和服务接口，提供中文命令行、JSON 输出和 Agent Skill，让 Codex、Kimi Code、Claude Code 或 OpenClaw 能组合查询并办理校园事务。

## 安装和登录

安装 Python 3.11 或更高版本，在本项目目录打开终端，运行：

```console
python -m pip install ".[live]"
xjtu auth login --qr
xjtu schedule today
```

用移动交通大学扫描本机弹窗里的二维码，在手机上确认。关闭窗口可取消登录。没有可用桌面或 Tkinter 时，在交互终端按提示打开临时图片。密码登录用 `xjtu auth login`，校外可加 `--network webvpn`。

登录状态保存在本机，后续直接查询即可。再次登录会先核验已有会话，有效时无需扫码。同一别名正在登录时，其他进程会提示等待。如果找不到 `xjtu`，可用 `python -m xjtu_agent` 替代。

登录二维码、验证码、会话数据库和账号数据请保留在本机。含个人数据的下载、导出或截图可存到仓库内已忽略的 `local-exports/`，使用前请先创建该目录。

## 常用命令

| 想做什么 | 命令 |
| --- | --- |
| 看下周课表、近期教学调整公告 | `xjtu schedule week --next`、`xjtu schedule changes` |
| 查考试、成绩、考勤 | `xjtu exams list`、`xjtu grades list`、`xjtu attendance records` |
| 看未交作业 | `xjtu lms assignments list --pending` |
| 到学校页面交作业 | `xjtu lms assignments submit 作业编号 --open` |
| 保存一门课的课件、作业附件和可下载回放 | `xjtu lms archive --course-id 课程编号 --output local-exports/课程.zip` |
| 找空闲教室 | `xjtu classrooms search --campus 兴庆校区 --section 3` |
| 预约图书馆座位 | `xjtu library reserve --area 区域码 --seat 座位号 --confirm` |
| 去订体育场馆 | `xjtu venues list`，再运行 `xjtu venues book --venue-id 场馆编号 --open` |
| 办理本科评教 | `xjtu evaluations list`，用 `evaluations preview` 核对评分和评语，再用 `evaluations submit` 提交 |
| 查余额、给校园卡充值 | `xjtu card balance`、`xjtu card recharge --open`。付款由本人在移动交通大学完成 |
| 订阅学校或学院通知 | `xjtu notices subscribe --keyword 考试`，再运行 `xjtu notices watch` 接收新增通知 |

每级命令均可加 `--help` 查看参数。加 `--json` 可获得机器可读结果。课程编号来自 `xjtu lms courses`。找图书馆座位时，依次用 `library floors`、`library areas --floor 楼层码`、`library seats --area 区域码 --available`。多账号、体测、回放下载及其他用法见[中文命令参考](skills/xjtu-campus/references/commands.md)。

校园卡仅支持直连。教务扫码后先试 `xjtu card balance`。若提示单独验证，请在个人终端运行 `xjtu auth login --service card --network direct`，按提示完成密码登录后再查余额。

图书馆需要校园网。校外或遇到 `WEBVPN_REQUIRED` 时，用同一账号扫码登录 WebVPN，再查预约。直连和 WebVPN 的会话分别保存。

```console
xjtu auth login --service library --network webvpn --qr
xjtu library booking --json
```

用 `xjtu auth accounts` 查看账号别名和已保存的网络。用 `xjtu --network direct schedule today` 单次指定直连。用 `xjtu auth logout --network webvpn` 只退出 WebVPN，省略网络会清除当前别名的全部本地会话。

## 让 Agent 帮你安排复习

把整个 [xjtu-campus](skills/xjtu-campus) 目录复制到 Agent 的技能目录，然后重新打开会话。

| Agent | 技能位置 |
| --- | --- |
| Codex | 项目下的 `.agents/skills/xjtu-campus/` |
| Claude Code | 项目下的 `.claude/skills/xjtu-campus/` |
| Kimi Code | 在项目目录运行 `kimi --skills-dir ./skills` |
| OpenClaw | 工作区下的 `skills/xjtu-campus/` |

向 Agent 输入：“帮我制定下周复习计划，结合课表、考试和未完成作业，合理安排每天的复习时间。”

没有校园账号也可以在源码目录运行 `python demo/run.py`，观看使用虚构数据的七天复习计划。已登录 Codex CLI 时，运行 `python demo/run.py --agent` 可观看 Agent 自行选择和组合命令。

## 开发与验证

`Repository sanity` 使用 Python 3.11 构建并安装 CLI，检查仓库结构和本地文件是否被误跟踪，然后运行现有的离线测试。`PR checklist` 检查作者确认单。本地命令与提交要求见[贡献指南](CONTRIBUTING.md)。

本项目采用 GPLv3。上游版本、署名和修改说明见 [THIRD_PARTY.md](THIRD_PARTY.md) 与 [LICENSE](LICENSE)。
