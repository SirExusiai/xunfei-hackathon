# 组合工作流

## A · 考试周复习计划

用户说“帮我制定下周复习计划，结合课表、考试和未完成作业，合理安排每天的复习时间”时：

1. 运行 `xjtu schedule week --next --json` 取得周一、周日及每天课程。并查询 `xjtu exams list --json`、`xjtu lms assignments list --json`。演示时三条都附加 `--mock`。
2. 按日期排入课与考试的确切起止时间。提取最早的作业截止时刻和考试时刻。区分已提交、未提交、待核实。日期或时间缺失时向用户标明。
3. 先安排迫近的作业和考试，再给难点留复盘时段。把复习任务放到相应考试之前，给课间交通和休息留余量。不清楚个人作息时说明假设。
4. 给出七天的日期、每天可执行的时间段和目标；允许必要的休息日。最后核对与课表和考试的重叠、作业截止时间、是否误排已提交项目。

## B · 校园学习管理

先用 `xjtu lms assignments list --json` 按 due_at 排序，对 pending 建立清单。无截止时间或提交状态未知的项目单列。用户只关注某门课时，用 `xjtu lms courses --json` 找到 id，再传 `--course-id`。结合 `xjtu schedule week --json` 或 `--next` 标出可用时段。在清单里列课程、作业、截止时间和建议开工时段。日历和提醒需要额外授权。

## C · 校园空间查询

根据用户的日期、校区、楼栋以及所需连续节次调用 `xjtu classrooms search`。例如“下周一在兴庆校区主楼A自习两节，从第3节开始”，用实际日期传入 `--date`，再传 `--campus 兴庆校区 --building 主楼A --section 3 --end-section 4 --json`。从返回的 room、capacity、start_section、end_section 选出合适地点。空结果可在用户接受的范围内扩大楼栋选择。结果表示教务排课空闲，现场座位和开门情况须到场确认。

如使用研究生身份或用户只想查公开信息，给教室命令加 `--source public`。遇到 DATA_UNAVAILABLE，应说明该日期缺快照。用户也接受图书馆时，依次调用 `library floors`、`library areas --floor …`、`library seats --area … --available`，用返回的区域名与座位号列出备选，并注明查询时刻。
