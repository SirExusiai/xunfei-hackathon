# 源码归属与分发

2026-12-12，调整源自 XJTUToolBox 的 `xjtu_agent/upstream/library/seats.py`，在实际预约、取消和修改校区前提供只读预览及确认核对。该模块和 `upstream/qms.py`、`upstream/venue.py` 的业务写请求停用自动重定向，避免重放。

2026-12-12，调整源自 XJTUToolBox 的 `xjtu_agent/upstream/lms/lms.py` 和 `models.py`，保留缺少学期等可选信息的可见课程。

0.4 调整上游教务用户信息投影、考勤课程名保留和图书馆预约区域核验。扩展的只读服务数据来自[学生就业网](https://job.xjtu.edu.cn/)、[学术资源平台](https://meeting.xjtu.edu.cn/)、[网信中心](https://nic.xjtu.edu.cn/xsfw.htm)和[后勤保障部](https://hq.xjtu.edu.cn/)。校方系统可能调整页面和访问范围。

2026-12-12，调整源自 XJTUToolBox 的 `xjtu_agent/upstream/fitness/score.py`，为体测学年查询增加一次有条件的重试，识别校方明确返回的学年成绩空记录。CLI 保留体测站点的 HTTP 5xx 状态并说明失败环节。

2026-12-12，调整源自 XJTUToolBox 的场馆模块 `xjtu_agent/upstream/venue.py`，从 HTML 标题和正文识别预订时间限制，仅向 CLI 传递归纳后的原因和已识别的时段。

2026-12-12，图书馆接入参考 XJTUToolBox 的 `app/utils/session_manager.py` 和 `app/sessions/library_session.py`。CLI 在直连前限时探测校内考勤入口，使用 WebVPN 时先核验网关，预约页解析增加了对“暂无入馆申请”的识别。

2026-12-12，调整源自 XJTUToolBox 的 `xjtu_agent/upstream/card/launch.py` 和 `campus_card.py`，通过 `NewLogin.postLogin` 优先使用校园卡回调票据，并沿用上游 `app/sessions/campus_card_session.py` 的会话失效判据。

XJTU Agent CLI 以 GNU GPL 第 3 版分发。完整许可证随源码及安装包提供。分发本作品或其二进制时，保留许可证、署名及修改说明，并依 GPLv3 第 4 至 6 条向接收者提供相应源码和构建材料。比赛交付可提供本仓库的完整源码及安装说明。

校园访问代码来自 yan-xiaoo 及 XJTUToolBox 贡献者。审计版本为 [05de35c9be65fa09b031532c99d159cace1c907c](https://github.com/yan-xiaoo/XJTUToolBox/tree/05de35c9be65fa09b031532c99d159cace1c907c)。原项目附带 [GPLv3 全文](https://github.com/yan-xiaoo/XJTUToolBox/blob/05de35c9be65fa09b031532c99d159cace1c907c/LICENSE)，本仓库的 [LICENSE](LICENSE) 随附同一文本。

2026-12-11，比赛版把以下 Python 模块移入 `xjtu_agent/upstream/`，调整包内导入并按 CLI 所需裁剪方法。原目录与子包同名。身份认证保留 CAS、MFA、图形验证码和身份选择，修正验证码续填及选择身份时可信设备参数的传递。考勤保留直连认证、学期课表及分页流水。教务保留课表、考试、成绩、学生角色和空闲教室。研究生管理系统保留成绩查询。思源学堂保留课程、活动与作业详情请求，按需读取小组提交记录，省略附件与回放下载。学期周次解析摘自 `schedule/schedule_service.py`，节次时间取自 `schedule/xjtu_time.py`。其余命令行接口、输出投影、会话存储、Mock、Skill 和演示为本项目实现。

2026-12-12，0.2 版增加了以下源自同一审计版本的代码。认证复用 `auth/new_qrcode_login.py`、`auth/util.py` 的 WebVPN 地址转换、`app/utils/session_manager.py` 的门户校验与站点访问范围。学校校历来自 `jwxt/calendar.py`，公开教室快照读取逻辑来自 `app/threads/CFEmptyRoomThread.py` 与 `upload_empty_room.py`。考勤和成绩统计复用 `attendance/attendance.py` 与上游加权统计函数。图书馆保留 `library/seats.py` 的查询与预约信息解析，校园卡及体测复用对应业务模块与 `app/sessions/campus_card_session.py`、`fitness_session.py` 的登录初始化。思源学堂增加 `lms/lms.py`、`lms/models.py` 的附件路径、RMS 票据交换和回放轨道查询。本站点适配删减了 GUI、写操作和与命令无关的输出字段，增加了按账号保存、错误映射、限域请求头与安全的文件导出。

2026-12-12，0.3 版继续基于同一 XJTUToolBox 版本开发。教务通知的来源、列表解析与分页参考 `notification/crawlers/jwc.py`，院系与部门栏目目录和通用解析器摘自 `notification/sources.json` 和 `notification/crawlers/generic.py`。图书馆选座、换座及取消参数来自 `library/seats.py`。本科评教使用 `qms/judge.py` 及 `app/sessions/qms_session.py`，改为使用本人提供的评分比例和评语，并提供逐题预览。单选与矩阵题按校方选项分值匹配，无法确定时停止拟答。体育场馆查询及订单取消来自 `app/venues/venue.py` 与 `app/sessions/venue_session.py`，预订交由校方页面处理。课程归档复用既有 LMS 查询与下载接口。作业交付使用学生可见表单；参考[畅课学生指南](https://support.tronclass.com/cn/quick-guide/student/homework/submit-homework/)。充值流程采用[校网络信息中心发布的办理说明](https://nic.xjtu.edu.cn/info/1681/8594.htm)。
