# 命令与输出

完整用法见[随包命令索引](index.md)。已知命令直接执行，无需任何预检。全局选项 `--json` 和 `--mock` 可放在命令前后。以下示例省略重复的 `--json`。

本人在本机发起的个人只读查询可加 `--auto-login`。CLI 复用会话，缺登录时根据站点选择扫码或密码窗口，验证成功后仅补查当前项一次，保留原默认账号和网络。聚合查询共享一次登录机会。`login_attempted=true` 后不再弹窗，`login_blocked=true` 表示本人已退出，重新登录需本人同意。导出、下载、凭据管理和所有写操作均不得使用该选项。

| 命令 | 范围和输出 |
| --- | --- |
| `xjtu status` | 版本、模式、上海当天日期、本地会话摘要 |
| `xjtu auth status` | `saved` 只表示已保存。用 `xjtu auth status --network webvpn --check --service library` 在线验证 WebVPN 下的图书馆会话 |
| `xjtu auth login --role undergrad` | 先核验所选网络的已有会话，优先复用单点登录。研究生用独立别名和 graduate。可选 `--service lms` 或 `--service attendance`，遇到图形校验可加 `--captcha`。本人明确要求重新认证时加 `--force`，核验成功后更新目标站点及同网络统一认证状态 |
| `xjtu auth logout --profile 本科 --network webvpn` | 只清除该别名的 WebVPN 本地会话。省略网络会清除该别名的全部本地会话 |
| `xjtu schedule today`、`tomorrow` | 当天或次日的当前学期课程 |
| `xjtu schedule week --next` | 下周一至日。省略 --next 表示本周，亦可用 --date YYYY-MM-DD 指定周。输出含 date/course/location/start_section/end_section/start/end，meta 含查询起止日期 |
| `xjtu exams list` | 本科教务当前学期，输出 course/date/start/end/location。未公布时间的字段可为 null |
| `xjtu grades list` | 当前身份可查询的已出成绩，含 course/credits/score/gpa。score 为展示字符串 |
| `xjtu attendance list --page 1 --page-size 20` | 一页刷卡流水，含 time/location/status，valid 表示匹配到课次，invalid 表示未匹配。页满可查下一页 |
| `xjtu classrooms search --campus 兴庆校区 --building 主楼A --date 2026-12-14 --section 3 --end-section 4` | 查询当天整个连续节段空闲的教室，含 campus/building/room/capacity/date/start_section/end_section。省略楼栋可查整个校区 |
| `xjtu lms courses` | 思源学堂课程 id/course，term、start_date、end_date 缺失时为 null。lms clear-cache 仅清理当前别名的课程和作业缓存 |
| `xjtu lms assignments list` | 已发布作业，含 id/course_id/course/title/due_at/status。可用 --course-id 指定课程。--pending 仅保留已确认未提交的作业 |
| `xjtu auth accounts`、`xjtu auth use 本科 --network direct` | 每个别名列出默认网络 `network` 和已保存网络 `networks`。用 `auth use` 切换账号及默认网络 |
| `xjtu --profile 本科 schedule today` | 默认让 CLI 按站点复用同一账号的会话。显式加 `--network direct` 或 `--network webvpn` 会固定本次查询使用的网络，包括聚合查询的所有子项 |
| `xjtu auth login --profile 本科 --role undergrad --qr --network webvpn` | 在本机弹窗扫码验证网关和站点。教务、考勤、LMS 支持扫码。校园卡和体测仅直连 |
| `xjtu auth login --service card --gui` | 本机密码窗口，适用于校园卡、体测等需要密码的站点。由本人输入密码及验证码，勿在聊天中索取。需要 Tkinter，图形验证码另需安装 .[live,gui] |
| `xjtu auth login --profile 本科 --service library --network webvpn --qr` | 优先复用 WebVPN 网关和图书馆单点登录，按需由本人扫码。随后用 `xjtu --profile 本科 library booking --json` 查询。同一别名下的直连会话仍保留 |
| `xjtu auth login --service library` | 密码登录时自动检测校园网，校外先登录 WebVPN。已有 WebVPN 配置沿用网关。可显式指定 `--network webvpn`，强制直连 `--network direct` 仍需通过校园网检查 |
| `xjtu schedule terms`、`xjtu schedule term --term 2026-2027-1` | 从考勤系统发现学期和日期，按所选学期展开课表，省略学期码查当前学期 |
| `xjtu exams list --term 2026-2027-1`、`xjtu grades list --term 2026-2027-1` | 本科指定学期的考试或成绩；研究生成绩可省略 --term 取已公布数值成绩 |
| `xjtu grades summary --course 数学 --course 物理` | 输入成绩列表中的课程全名。带学分的行计入总学分，均分与绩点各自按有效数值加权。查看 incomplete_count 了解缺项 |
| `xjtu attendance records --from 2026-12-07 --to 2026-12-12` | 按节次返回 term/date/week/start_section/end_section/location/teacher/status，支持 --page、--page-size。可见 normal、late、absence、leave、pending、not_required、unknown |
| `xjtu classrooms search --source public --campus 兴庆校区 --section 3` | 读取 XJTUToolBox 公开的按日排课文件，无需校园登录。加 `--network webvpn` 也不会改变这个数据源。本科查询优先 `--source jwxt`。可加 --export-svg 新文件名保存结果 |
| `xjtu calendar list` | 教务处公开校历图片，字段 year/url。Mock 使用占位网址 |
| `xjtu lms assignments show 201` | 作业状态及 attachments，每项含 id/name/size/allow_download |
| `xjtu lms attachments download --assignment-id 201 --upload-id 301 --output 练习.txt` | 保存该作业允许下载的附件，返回 path/bytes |
| `xjtu lms replays list --course-id 102`、`xjtu lms replays tracks --lesson-id 401` | 从课程发现回放活动，再查看各条轨道的 id、媒体类型、大小和可下载状态 |
| `xjtu lms replays download --lesson-id 401 --track-id 501 --output 演示.y4m` | 按选定轨道下载。示例编号用于 Mock。真实文件扩展名依据 tracks 的 media_type 选择 |
| `xjtu library floors`、`xjtu library areas --floor xingqing2floor` | 获取校区、楼层码和区域码。east 为兴庆、west 为雁塔、inno 为创新港 |
| `xjtu library seats --area 区域码 --available`、`xjtu library booking` | 查看标为空闲的座位、本人当前预约。空闲不保证开放或可预约。未查到当前预约返回 null |
| `xjtu card balance`、`xjtu card transactions --from 2026-12-07 --to 2026-12-12` | 金额以分为单位。流水支持 --page、--page-size，total 为总数，records 为当页结果 |
| `xjtu auth login --service card --network direct --gui` | 先复用已有会话。若校园卡仍需认证，经同意后由 Agent 打开本机窗口，沿用原别名。本人输入密码和验证码。校园卡不支持单独扫码或 WebVPN。认证成功后只重试原只读查询 |
| `xjtu fitness years`、`xjtu fitness scores --year 2026` | 用 years 的 year_num 查询体测总分 total_score、等级 total_grade 及各 items。校方明确无记录时返回成功、data 为 null，meta.message 说明学年无记录 |

课表默认通过考勤系统及教学周换算。从本科教务取课表可显式加 `--source jwxt`。区分固定课表和临时调停课。研究生可以查询课表、成绩、考勤和 LMS；本科教务考试和教室接口有身份限制。

日期采用上海时间。课表和考试的 start/end 为当天 HH:MM；作业 due_at 为含时区的 ISO 时间或 null。作业状态为 pending、submitted、unknown。安排整周任务时查询全部作业，把 unknown 单列待核实。仅查询 --pending 无法判断是否还有未知项。

成功时读取 `data`，失败时按 `error.code` 处理。内部检查 `meta.source`、`meta.fetched_at` 和完整性，默认不向用户展示这些字段、查询时间或版本信息。若 `source` 为 `mock`，明确说明是演示数据。以下错误码供 Agent 判断下一步，面向用户只说实际影响和解决办法。

| 退出码 | 错误与处理 |
| --- | --- |
| 0 | 查看 `meta.complete` 和 `data.errors`。有失败项就保留成功部分，逐个处理用户需要的缺项 |
| 2 | INVALID_ARGUMENT，按随包索引和示例修正日期、节次、互斥参数 |
| 3 | AUTH_REQUIRED / AUTH_EXPIRED，按原别名和实际网络离线查一次 `auth status --json`。按下表选站点，征得本人同意后由 Agent 启动登录。成功后只补查失败的只读项一次 |
| 3 | PROFILE_NOT_FOUND 核对别名。AUTH_FAILED / INTERACTION_REQUIRED 交还本人处理，不自动重复登录 |
| 3 | LOGIN_IN_PROGRESS 等待该别名的操作结束，不轮询。SESSION_CHANGED 先核对账号和网络，不要自动重放写操作 |
| 3 | WEBVPN_REQUIRED，固定原别名并用 `--network webvpn` 查一次离线状态。主动询问是否方便扫码，同意后由 Agent 打开 WebVPN 登录窗口。登录后补查原只读项 |
| 4 | NETWORK_ERROR，课表、考勤、图书馆先看下方的 WebVPN 补查规则。其他服务先检查连接，网络异常本身不能证明登录过期 |
| 4 | DATA_UNAVAILABLE、UPSTREAM_ERROR、UPSTREAM_FORMAT，按具体问题查替代信息或说明缺口。日期快照缺失可询问是否接受其他日期。不要为此反复登录 |
| 4 | VENUE_BOOKING_TIME 表示校方限制场馆预订时间。转述提示中给出的时段，未提供时不要猜测。开放后再查，无需重新登录，不要自动重试预订或取消 |
| 4 | FITNESS_UNAVAILABLE 表示校方体测服务返回 HTTP 5xx。学年查询遇到 502、503 或 504 时最多自动补查一次。仍失败时告诉用户体测系统暂时不可用，稍后再查。不要循环查询、重新扫码或将故障解释为没有学年记录 |
| 5 | UNSUPPORTED / ACCESS_DENIED，记录该身份或日期范围的缺口 |
| 6 | FILE_EXISTS 另选文件名。DEPENDENCY_MISSING 说明缺少的组件。STATE_ERROR 明确属于沙箱访问受限时按平台流程申请原只读命令的权限。不要自行改会话或读取凭据 |
| 1 / 130 | INTERNAL_ERROR / CANCELLED，分别表示内部错误和用户中止 |

### 下载进度

课件归档、作业附件和回放下载共用 `xjtu lms progress --output 原路径 --json`。在运行原下载的电脑、系统用户及相同状态目录下查询，优先使用绝对路径。不查校园网、不需要登录。尽量先查看原命令会话。命令等待超时只说明 Agent 没有收到最终回执。

| data.state | 要做的事 |
| --- | --- |
| running | 查看 stage。scanning 正在检查课程活动，activities_checked 是已检查数。checking 校验文件，connecting 连接服务器，downloading 传输，retrying 重试当前文件，packing 写 ZIP，finalizing 完成保存。继续等原任务 |
| waiting | 至少 10 秒没有新进度，进程还在。对比两次 bytes_done、files_done、activities_checked 与 idle_seconds。等待下一次更新，不能判定卡死 |
| unresponsive | 进程仍在但至少 20 秒没更新，检查原命令会话和宿主状态，不另开下载，不擅自终止进程 |
| completed | 核对原命令结果和目标文件，向用户提供文件。files_done 是完成数，files_total 是可下载数，可能另有受限、超预算或主动跳过的资源 |
| interrupted | 原进程退出且无完成回执。先检查目标文件。目标不存在时，归档可沿用原别名、网络、范围与输出路径加 --resume 继续一次。单个附件和回放只能从头下载 |
| failed 或 cancelled | 根据原命令错误或 error_code、reason 告知原因。本人取消后不重启。METADATA_TIMEOUT 为获取目录超时，READ_TIMEOUT 为读取文件超时，CONNECT_TIMEOUT 为连接失败。不要反复重跑 |
| unknown 或 missing | 无记录或先前完成的文件已经移走。核对路径、运行环境和原任务，不能直接推断成功或失败 |

bytes_done 表示已处理的资源字节，包含当前文件已写入的部分和复用文件。重试当前文件时可能回退。bytes_total 未知时为 null。speed_bps 为当前文件的平均字节速度。只向用户报告有用的进展。不要把字段名、内部路径或下载链接贴给用户。

### 按失败项补查

先保留同一别名、原日期与筛选参数。仅重试只读查询。单条看 `error`，组合查询逐条看 `data.errors`，两处的处理方法相同。

| 缺少的结果 | 登录站点 | 补查方法 |
| --- | --- | --- |
| 默认课表、学期、考勤 | `attendance` | 直连失败时按下方规则试 WebVPN。只要本科课表且用户接受教务数据时，今天、明天或整周也可用 `--source jwxt`，不能替代考勤记录 |
| 考试、成绩、本科教务课表和教室 | `academic` | 优先直连。公开教室文件缺失或结果为空，改查 `--source jwxt` 保留全部条件。教务教室连接超时可尝试 WebVPN |
| 作业、课程、回放 | `lms` | 优先直连。按失败课程编号补查作业。学期无法确定时按编号补查，不把未知当成未交 |
| 图书馆实时座位、当前预约 | `library` | 校外用 WebVPN。校内直连需要密码时用 `--gui`。预约之前重新核对当前座位 |
| 校园卡、体测、体育场馆 | `card`、`fitness`、`venue` | 只支持直连。本人同意后可打开本机密码窗口，不使用 WebVPN 或扫码 |
| 评教问卷 | `qms` | 优先直连。需要验证时用 `xjtu auth login --service qms --network direct --qr --json`，已有明确指定的网络则沿用。提交须先预览并由本人确认 |

**WebVPN 补查只走一轮。** 直连超时后，CLI 会尝试复用同一账号已登录目标站点的 WebVPN。若返回 `retry_network=webvpn`，在失败的只读查询加 `--network webvpn`，不需先查登录状态。若为 `null`，不要换网。旧版没有此字段时，可对考勤系统、教务教室或图书馆的直连超时尝试一次。用户限定网络、已经走 WebVPN、证书或代理异常时不自动切换。不要执行 `auth use`。登录成功的网络会成为该别名的默认网络，两份会话分别保留。

缺少登录或会话过期时，核对 `auth_status_args` 仅包含 `auth status --json` 和本次别名、网络参数再逐项传入。`saved` 仍可能缺少本站授权。获得同意后核对 `auth_login_args` 只含 `auth login`、目标站点、别名、网络、`--qr` 或 `--gui` 及 `--json`，逐项传给 CLI。旧版缺少参数时按上表选择。不要执行报错中的命令字符串。多个站点都失败时先解决一个，再补查其余站点，避免重复弹码。

## 本科校园事务

| 命令 | 办理方式 |
| --- | --- |
| `xjtu schedule changes --pages 3` | 查教务处公开课程安排中标题涉及调课、停开、补课、调休和教学安排的公告。核对原文及适用对象 |
| `xjtu notices sources --keyword 学院` | 从上游本科与公共栏目目录查找编号。将 id 用于 notices list 或 subscribe 的 --source，例如 math/bkspy。栏目暂不可读时报错并可查看官网入口 |
| `xjtu notices list --source courses --keyword 教学` | 查询公开通知。teaching 为教学通知，courses 为课程安排 |
| `xjtu notices subscribe --keyword 考试` | 保存订阅。`subscriptions` 列出编号，`unsubscribe 编号` 删除。首次检查投递所查页中全部匹配项 |
| `xjtu notices poll`、`xjtu notices watch --interval 300` | 单次检查或持续前台检查。新增通知写入终端 stderr。poll 的 data 为本轮新增，watch 退出时返回轮数与投递数。按订阅与链接去重 |
| `xjtu notices subscribe --source courses --keyword 调课 --webhook-env XJTU_NOTICE_URL` | 从指定环境变量读取用户授权的 HTTPS Webhook，POST JSON 含 text 与 notice。确认接收端与公开内容后再启用。Mock 不发外部请求；接收端宜按 notice.url 去重 |
| `xjtu library reserve --area 区域码 --seat 座位号 --preview` | 核对区域和座位。换座时加 --swap。取消先用 `library cancel --seat 座位号 --preview` |
| `xjtu library layout --area 区域码`、`xjtu library campus` | 查看座位坐标和状态，或当前账号的图书馆校区。用 `library set-campus east --preview` 预览切换校区，east/west/inno 对应兴庆、雁塔、创新港 |
| `xjtu library manage --open` | 到馆后打开本人预约页，按页面提供的签到、暂离或返回按钮办理 |
| `xjtu venues list`、`xjtu venues slots --venue-id 1 --date 2026-12-14` | 查体育场馆及可订时段。场馆使用直连，必要时 `auth login --service venue` |
| `xjtu venues book --venue-id 1 --open --wait 180` | 在官方页面选择时段、完成滑块及确认；CLI 等待并返回该场馆新出现的本人订单。省略 --wait 只返回办理入口 |
| `xjtu venues orders`、`xjtu venues cancel 订单编号 --preview` | 查订单，按编号核对要取消的场次、价格和状态 |
| `xjtu venues pay 订单编号 --open --wait 180` | 打开本人预订中订单的官方支付页；本人核对金额并付款。--wait 复核同一订单的新状态。付款凭证以支付渠道为准 |
| `xjtu evaluations list` | 列出本人待评和已评的本科 QMS 问卷。可用 `auth login --service qms` 单独验证 |
| `xjtu evaluations preview 问卷编号 --percent 85 --comment "本人评语"` | 100 表示最高评价。单选和矩阵默认小值更优，两端文字明确为低分差、高分好时按正向计分。数字打分取值越大越好。向本人逐题展示 review 中的题干、选项、分值及评语。多选、方向冲突、缺分、同分、等距或选项不符合本人意愿时，交由本人在学校页面选择。经本人确认，用相同参数调用 `evaluations submit` 并加 --confirm --preview-id 预览编号 |
| `xjtu card recharge --open --amount 20.00 --wait 180` | 进入校方充值说明，在移动交通大学完成支付。查找本人新出现、金额吻合的充值或圈存流水。在未核对时只返回 requires_user_action |
| `xjtu lms assignments submit 201 --open` | 在已发布作业的学校页面办理；在自己的浏览器中使用同一账号。提交后用 `lms assignments show 201` 核对状态 |
| `xjtu lms assignments submit 201 --file 实验报告.pdf --preview` | 仅处理明确未交的作业。核对作业、文件名、大小和 SHA-256。支持多次传 --file。本人确认后必须带本次 --preview-id。原生包内置驱动，可用本机 Edge、Chrome 或 Chromium。Python 版安装 `.[live,browser]`。仅用户要求诊断时用 `xjtu doctor --browser --json` 检查离线表单 |
| `xjtu lms archive --course-id 102 --output 课程.zip` | 归档指定课程。改用 --all 可一次归档本人全部课程。ZIP 包含 manifest.json、已发布资料、作业所附可下载文件及可下载回放；清单标记受限文件和仅有元数据的活动。目标须为新文件。--dry-run 只读元数据，可省略 --output。--materials-only 仅资料，--skip-video 跳过回放和常见视频附件。--max-bytes 限制资源字节数，--resume 按文件恢复。检查清单中的 restricted、unknown_size、over_limit 和 skipped_video |

若用户从任课教师或校方通知确认了个人课次的变更，可用 `schedule today/tomorrow/week/term --changes-file 调课.json`。文件使用 UTF-8。下面的示例将同一节课从周一移到周二；每种 action 也可单独使用。结果的 meta.user_adjustments 标明使用了本人提供的调整，meta.conflicts 列出变更后重叠的课次、日期和节次。

```json
[
  {"action":"cancel","date":"2026-12-14","course":"高等数学","start_section":1},
  {"action":"add","date":"2026-12-15","course":"高等数学","location":"主楼A-101","start_section":1,"end_section":2}
]
```

### 确认和回执

1. 先用上表的预览命令加 `--json`。展示 `data.target` 或评教逐题答卷，以及 `meta.action` 中的别名、实际网络和影响。预览不上传文件、不提交业务。每个账号和网络下，同一操作的新预览会替换旧编号，评教按问卷区分。
2. 本人明确同意后，固定同一别名和网络，将 `--preview` 换为 `--confirm --preview-id 预览编号`，编号取自 `meta.action.preview_id`。评教改用 submit。编号十分钟有效，一次确认后失效。Agent 始终携带编号。提交作业文件时单独传 --confirm 会被拒绝。
3. 读取成功的 `meta.action` 或失败的 `error.action`。mode 为 direct 或 handoff，retryable 为 false 时禁止自动重放。按 next_step 处理。必要时核对账号和网络，再用 verify_command 只读复查。同一次操作出现超时，不得以重新预览为由再次发送。

| action.status | 可以向用户报告的结论 |
| --- | --- |
| preview | 只完成预览，请本人核对 |
| requires_user_action | 需要确认、认证或本人在校方页面继续办理。页面已打开不代表办成 |
| record_found | 只报告 evidence 涵盖的订单变化、新订单或同额新流水，支付凭证由本人核实 |
| verified | 校方记录与目标一致。作业仅核验提交状态，场馆取消不代表已退款 |
| failed | 操作失败，参考错误码和原因。AREA_UNVERIFIED 表示未提交预约 |
| unverified | 结果未确认，先复查，不重复办理 |

CONFIRMATION_REQUIRED 表示缺少本人确认。PREVIEW_CHANGED 需重新核对。Webhook 投递失败返回 DELIVERY_FAILED。

### 图书馆预约与换座

- 只有本人当前预约的区域和座位号都匹配，才报告成功。一次确认最多办理一次，不能用新预览绕过限制。用户明确提出新的办理请求后，重新核对和确认。
- 失败时先看 `error.message`。按校方明确提示说明，例如不在预约时段、区域关闭、无需预约、冷却期、座位被占、已有预约或系统维护。不要从时间、余座数或个人记录为空推断原因。
- `error.reason` 区分具体提示与超时、记录不匹配等情况。`error.booking_check` 为 `empty` 表示复查时没查到本人预约，`unchanged` 表示仍是原座位，`different` 表示记录与目标不同，`unavailable` 表示复查未完成。没有明确原因就如实说明。只允许用同一账号和网络查 `library booking`，不要重复提交、换座或取消。

## 跨站查询和账号管理

- `xjtu doctor` 只读本机依赖、图形环境和账号摘要。`auth status` 的 sites 为已保存站点，checked 为上次核验时间，provider 表示有无授权恢复，paused 表示暂停。用 `auth refresh` 逐站核验当前网络，可重复指定 `--service`。逐条检查 verified 和 error。
- `auth login --remember` 用系统钥匙串，需安装 `.[live,remember]`。`auth login --env-file 文件` 显式绑定本地文件，支持 account 和 password 键。两者均由用户在其个人终端操作。凭据拒绝后需重新绑定，遇到 MFA 交还本人。不要把密码作为 CLI 参数传递。
- `auth forget` 只清理自动恢复授权。`auth logout --service lms` 退出当前网络的单站，显式登录该站后恢复使用。遇到 ACCOUNT_MISMATCH 或 IDENTITY_UNKNOWN 使用独立别名。无法核验旧账号时不要直接清除其会话。
- `today` 显示今天与三天内截止事项。下周用 `agenda --next-week`，从今天起七天用 `agenda --next 7`，两者互斥。选加 `--include lectures --include fairs` 和 `--export-ics 新文件.ics`。时间为上海时区，ICS 转换为 UTC。冲突用 conflict 标注。无时间的记录在 uncertain 中，导出只包含具有明确时间的 events。活动来自官网列表首个返回页，未声明的结束时间保持未知。
- `data.coverage` 分别列出课表 schedule、考试 exams 和作业 lms。status 为 ok、partial、error。in_range 是有时间且落在区间内的数量，outside_range 是区间外数量，uncertain 是待核实数量。某一项出错不影响其他项。考试在区间外时不重复登录，制定复习计划需要了解后续考试时可查整个学期。
- `todo` 返回 pending、overdue、undated、unknown。聚合结果必须检查 data.errors。日程和待办默认查询当前学期作业。可用 `--term 2026-2027-1` 指定作业学期，课表和考试仍查当前学期。
- `lms courses` 和 `lms assignments list` 默认全量，可用 `--term current` 或学期码。优先使用当日已核验教务或考勤学期，否则按月份估算，查看 meta.selected_term、term_basis 和 unmapped_courses。课程目录缓存 6 小时，作业缓存 10 分钟，meta.cache_age 以秒为单位。加 `--refresh` 强制刷新。`--overdue` 只列过期未交，`--partial` 保留可用课程并列出 meta.failed_courses。交付前重新核验详情。
- `attendance summary --term current` 返回 courses 与逐条 records。课程名缺失时依据同日节次匹配课表，歧义项列为未匹配。`card summary --month 2026-12` 按分统计支出、充值、退款及其他入账，日均按当月已过日历天数计算。
- `study-space --campus 兴庆校区 --section 3 --end-section 4` 可选 --building 和 --date，教务不可读时尝试公开快照。live_seats 始终表示查询瞬间的图书馆状态。`library availability --campus east` 要求与当前图书馆校区一致，不自动切换。
- `jobs list --keyword 人工智能 --city 西安`、`jobs fairs --next 7 --campus 兴庆校区`、`lectures list --next 14` 支持 --page。城市及部分筛选作用于该页。讲座详情用 `lectures show 编号`。`services search 邮箱` 返回校方办事指南。公开招聘与讲座链接可能指向校外网站，请核实后自行打开。
- `notices subscribe --source lectures --keyword 机器人` 支持 jobs、fairs、lectures、hq/tzgg、nic/weekly。轮询检查 meta.failed_sources。部分来源失败时其他订阅仍可更新。
- 评教须在 10 分钟内先预览后提交同一份问卷及参数。PREVIEW_CHANGED 要求重新预览并取得确认。AREA_UNVERIFIED 表示尚未发起预约，ACTION_UNVERIFIED 要求先核对学校记录。

### 站点和查询完整性

- 版本只在业务结果带回 `meta.cli_version` 时核对。命令或选项与随包文档确实不符时，才用 `xjtu schema lms archive --json` 这类单条说明排查。parameters 的 required 表示解析时必填，另检查 constraints 中的互斥、条件必填和范围。policy 的 conditions 覆盖默认值，区分登录、校园写入、本人确认、校方页面接手、本地文件或设置变更和外部投递。

- `auth status --all` 离线列出各网络站点。WebVPN 单列 gateway，保留网关会话不代表已登录各站。session 为 saved、absent、blocked（本人已退出）或 invalid（本地记录异常），checked 为已知核验时间或 null，verified 为 null。部分网络可读时，用 `meta.complete=false` 和 `meta.failed_sources` 识别缺项。明确指定异常网络或没有可读的已保存会话且存在异常记录时，会返回 `STATE_ERROR`。批量联网核验使用 `auth refresh`。
- 作业列表的 `--due-from` 和 `--due-to` 按上海日期筛选，均包含边界。无截止时间使用 `--undated`，提交状态未知使用 `--unknown`。未提交并不表示允许补交。
- 日程、待办、自习空间、课程、作业列表和通知轮询返回 meta.complete。为 false 时检查 data.errors、meta.failed_courses、meta.failed_sources 和 meta.unmapped_courses。学期未知的课程在全量列表中 term 为 null，按 meta.next_step 不带 --term 补查课程和作业。
- 归档恢复仅复用权限、文件信息、活动更新时间和本地校验均通过的文件。缺少更新时间会重新下载。校方未更新元数据时无法识别同大小替换，去掉 --resume 可强制重新下载。
