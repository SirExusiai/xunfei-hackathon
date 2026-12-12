# 离线命令索引

对应 XJTU Agent CLI `0.6.0`。已知命令直接执行，无需先运行 schema。
以下用法省略了全局选项。方括号为可选参数，尖括号为占位符，竖线分隔可选值，省略号表示可重复。
条件必填、互斥选项和办理前的确认步骤见[命令参考](commands.md)与 [SKILL.md](../SKILL.md)。
组合查询先检查失败项。课表、考勤或图书馆直连失败时，按[补查步骤](commands.md#按失败项补查)尝试 WebVPN，缺登录时主动询问是否方便扫码。

全局选项 `[--json] [--mock] [--auto-login] [--profile <值>] [--network <direct|webvpn>]`。另可按用户要求运行 `xjtu --version` 或 `xjtu --help`。

## 顶层命令

- `xjtu schema [<path>…]`　离线查看命令树或单条命令的参数、限制和交互要求
- `xjtu status`　查看 CLI 模式、版本和本地会话
- `xjtu doctor [--browser]`　离线检查依赖、显示环境及本地登录状态
- `xjtu agenda [--term <值>] [--refresh] [--next <整数>] [--next-week] [--export-ics <值>] [--include <lectures|fairs>…]`　统一日程与冲突
- `xjtu today [--term <值>] [--refresh]`　今日安排与近期截止
- `xjtu todo [--term <值>] [--refresh]`　作业待办与过期项目
- `xjtu study-space --campus <值> [--building <值>] --section <整数> [--end-section <整数>] [--date <YYYY-MM-DD>]`　连续节次空教室与图书馆当前余座

## auth

- `xjtu auth login [--force] [--gui] [--role <undergrad|graduate>] [--captcha] [--qr] [--remember] [--env-file <值>] [--fix-permissions] [--service <academic|attendance|lms|library|card|fitness|qms|venue>]`　先核验并复用已有会话，必要时登录
- `xjtu auth refresh [--service <academic|attendance|lms|library|card|fitness|qms|venue>…]`　按需刷新多个已授权站点
- `xjtu auth forget`　移除自动恢复凭据，保留会话
- `xjtu auth status [--all] [--check] [--service <academic|attendance|lms|library|card|fitness|qms|venue>]`　查看本地会话，可选联网核验
- `xjtu auth logout [--service <academic|attendance|lms|library|card|fitness|qms|venue>]`　清除指定或当前账号的本地会话，默认清除该别名的两种网络
- `xjtu auth accounts`　列出账号别名、身份及当前选择
- `xjtu auth use <name>`　切换后续命令使用的账号

## schedule

- `xjtu schedule today [--changes-file <值>] [--source <attendance|jwxt>]`　查询今天课表
- `xjtu schedule tomorrow [--changes-file <值>] [--source <attendance|jwxt>]`　查询明天课表
- `xjtu schedule week [--changes-file <值>] [--source <attendance|jwxt>] [--next] [--date <YYYY-MM-DD>]`　查询整周课表
- `xjtu schedule terms`　列出考勤系统可查询的学期码和起止日期
- `xjtu schedule term [--term <值>] [--changes-file <值>]`　按站点学期起止日期查询整学期课表
- `xjtu schedule changes [--pages <整数>] [--source <值>] [--keyword <值>]`　查询公开调停课及教学安排公告

## exams

- `xjtu exams list [--term <值>]`　列出当前学期考试安排

## grades

- `xjtu grades list [--term <值>]`　列出已发布成绩
- `xjtu grades summary [--term <值>] [--course <值>…]`　按学分计算加权均分、绩点和计入门数

## attendance

- `xjtu attendance list [--page <整数>] [--page-size <整数>]`　列出考勤刷卡流水
- `xjtu attendance records [--page <整数>] [--page-size <整数>] [--from <YYYY-MM-DD>] [--to <YYYY-MM-DD>]`　按时间查询逐节考勤结果
- `xjtu attendance summary [--term <值>]`　按课程汇总考勤

## classrooms

- `xjtu classrooms search --campus <值> [--building <值>] [--date <YYYY-MM-DD>] --section <整数> [--end-section <整数>] [--source <jwxt|public>] [--export-svg <值>]`　按校区、楼栋、日期及连续节次搜索

## lms

- `xjtu lms clear-cache`　清除当前别名的课程与作业缓存，可用 --network 限定网络
- `xjtu lms courses [--term <值>] [--refresh]`　列出我的课程及课程 ID
- `xjtu lms assignments list [--course-id <整数>] [--pending] [--overdue] [--due-from <YYYY-MM-DD>] [--due-to <YYYY-MM-DD>] [--undated] [--unknown] [--partial] [--term <值>] [--refresh]`　列出已发布作业、截止时间及提交状态
- `xjtu lms assignments show <assignment_id>`　查询已发布作业的状态与附件
- `xjtu lms assignments submit <assignment_id> [--file <值>…] [--open] [--preview] [--confirm] [--preview-id <值>]`　在学校作业页面交付文件或取得办理入口
- `xjtu lms attachments download --assignment-id <整数> --upload-id <整数> --output <值> [--read-timeout <整数>]`　下载作业中明确允许下载的附件
- `xjtu lms replays list --course-id <整数>`　列出已发布的回放活动
- `xjtu lms replays tracks --lesson-id <整数>`　查看回放的音视频轨道
- `xjtu lms replays download --lesson-id <整数> --track-id <整数> --output <值> [--read-timeout <整数>]`　保存选中的可下载轨道
- `xjtu lms progress --output <值>`　查看指定目标的下载进度，不联网、不读取账号
- `xjtu lms archive [--course-id <整数>] [--all] [--output <值>] [--dry-run] [--materials-only] [--skip-video] [--max-bytes <整数>] [--resume] [--read-timeout <整数>]`　将已发布的课件、作业附件和回放归档到 ZIP

## calendar

- `xjtu calendar list`　列出已发布的学年校历图片

## library

- `xjtu library floors`　查看校区和楼层代码
- `xjtu library areas --floor <值>`　列出楼层的区域码和名称
- `xjtu library seats --area <值> [--available]`　列出指定区域座位状态
- `xjtu library booking`　查看本人当前座位预约
- `xjtu library layout --area <值>`　查询实时座位平面坐标和状态
- `xjtu library campus`　查看账号当前的图书馆校区
- `xjtu library set-campus <campus> [--preview] [--confirm] [--preview-id <值>]`　修改本人的图书馆校区
- `xjtu library manage [--open]`　进入本人预约页，在馆时按学校显示的按钮签到、暂离或返回
- `xjtu library reserve --area <值> --seat <值> [--swap] [--preview] [--confirm] [--preview-id <值>]`　申请预约座位并核对当前预约记录
- `xjtu library cancel --seat <值> [--preview] [--confirm] [--preview-id <值>]`　取消本人当前指定座位的预约
- `xjtu library availability [--campus <east|inno|west>]`　当前校区各区域实时余座

## fitness

- `xjtu fitness years`　列出可查体测学年
- `xjtu fitness scores --year <值>`　查看该学年总评与分项成绩

## card

- `xjtu card balance`　查看余额和卡状态，金额单位为分。需单独认证时运行 xjtu auth login --service card（仅直连）
- `xjtu card transactions [--page <整数>] [--page-size <整数>] [--from <YYYY-MM-DD>] [--to <YYYY-MM-DD>]`　分页查询指定日期内的流水，金额单位为分
- `xjtu card recharge [--open] [--wait <整数>] [--amount <值>]`　查看学校充值流程，并可核对本人付款后的新增流水
- `xjtu card summary [--month <YYYY-MM>]`　按月汇总校园卡流水

## notices

- `xjtu notices sources [--keyword <值>]`　列出学校部门和学院的公开通知栏目
- `xjtu notices list [--pages <整数>] [--source <值>] [--keyword <值>]`　查询公开教学通知
- `xjtu notices subscribe [--source <值>] [--keyword <值>] [--webhook-env <值>]`　保存一条通知订阅
- `xjtu notices subscriptions`　列出本地订阅
- `xjtu notices unsubscribe <id>`　移除指定订阅
- `xjtu notices poll [--pages <整数>]`　检查订阅，投递并返回新增通知
- `xjtu notices watch [--pages <整数>] [--interval <整数>] [--count <整数>]`　在前台定期检查并投递，Ctrl+C 停止

## evaluations

- `xjtu evaluations list`　列出本人的问卷、教师和状态
- `xjtu evaluations preview <id> --percent <值> --comment <值>`　预览拟填答卷
- `xjtu evaluations submit <id> --percent <值> --comment <值> [--confirm] [--preview-id <值>]`　提交指定答卷

## venues

- `xjtu venues list`　查询场馆及编号
- `xjtu venues slots --venue-id <整数> [--date <YYYY-MM-DD>]`　查询可约时段
- `xjtu venues book --venue-id <整数> [--open] [--wait <整数>]`　进入学校场馆预订页
- `xjtu venues orders`　查询本人订单
- `xjtu venues pay <id> [--open] [--wait <整数>]`　打开指定待处理订单的学校支付页并可复核订单状态
- `xjtu venues cancel <id> [--preview] [--confirm] [--preview-id <值>]`　取消指定场馆订单

## jobs

- `xjtu jobs list [--keyword <值>] [--page <整数>] [--city <值>]`　招聘岗位
- `xjtu jobs fairs [--keyword <值>] [--page <整数>] [--next <整数>] [--campus <值>]`　宣讲会、双选会

## lectures

- `xjtu lectures show <id>`　查看讲座详情
- `xjtu lectures list [--keyword <值>] [--page <整数>] [--next <整数>] [--campus <值>]`　讲座预告

## services

- `xjtu services search <keyword>`　检索办理流程和官方指南
