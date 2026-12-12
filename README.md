# XJTU Agent CLI

XJTU Agent CLI 是基于 [XJTUToolBox](https://github.com/yan-xiaoo/XJTUToolBox) 开发的独立比赛作品。项目复用 XJTUToolBox 的校园认证和服务接口，提供中文命令行、JSON 输出和 Agent Skill，让 Codex、Kimi Code、Claude Code 或 OpenClaw 能组合查询并办理校园事务。

## 安装和登录

从 [GitHub Releases](https://github.com/SirExusiai/xunfei-hackathon/releases/latest) 下载对应系统的压缩包，完整解压。把含 `xjtu.exe` 或 `xjtu` 的目录加入 PATH，重新打开终端和 Agent。保留同级的 `_internal` 目录。发行包无需另装 Python。

源码安装需要 Python 3.11 或更高版本，在项目目录运行 `python -m pip install ".[live]"`。两种安装方式都可以直接查询。

```console
xjtu auth login --service attendance --qr
xjtu schedule today
```

用移动交通大学扫描本机弹窗里的二维码，在手机上确认。关闭窗口可取消登录。没有可用桌面或 Tkinter 时，在交互终端按提示打开临时图片。密码登录用 `xjtu auth login`，校外可加 `--network webvpn`。

校园卡、体测、场馆等站点需要密码时，可以在本机独立窗口输入。请使用带 Tkinter 的 Python，安装可选的图形验证码依赖。

```console
python -m pip install ".[live,gui]"
xjtu auth login --service card --gui
```

已有有效会话时不会弹窗。密码和短信验证码会被遮挡，发送短信前需要本人确认。按 Esc 或关闭窗口可取消。默认只保存会话，显式加 `--remember` 可使用系统钥匙串。请勿与 `--qr` 或 `--env-file` 混用。无桌面环境时在个人交互终端去掉 `--gui`。

登录状态保存在本机，后续直接查询即可。再次登录会先核验已有会话，有效时无需扫码。同一别名正在登录时，其他进程会提示等待。如果找不到 `xjtu`，可用 `python -m xjtu_agent` 替代。

登录二维码、验证码、会话数据库和账号数据请保留在本机。含个人数据的下载、导出或截图可存到仓库内已忽略的 `local-exports/`，使用前请先创建该目录。

## 一次登录，按需恢复

扫码和密码都使用同一个别名。默认只保存会话。查询时先复用站点票据，再尝试统一认证。若愿意在会话过期后自动使用密码，选择下面的一种绑定方式。

```console
# 有系统钥匙串的电脑
python -m pip install ".[live,remember]"
xjtu auth login --remember

# WSL 或没有钥匙串的电脑，明确指定本人已有的文件
xjtu auth login --env-file .env --fix-permissions
```

凭据文件中的 `account`、`password` 各占一行，键值之间用空格或等号。只解析文本，密码中的引号会作为密码的一部分。请使用本人拥有的普通文件。`--fix-permissions` 会把权限过宽的 POSIX 文件设为 0600。后续恢复使用绝对路径，文件移走后需重新绑定。任何有权使用此本地账号和状态目录的程序都可能调用已授权的校园查询，请勿在共享账号上绑定。

```console
xjtu doctor
xjtu auth status --all
xjtu auth refresh --service academic --service attendance --service lms
xjtu today
xjtu todo
xjtu agenda --next-week --include lectures --include fairs --export-ics week.ics
```

同一别名同时执行普通登录或查询时，需要登录的进程最多等待 150 秒，再读取并核验已更新的会话。不同别名可同时登录。强制登录、重新绑定凭据和退出遇到占用时会提示稍后再试。WebVPN 网关已核验时，只补做目标站点需要的认证。

不运行后台保活。验证码、手机确认、身份不匹配或密码验证失败会中断自动恢复。核对凭据后重新绑定即可。只想清除密码授权时用 `xjtu auth forget`。只退出考勤时用 `xjtu auth logout --service attendance`，再次使用该站前运行 `xjtu auth login --service attendance`。完整退出会清除本地会话、缓存和绑定，外部凭据文件由本人管理。

**升级说明**　0.4 首次使用时在事务内升级认证库到 v4，旧版程序无法打开新版库。默认目录为 Linux/macOS 的 `~/.local/state/xjtu-agent` 和 Windows 的 `%LOCALAPPDATA%\XJTUAgent`，也可以单独指定 `XJTU_STATE_DIR`。升级前先退出旧版进程。需要回退时使用独立状态目录重新登录。旧会话缺乏可核验身份时，用 `--profile campus` 建立新别名。POSIX 依赖目录和文件权限保护数据，Windows 沿用 DPAPI 保护会话载荷。不要共享数据库。

## 常用命令

| 想做什么 | 命令 |
| --- | --- |
| 查本学期作业、过期未交 | `xjtu lms assignments list --term current`、`xjtu lms assignments list --overdue` |
| 看考勤汇总和校园卡月报 | `xjtu attendance summary`、`xjtu card summary` |
| 找连续两节空教室并查看图书馆余座 | `xjtu study-space --campus 兴庆校区 --section 3 --end-section 4` |
| 看当前校区各区域余座 | `xjtu library availability` |
| 查校园招聘和宣讲会 | `xjtu jobs list --city 西安`、`xjtu jobs fairs --next 7` |
| 查讲座及地点 | `xjtu lectures list --next 14`、`xjtu lectures show 讲座编号` |
| 找网费、邮箱、VPN 等办理指南 | `xjtu services search 校园网` |
| 看下周课表、近期教学调整公告 | `xjtu schedule week --next`、`xjtu schedule changes` |
| 查考试、成绩、考勤 | `xjtu exams list`、`xjtu grades list`、`xjtu attendance records` |
| 看未交作业 | `xjtu lms assignments list --pending` |
| 预览作业文件 | `xjtu lms assignments submit 作业编号 --file 报告.pdf --preview --json` |
| 到学校页面手动交作业 | `xjtu lms assignments submit 作业编号 --open` |
| 下载一门课的课件 | `xjtu lms archive --course-id 课程编号 --materials-only --resume --output 课程.zip` |
| 查看下载进度 | `xjtu lms progress --output 课程.zip` |
| 找空闲教室 | `xjtu classrooms search --campus 兴庆校区 --section 3` |
| 预览图书馆预约 | `xjtu library reserve --area 区域码 --seat 座位号 --preview` |
| 去订体育场馆 | `xjtu venues list`，再运行 `xjtu venues book --venue-id 场馆编号 --open` |
| 办理本科评教 | `xjtu evaluations list`，用 `evaluations preview` 逐题核对选项、分值和评语，再用 `evaluations submit` 提交 |
| 查余额、给校园卡充值 | `xjtu card balance`、`xjtu card recharge --open`。付款由本人在移动交通大学完成 |
| 订阅学校或学院通知 | `xjtu notices subscribe --keyword 考试`，再运行 `xjtu notices watch` 接收新增通知 |

每级命令均可加 `--help` 查看参数。加 `--json` 可获得机器可读结果。课程编号来自 `xjtu lms courses`。找图书馆座位时，依次用 `library floors`、`library areas --floor 楼层码`、`library seats --area 区域码 --available`。多账号、体测、回放下载及其他用法见[中文命令参考](skills/xjtu-campus/references/commands.md)。

评教时，`--percent 100` 表示最高评价。单选和矩阵题默认取最小等级值，数字打分题取最高分。提交前请逐题核对预览中的选项文字。

校园卡仅支持直连。教务扫码后先试 `xjtu card balance`。若提示单独验证，请在个人终端运行 `xjtu auth login --service card --network direct`，按提示完成密码登录后再查余额。

图书馆需要校园网。校外或遇到 `WEBVPN_REQUIRED` 时，用同一账号扫码登录 WebVPN，再查预约。直连和 WebVPN 的会话分别保存。

空位不保证当前开放预约。预约后 CLI 会核对区域和座位号，并说明能识别的校方提示。若结果未确认，只查 `library booking`，不要重复提交。

```console
xjtu auth login --service library --network webvpn --qr
xjtu library booking --json
```

用 `xjtu auth accounts` 查看账号别名和已保存的网络。只想指定本次查询时，用 `xjtu --profile 本科 --network direct schedule today`。要切换默认账号时，用 `xjtu auth use 本科`。如果目标会话损坏，原来的选择会保留。用 `xjtu auth logout --network webvpn` 只退出 WebVPN，省略网络会清除当前别名的全部本地会话。

## 先预览，再办理

原生包内置 Playwright 驱动。自动交作业需本机已安装 Edge、Chrome 或受支持的 Chromium，并能打开桌面浏览器。可用 `xjtu doctor --browser --json` 在离线表单中检查文件上传，不读取账号。源码版还需安装 `python -m pip install ".[browser]"`。

先用 `xjtu lms assignments list --pending` 找到作业编号。下面以 201 为例。运行第一条后核对账号、课程、作业和文件，确认无误再将第二条中的“预览编号”替换为 `meta.action.preview_id` 的值。

```console
xjtu lms assignments submit 201 --file 报告.pdf --preview --json
xjtu lms assignments submit 201 --file 报告.pdf --confirm --preview-id 预览编号 --json
```

CLI 会在临时浏览器中选文件、保存并复查学校的提交状态。若结果未确认，用 `xjtu lms assignments show 201` 复查，不要再次上传。

预约、取消、切换图书馆校区和交作业文件时，先加 `--preview`。核对别名、目标和影响后，把它换成 `--confirm --preview-id 预览编号`。编号十分钟内有效，只能用一次。评教用 `evaluations preview` 预览，再用 `evaluations submit` 传入相同答卷和确认参数。

JSON 成功时看 `meta.action`，失败时看 `error.action`。打开校方页面后还需本人办理。若结果未确认，只运行 `verify_command` 复查，别重复提交。场馆订单变动、同额充值流水都不能单独证明本次支付成功。

## 查作业和归档课程

全部命令与参数见[离线命令索引](skills/xjtu-campus/references/index.md)。若当前程序与文档不符，可用 `xjtu schema lms assignments list --json` 查看单条命令的参数和限制。若按学期查作业返回 `meta.unmapped_courses` 大于零，去掉 `--term` 补查学期未知的课程。

`xjtu auth status --all` 离线列出各站点和 WebVPN 网关（gateway）。如果只有一份会话异常，另一份仍可读取，异常网络会标为 `invalid`。遇到网络标记不匹配时，请核对账号和所选网络，无需反复扫码。已保存的票据仍可能过期，需要在线核验时用 `auth refresh`。

作业列表按上海时间筛选，起止日期均包含在内。无截止时间和提交状态未知可分别用 `--undated`、`--unknown` 查看。用 `xjtu lms clear-cache` 清除当前别名的课程及作业缓存。

```console
xjtu lms assignments list --term current --pending --due-from 2026-12-14 --due-to 2026-12-20
xjtu lms archive --course-id 102 --dry-run --skip-video
xjtu lms archive --course-id 102 --skip-video --max-bytes 50000000 --resume --output local-exports/course.zip
```

请替换为本人可见的课程编号，提前创建私人导出目录。预检只读取元数据。仅需要资料活动时加 `--materials-only`。资源字节上限不含 ZIP 结构和清单，设置上限后会略过大小未知或超过剩余额度的文件。

`--resume` 在输出旁的 `.xjtu-parts-*` 目录保留可恢复文件。用相同账号、网络和路径重跑时，会复核权限、活动更新时间、文件信息和本地 SHA-256。缺少更新时间就重新下载。若校方替换内容却未更新任何元数据，建议去掉 `--resume` 重新归档。已有 ZIP 不会被覆盖。成功后清理已使用的文件，失效的旧文件可能保留，请妥善保管或删除。

## 让 Agent 帮你安排复习

把整个 [xjtu-campus](skills/xjtu-campus) 目录复制到 Agent 的技能目录，然后重新打开会话。

Agent 直接执行业务命令。只有业务返回未登录、登录过期或需要 WebVPN 时，才离线检查对应账号和网络的状态，再请本人登录。错误提示会指明站点，例如默认课表用 `attendance`，思源学堂作业用 `lms`。已有本地状态目录时，CLI 每 7 天随一次成功的真实查询返回 `meta.cli_version`，供 Agent 与随包版本比对。全程无需额外启动版本命令或联网检查更新。

| Agent | 技能位置 |
| --- | --- |
| Codex | 项目下的 `.agents/skills/xjtu-campus/` |
| Claude Code | 项目下的 `.claude/skills/xjtu-campus/` |
| Kimi Code | 在项目目录运行 `kimi --skills-dir ./skills` |
| OpenClaw | 工作区下的 `skills/xjtu-campus/` |

向 Agent 输入：“帮我制定下周复习计划，结合课表、考试和未完成作业，合理安排每天的复习时间。”

没有校园账号也可以在源码目录运行 `python demo/run.py`，观看使用虚构数据的七天复习计划。时间不完整的任务会列为待核实，排不下的任务会显示还需多少小时。已登录 Codex CLI 时，运行 `python demo/run.py --agent` 可观看 Agent 自行选择和组合命令。

## 开发与验证

修改命令或参数后运行 `python -m scripts.generate_command_index` 更新随包索引。离线测试会检查索引与 CLI 的一致性。

`Repository sanity` 使用 Python 3.11 构建并安装 CLI，检查仓库结构和本地文件是否被误跟踪，然后运行现有的离线测试。`PR checklist` 检查作者确认单。本地命令与提交要求见[贡献指南](CONTRIBUTING.md)。

本项目采用 GPLv3。上游版本、署名和修改说明见 [THIRD_PARTY.md](THIRD_PARTY.md) 与 [LICENSE](LICENSE)。
