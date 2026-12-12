# 组合工作流

## 先处理缺项

本人在本机查下周日程用 `xjtu agenda --next-week --auto-login --json`，省略网络，让 CLI 按站点选取同一账号的会话。先核对返回的起止日期。保留成功项，按[命令参考](commands.md#按失败项补查)单独补查用户需要的部分。原查询有账号别名时，每一步都沿用。已有登录尝试、用户取消或验证失败时，不主动再弹窗。只补查数据，不重做导出、订阅、支付、预约或提交。

若只有 `unmapped_courses`，只补查思源学堂。对 `unmapped_course_ids` 里的编号逐个运行 `xjtu lms assignments list --course-id 课程编号 --refresh --json`，按原日期范围筛选。不要重查正常的课表和考试。旧版没有 `coverage` 时先看 `data.errors` 和日期，用户关心且无法确定的项目再查一次单项。

例如查日程时考试和作业都成功，只有课表直连超时：

1. 先保留考试和作业。今天用 `xjtu --network webvpn schedule today --json`。其他范围用 `xjtu --network webvpn schedule week --date YYYY-MM-DD --json`，每个涉及的自然周查一次，最后按原始起止日期截取。
2. 若可直接读取，跳到第 4 步。若提示未登录、已过期或需要 WebVPN，运行 `xjtu auth status --network webvpn --json`。若只是 WebVPN 网络不通，跳过扫码，按命令参考检查能否改用教务课表。
3. 需要用户参与时说“考试和作业查到了，课表需要用学校 WebVPN 补查。现在方便扫码吗？”本人同意后，Agent 执行 `xjtu auth login --service attendance --network webvpn --qr --json`，成功后接着补查失败的日期。用户拒绝或验证未完成时保留已知安排，说明课表未核实。
4. 合并课程、考试与作业，按时间重排并核对冲突。若仍缺课表，只提供已知的固定安排和可调整的学习任务，不把未核实的时间段推荐为空闲。

## A · 考试周复习计划

用户说“帮我制定下周复习计划，结合课表、考试和未完成作业，合理安排每天的复习时间”时：

1. 运行 `xjtu schedule week --next --json` 取得周一、周日及每天课程。并查询 `xjtu exams list --json`、`xjtu lms assignments list --json`。演示时三条都附加 `--mock`，不登录。真实查询中任何一项失败，先按上面的流程补查。
2. 按日期排入课与考试的确切起止时间。提取最早的作业截止时刻和考试时刻。区分已提交、未提交、待核实。日期或时间缺失时向用户标明。
3. 先安排迫近的作业和考试，再给难点留复盘时段。把复习任务放到相应考试之前，给课间交通和休息留余量。不清楚个人作息时说明假设。
4. 给出七天的日期、每天可执行的时间段和目标；允许必要的休息日。最后核对与课表和考试的重叠、作业截止时间、是否误排已提交项目。

## B · 校园学习管理

先用 `xjtu lms assignments list --partial --json` 按 due_at 排序，对 pending 建立清单。若 `meta.failed_courses` 或 `data.errors` 的 `courses` 列出了失败课程，对每门失败课程用 `xjtu lms assignments list --course-id 课程编号 --refresh --json` 补查一次，保留原筛选条件。不要把部分结果说成全部作业。无截止时间或提交状态未知的项目单列。用户只关注某门课时，用 `xjtu lms courses --json` 找到 id，再传 `--course-id`。结合课表标出可用时段。在清单里列课程、作业、截止时间和建议开工时段。日历和提醒需要额外授权。

## C · 校园空间查询

本科优先用教务系统。公开排课文件缺失或没有匹配项时，沿用原条件，将 `--source public` 换成 `--source jwxt`。教务直连失败后才尝试 `xjtu --network webvpn classrooms search --source jwxt --campus 兴庆校区 --section 3 --json`，示例条件须替换为原查询条件。缺少登录时按上面的扫码流程把站点换成 `academic`。用户限定免登录或研究生身份时不切换到本科教务。

根据用户的日期、校区、楼栋以及所需连续节次调用 `xjtu classrooms search`。例如“下周一在兴庆校区主楼A自习两节，从第3节开始”，用实际日期传入 `--date`，再传 `--campus 兴庆校区 --building 主楼A --section 3 --end-section 4 --json`。从返回的 room、capacity、start_section、end_section 选出合适地点。空结果可在用户接受的范围内扩大楼栋选择。结果表示教务排课空闲，现场座位和开门情况须到场确认。

如使用研究生身份或用户只想查公开信息，给教室命令加 `--source public`。遇到 DATA_UNAVAILABLE，说明当天的空闲教室信息暂时查不到。用户也接受图书馆时，依次调用 `library floors`、`library areas --floor …`、`library seats --area … --available`，列出系统标为空闲的座位。尤其在夜间，不能仅凭空位推断区域开放、免预约或可入馆。用户只找位置时不提交预约。
