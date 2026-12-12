"""统一命令入口，所有查询的 stdout 由此模块写出。"""
import argparse
from contextlib import redirect_stdout
from datetime import timedelta
import io
import json
import os
import re
import sqlite3
import sys

from . import __version__, store, action_cli, actions, dashboard, discovery
from .command_schema import LOCAL
from .core import CampusError, clock, invalid, parse_date, unavailable
from .session_state import DIRECT_ONLY, auth_guidance, service_for
from .upstream.library.floors import CAMPUS_FLOORS


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, add_help=False, allow_abbrev=False, **kwargs)
        self._optionals.title = "选项"
        self._positionals.title = "命令"
        self.add_argument("-h", "--help", action="help", help="显示本级命令帮助")

    def format_help(self):
        return super().format_help().replace("usage: ", "用法：", 1)

    def error(self, message):
        raise invalid(f"参数缺失、取值无效或命令无法识别。请运行 {self.prog} --help。")


def build_parser():
    root = Parser(prog="xjtu", description="XJTU Agent CLI · 西安交通大学校园服务",
                  epilog="--json、--mock 和 --auto-login 可放在任一级命令前后。")
    root.add_argument("--version", action="version", version=f"XJTU Agent CLI {__version__}", help="显示版本")
    root.add_argument("--json", action="store_true", help="输出一个 UTF-8 JSON 对象")
    root.add_argument("--mock", action="store_true", help="使用离线示例数据")
    root.add_argument("--auto-login", action="store_true", help="仅个人只读查询，缺登录时在本机验证一次，成功后补查")

    root.add_argument("--profile", metavar="别名", help="只使用指定的本地账号")
    root.add_argument("--network", choices=["direct", "webvpn"], help="本次命令只使用指定网络的会话")

    def pagination(node):
        node.add_argument("--page", type=int, default=1, metavar="页码", help="从第 1 页开始")
        node.add_argument("--page-size", type=int, default=20, metavar="条数", help="每页 1–100 条，默认 20")

    def date_range(node):
        node.add_argument("--from", dest="since", metavar="开始日期", help="YYYY-MM-DD，默认截至日往前 6 天")
        node.add_argument("--to", dest="until", metavar="截至日期", help="YYYY-MM-DD，默认今天")

    def academic_term(node):
        node.add_argument("--term", metavar="学期码", help="指定学期，如 2026-2027-1")

    def commands(parent, title):
        return parent.add_subparsers(title=title, required=True, metavar="子命令")

    def sub(group, name, desc, operation=None):
        node = group.add_parser(name, description=desc, help=desc)
        if operation:
            node.set_defaults(operation=operation)
        return node

    top = commands(root, "校园服务")
    schema = sub(top, "schema", "离线查看命令树或单条命令的参数、限制和交互要求", "schema")
    schema.add_argument("path", nargs="*", metavar="命令", help="如 lms assignments list，省略则列出全部命令")
    sub(top, "status", "查看 CLI 模式、版本和本地会话", "status")
    auth = commands(sub(top, "auth", "管理校园身份认证"), "认证命令")
    login = sub(auth, "login", "先核验并复用已有会话，必要时登录", "login")
    login.add_argument("--force", action="store_true", help="跳过会话复用，核验同一账号后更新目标站点")
    login.add_argument("--gui", action="store_true", help="需要密码时在本机窗口输入账号、密码和验证码")
    login.add_argument("--role", choices=["undergrad", "graduate"], help="本科生 undergrad 或研究生 graduate；已有别名沿用原身份，新别名默认本科")
    method = login.add_mutually_exclusive_group()
    method.add_argument("--captcha", action="store_true", help="首次提交即显示图形验证码")
    method.add_argument("--qr", action="store_true", help="弹窗显示二维码，用移动交通大学扫码。无图形界面时在交互终端提示图片路径。图书馆通过 WebVPN 网关登录")
    method.add_argument("--remember", action="store_true", help="经验证后保存密码到系统钥匙串")
    method.add_argument("--env-file", help="显式绑定凭据文件供后续自动恢复")
    login.add_argument("--fix-permissions", action="store_true", help="将本人凭据文件权限设为 0600")
    refresh = sub(auth, "refresh", "按需刷新多个已授权站点", "refresh")
    forget = sub(auth, "forget", "移除自动恢复凭据，保留会话", "forget")
    status = sub(auth, "status", "查看本地会话，可选联网核验", "auth_status")
    status.add_argument("--all", action="store_true", help="离线列出各网络的站点状态和最近核验时间")
    status.add_argument("--check", action="store_true", help="向所选站点核验当前会话")
    for node in (login, status):
        node.add_argument("--service", choices=["academic", "attendance", "lms", "library", "card", "fitness", "qms", "venue"],
                          default=None if node is status else "academic",
                          help="验证站点：教务、考勤、思源学堂、图书馆、校园卡、体测、本科评教或场馆")
    logout = sub(auth, "logout", "清除指定或当前账号的本地会话，默认清除该别名的两种网络", "logout")
    sites = ["academic", "attendance", "lms", "library", "card", "fitness", "qms", "venue"]
    refresh.add_argument("--service", action="append", choices=sites, help="指定站点，可重复")
    logout.add_argument("--service", choices=sites, help="仅退出当前网络的一个站点")
    for node in (login, status, logout, refresh, forget):
        node.add_argument("--profile", default=argparse.SUPPRESS, metavar="别名", help="本地账号别名；首次登录默认为 default")
    sub(auth, "accounts", "列出账号别名、身份及当前选择", "accounts")
    select = sub(auth, "use", "切换后续命令使用的账号", "use")
    select.add_argument("name", metavar="别名", help="已登录的账号别名")
    for node in (login, status, logout, select, refresh):
        node.add_argument("--network", choices=["direct", "webvpn"], default=argparse.SUPPRESS,
                          help="只操作直连或 WebVPN 会话，两者分别保存")

    schedule = commands(sub(top, "schedule", "查询当前学期课表"), "课表命令")
    for name, label in [("today", "今天"), ("tomorrow", "明天"), ("week", "整周")]:
        node = sub(schedule, name, f"查询{label}课表", "schedule")
        node.set_defaults(period=name)
        node.add_argument("--changes-file", metavar="JSON文件", help="叠加本人核实的临时调停课")
        node.add_argument("--source", choices=["attendance", "jwxt"], default="attendance",
                          help="选择考勤系统（默认）或本科教务 jwxt")
        if name == "week":
            dates = node.add_mutually_exclusive_group()
            dates.add_argument("--next", action="store_true", help="查询下一个自然周")
            dates.add_argument("--date", metavar="日期", help="查询指定日期所在周，格式 YYYY-MM-DD")
    sub(schedule, "terms", "列出考勤系统可查询的学期码和起止日期", "terms")
    term = sub(schedule, "term", "按站点学期起止日期查询整学期课表", "schedule")
    term.set_defaults(period="term", source="attendance")
    academic_term(term)
    term.add_argument("--changes-file", metavar="JSON文件", help="叠加本人核实的临时调停课")
    for name, label in [("exams", "当前学期考试安排"), ("grades", "已发布成绩"), ("attendance", "考勤刷卡流水")]:
        group = commands(sub(top, name, "查询" + label), "查询命令")
        node = sub(group, "list", "列出" + label, name)
        if name == "attendance":
            attendance = group
            pagination(node)
            records = sub(group, "records", "按时间查询逐节考勤结果", "records")
            pagination(records)
            date_range(records)
        else:
            academic_term(node)
        if name == "grades":
            summary = sub(group, "summary", "按学分计算加权均分、绩点和计入门数", "grade_summary")
            academic_term(summary)
            summary.add_argument("--course", action="append", metavar="课程全名", help="仅统计所选课程，可重复传入")
    rooms = commands(sub(top, "classrooms", "查询空闲教室"), "教室命令")
    node = sub(rooms, "search", "按校区、楼栋、日期及连续节次搜索", "classrooms")
    node.add_argument("--campus", required=True, metavar="校区", help="完整校区名称，如兴庆校区")
    node.add_argument("--building", metavar="楼栋", help="楼栋全名，如主楼A；省略则查询该校区")
    node.add_argument("--date", metavar="日期", help="YYYY-MM-DD，默认今天")
    node.add_argument("--section", required=True, type=int, metavar="节次", help="开始节次，1–11")
    node.add_argument("--end-section", type=int, metavar="节次", help="结束节次，默认等于开始节次")
    node.add_argument("--source", choices=["jwxt", "public"], default="jwxt", help="默认查本科教务系统。public 读取免登录的按日排课文件，不使用 WebVPN")
    node.add_argument("--export-svg", metavar="新文件", help="将过滤后的教室列表保存为 SVG")
    lms = commands(sub(top, "lms", "查询思源学堂"), "思源学堂命令")
    sub(lms, "clear-cache", "清除当前别名的课程与作业缓存，可用 --network 限定网络", "clear_cache")
    courses = sub(lms, "courses", "列出我的课程及课程 ID", "courses")
    tasks = commands(sub(lms, "assignments", "查询课程作业"), "作业命令")
    node = sub(tasks, "list", "列出已发布作业、截止时间及提交状态", "assignments")
    node.add_argument("--course-id", type=int, metavar="课程ID", help="仅查询指定课程")
    node.add_argument("--pending", action="store_true", help="只返回已确认未提交的作业")
    node.add_argument("--overdue", action="store_true", help="仅显示已过期的未交作业")
    node.add_argument("--due-from", metavar="日期", help="截止日期下限（含），上海时间 YYYY-MM-DD")
    node.add_argument("--due-to", metavar="日期", help="截止日期上限（含），上海时间 YYYY-MM-DD")
    node.add_argument("--undated", action="store_true", help="仅显示无截止时间的作业")
    node.add_argument("--unknown", action="store_true", help="仅显示提交状态未知的作业")
    node.add_argument("--partial", action="store_true", help="保留可读课程并列出失败课程编号")
    for query in (courses, node):
        query.add_argument("--term", help="current 或学期码，如 2026-2027-1")
        query.add_argument("--refresh", action="store_true", help="跳过本地缓存")
    show = sub(tasks, "show", "查询已发布作业的状态与附件", "assignment")
    show.add_argument("assignment_id", type=int, metavar="作业ID")
    files = commands(sub(lms, "attachments", "读取作业附件"), "附件命令")
    download = sub(files, "download", "下载作业中明确允许下载的附件", "attachment")
    download.add_argument("--assignment-id", required=True, type=int, metavar="作业ID", help="作业编号")
    download.add_argument("--upload-id", required=True, type=int, metavar="附件ID", help="该作业列出的可下载附件编号")
    download.add_argument("--output", required=True, metavar="新文件", help="本地新文件路径")
    action_cli.download_options(download)
    replays = commands(sub(lms, "replays", "查看课程回放目录"), "回放命令")
    sub(replays, "list", "列出已发布的回放活动", "replays").add_argument(
        "--course-id", type=int, required=True, metavar="课程ID", help="思源学堂课程编号")
    for action, label, op in [("tracks", "查看回放的音视频轨道", "tracks"), ("download", "保存选中的可下载轨道", "recording")]:
        node = sub(replays, action, label, op)
        node.add_argument("--lesson-id", required=True, type=int, metavar="回放ID", help="使用回放目录中的活动编号")
        if action == "download":
            node.add_argument("--track-id", required=True, type=int, metavar="轨道ID", help="使用 tracks 列出的轨道编号")
            node.add_argument("--output", required=True, metavar="新文件", help="本地新文件路径")
            action_cli.download_options(node)
    calendar = commands(sub(top, "calendar", "读取教务处公开校历"), "校历命令")
    sub(calendar, "list", "列出已发布的学年校历图片", "calendar")
    library_group = sub(top, "library", "图书馆座位服务，校外请先运行 xjtu auth login --service library --qr")
    library_group.set_defaults(service="library")
    library = commands(library_group, "图书馆命令")
    sub(library, "floors", "查看校区和楼层代码", "floors")
    sub(library, "areas", "列出楼层的区域码和名称", "areas").add_argument(
        "--floor", required=True, metavar="楼层码", help="使用 floors 返回的楼层码")
    seats = sub(library, "seats", "列出指定区域座位状态", "seats")
    seats.add_argument("--area", required=True, metavar="区域码", help="使用 areas 返回的区域码")
    seats.add_argument("--available", action="store_true", help="只看系统标为空闲的座位，无法据此判断是否开放预约")
    sub(library, "booking", "查看本人当前座位预约", "booking")
    fitness = commands(sub(top, "fitness", "查询个人体测成绩"), "体测命令")
    sub(fitness, "years", "列出可查体测学年", "years")
    sub(fitness, "scores", "查看该学年总评与分项成绩", "fitness_scores").add_argument(
        "--year", required=True, metavar="学年", help="使用 years 返回的四位学年编号")
    card = commands(sub(top, "card", "查询本人校园卡"), "校园卡命令")
    sub(card, "balance", "查看余额和卡状态，金额单位为分。需单独认证时运行 xjtu auth login --service card（仅直连）", "balance")
    tx = sub(card, "transactions", "分页查询指定日期内的流水，金额单位为分", "transactions")
    pagination(tx)
    date_range(tx)
    action_cli.register(sub, commands, top, schedule, library, card, lms, tasks)
    dashboard.register(sub,top,card,library,attendance)
    discovery.register(sub,commands,top)
    return root


def prepare(args, today):
    op = args.operation
    action_cli.validate(args, today)
    for name in (args.profile, getattr(args, "name", None)):
        if name is not None and not re.fullmatch(r"[\w-]{1,48}", name):
            raise invalid("别名限 1–48 个字、字母、数字、下划线或连字符。")
    if op == "use" and args.profile and args.profile != args.name:
        raise invalid("auth use 的目标别名与 --profile 不一致，请只指定一个账号。")
    if op == "assignments":
        args.failed_courses = []
        args.due_from = parse_date(args.due_from).isoformat() if getattr(args, "due_from", None) else None
        args.due_to = parse_date(args.due_to).isoformat() if getattr(args, "due_to", None) else None
        if args.due_from and args.due_to and args.due_from > args.due_to:
            raise invalid("--due-from 不能晚于 --due-to。")
        if getattr(args, "undated", False) and (args.due_from or args.due_to or args.overdue):
            raise invalid("--undated 不能与日期范围或 --overdue 同用。")
        if getattr(args, "unknown", False) and (args.pending or args.overdue):
            raise invalid("--unknown 不能与 --pending 或 --overdue 同用。")
    if op == "auth_status":
        if getattr(args, "all", False) and (args.check or args.service):
            raise invalid("--all 仅用于离线总览。在线批量核验请使用 xjtu auth refresh。")
        args.service = getattr(args, "service", None) or "academic"
    if getattr(args, "term", None) and not (op in ("courses","assignments","attendance_summary","agenda","today","todo") and args.term == "current") and not re.fullmatch(r"[0-9]{4}-[0-9]{4}-[1-3]", args.term):
        raise invalid("学期码示例为 2026-2027-1。")
    if op in {"records", "transactions"}:
        args.end = parse_date(args.until) if args.until else today
        args.start = parse_date(args.since) if args.since else args.end - timedelta(days=6)
        if args.start > args.end:
            raise invalid("开始日期不能晚于截至日期。")
    if op == "fitness_scores" and not re.fullmatch("[0-9]{4}", args.year):
        raise invalid("请使用四位学年编号。")
    if op == "areas" and args.floor not in {f for floors in CAMPUS_FLOORS.values() for f in floors}:
        raise invalid("楼层码无效，请运行 library floors。")
    if op=="forget" and args.network:
        raise invalid("凭据按账号保存，auth forget 不接受 --network。")
    if op == "login" and args.gui and (args.qr or args.env_file is not None):
        raise invalid("--gui 不能与 --qr 或 --env-file 同用。")
    if op == "login" and args.fix_permissions and not args.env_file:
        raise invalid("--fix-permissions 必须与 --env-file 一起使用。")
    if op == "login" and args.qr:
        if args.service in {"card", "fitness", "venue"}:
            raise unavailable("该站点未提供已核实的扫码登录，请使用密码登录或已有 CAS 会话。")
        if args.service == "library" and args.network == "direct":
            raise unavailable("图书馆直连请使用密码登录。扫码登录请加 --network webvpn 验证网关。")
    if op == "schedule":
        if args.period == "range":
            args.start, args.end = args.first,args.last
        elif args.period == "week":
            anchor = parse_date(args.date) if args.date else today
            args.start = anchor - timedelta(days=anchor.weekday()) + timedelta(weeks=int(args.next))
            args.end = args.start + timedelta(days=6)
        else:
            args.start = args.end = today + timedelta(days=int(args.period == "tomorrow"))
    if op == "classrooms":
        args.date = parse_date(args.date) if args.date else today
        if args.end_section is None:
            args.end_section = args.section
        if not 1 <= args.section <= args.end_section <= 11:
            raise invalid("请使用 1 至 11 的节次，结束节次应大于或等于开始节次。")
    if op in {"attendance", "records", "transactions"} and (args.page < 1 or not 1 <= args.page_size <= 100):
        raise invalid("页码应为正整数，每页可查 1 至 100 条。")
    for field in ("course_id", "assignment_id", "upload_id", "lesson_id", "track_id", "venue_id"):
        value = getattr(args, field, None)
        if value is not None and value < 1:
            raise invalid(f"--{field.replace('_', '-')} 必须为正整数。")


def _request(args, operation=None):
    """已校验参数的单次请求。重查不重复解析日期，也不会重放导出。"""
    op = operation or args.operation
    public = op == "calendar" or (op == "classrooms" and args.source == "public")
    if op == "login" and args.profile is None:
        args.profile = (store.account() or {}).get("profile")
    saved = None
    if op != "login" and not public:
        args.profile, saved = store.selected_session(args.profile, args.network)
        if not saved and store.wait_for_login(args.profile or "default"):
            args.profile, saved = store.selected_session(args.profile or "default", args.network)
    if op != "login" and not public and not saved:
        service = service_for(op, args)
        if service in DIRECT_ONLY and args.network == "webvpn":
            raise unavailable("此站点仅支持直连，请使用 --network direct。")
        option = f" --profile={args.profile}" if args.profile else ""
        if service in DIRECT_ONLY:
            args.selected_network = "direct"
        network = getattr(args, "selected_network", None) or args.network
        if network:
            option += f" --network {network}"
        if service == "library":
            raise CampusError("AUTH_REQUIRED", f"请运行 xjtu auth login{option} --service library。校外需登录 WebVPN。", 3)
        raise CampusError("AUTH_REQUIRED", f"需要登录对应站点。可用 xjtu auth login --service {service}{option}。", 3)
    from .live import run
    return run("grades" if op == "grade_summary" else op, args, saved)


def dispatch(args, mock, today):
    if mock:
        from .mock import MockCampus

    op = args.operation
    prepare(args, today)
    if op == "download_progress":
        from .transfers import status
        args.provider_name = "local"
        return {"state": "unknown"} if mock else status(args.output)
    if op in action_cli.WRITES_AND_HANDOFFS | {"preview"}:
        args.action_mock = mock
        args.action_network = args.network or ("direct" if mock else None)
        if mock:
            args.action_identity = "mock"
    if op in dashboard.OPERATIONS:
        args.provider_name = "local" if op=="doctor" else "campus"
        return dashboard.run(args,mock,today,dispatch)
    if op in discovery.PUBLIC:
        args.provider_name = op
        return discovery.query(op,today,mock=mock,page=getattr(args,"page",1), keyword=getattr(args,"keyword",""),
              campus=getattr(args,"campus",""),city=getattr(args,"city",""),count=getattr(args,"next",None),identifier=getattr(args,"id",None))
    if op in action_cli.NEWS:
        from . import notices
        return notices.run(args, mock, today)
    if op == "recharge" and (mock or not args.wait):
        result = action_cli.recharge()
        if mock and args.wait:
            result.update(status="matching_transaction_found", transaction=MockCampus(today, args.profile).recharge(args.cents),
                instruction="演示模式返回虚构的匹配流水。")
        return action_cli.portal(result, args, mock)
    if op == "clear_cache":
        args.provider_name = "local"
        profile = None if mock else (store.account(args.profile) or {}).get("profile")
        return dict(cleared=store.clear_learning(profile, args.network) if profile else 0)
    if op == "forget":
        if not mock:
            profile = (store.account(args.profile) or {}).get("profile")
            if profile:
                with store.login_lock(profile):
                    store.forget(profile)
        return dict(forgotten=True)
    if op == "refresh":
        if not mock and not args.profile:
            args.profile = (store.account() or {}).get("profile")
        saved = None if mock else store.read(profile=args.profile, network=args.network)
        sites = args.service or (["academic", "attendance", "lms"] if mock else
                                 [s for s in (saved[2].get("sites",[]) if saved else []) if s != "gateway"])
        if not sites:
            raise CampusError("AUTH_REQUIRED", "请先运行 xjtu auth login。", 3)
        rows = []
        for site in dict.fromkeys(sites):
            try:
                checked = dispatch(argparse.Namespace(**{**vars(args), "operation":"auth_status", "check":True, "service":site}),mock,today)
                rows.append(dict(service=site, verified=mock or checked["verified"]))
            except CampusError as exc:
                rows.append(dict(service=site, verified=False, error=exc.code))
        return rows
    if op == "accounts":
        return [dict(profile="demo", role="undergrad", active=True, network="direct", networks=["direct"])] if mock else store.accounts()
    if op == "floors":
        return [dict(campus=c, floor=f) for c, floors in CAMPUS_FLOORS.items() for f in floors]
    if op in {"status", "auth_status"}:
        record = {} if mock else store.account(args.profile) or {}
        networks = ["direct"] if mock else record.get("networks", [])
        if op == "auth_status" and getattr(args, "all", False):
            args.provider_name = "local"
            return dashboard.site_status(record, args, mock)
        network = args.network or ("direct" if mock else record.get("network"))
        data = dict(session="demo" if mock else "saved" if network in networks else "absent",
                    role="undergrad" if mock else record.get("role"), verified=False,
                    profile="demo" if mock else record.get("profile", args.profile),
                    network=network, networks=networks)
        if not mock and record:
            saved = store.read(profile=record["profile"], network=network)
            payload = saved[2] if saved else {}
            config = store.provider(record["profile"]) or {}
            data.update(sites=payload.get("sites", []), checked=payload.get("checked", {}),
                        method=payload.get("method"), provider=config.get("kind"), paused=config.get("paused",False))
        if op == "status":
            data.update(version=__version__, mode="mock" if mock else "live", today=today.isoformat())
        if op == "status" or not args.check or mock:
            return data
        if network not in networks:
            raise CampusError("AUTH_REQUIRED", "所选账号在该网络下没有本地登录会话。", 3)
        args.profile = record["profile"]
        op = "check"
    if mock:
        if op in ("courses","assignments"):
            if args.term=="current":
                args.term=MockCampus(today).terms(args)[0]["term"]
            if op=="assignments" and args.course_id is not None and args.course_id not in (101,102,103):
                raise invalid("演示课程不存在。")
            if args.term and args.term!=MockCampus(today).terms(args)[0]["term"]:
                if op == "assignments" and args.course_id is not None:
                    raise invalid("指定课程不在查询范围内。")
                return []
        if op in {"login", "logout", "use"}:
            raise unavailable("演示身份已就绪，认证管理命令仅用于真实模式。")
        campus = MockCampus(today, args.profile)
        if op in action_cli.SERVICES:
            from . import demo_actions
            result = demo_actions.run(campus, args)
        else:
            result = getattr(campus, "grades" if op == "grade_summary" else op)(args)
    elif op == "use":
        return store.use(args.name, args.network)
    elif op == "logout":
        store.logout(args.profile, args.network, args.service)
        return dict(session="absent", role=None, verified=False, network=args.network)
    elif op in {"archive", "attachment", "recording"}:
        from .transfers import monitor
        with monitor(args) as args.transfer:
            result = _request(args, op)
            if op != "archive":
                args.transfer.complete_file(result["bytes"])
    else:
        flow = getattr(args, "login_flow", None)
        result = flow.query(args, _request) if flow else _request(args, op)
        if op == "check":
            result["profile"] = args.profile
            result["networks"] = networks
    if op in {"venue_book", "venue_pay", "homework_submit", "library_manage"}:
        return result if getattr(args, "wait", None) else action_cli.portal(result, args, mock)
    if op == "schedule" and args.changes_file:
        from .adjustments import apply
        result = apply(result, args.changes_file, args.start, args.end)
    if op == "grade_summary":
        from dataclasses import asdict
        from .upstream.score_statistics import calculate_score_statistics

        if args.course:
            names = set(args.course)
            if names.difference(r["course"] for r in result):
                raise invalid("所选课程中有名称未出现在本次成绩列表。")
            result = [r for r in result if r["course"] in names]
        summary = calculate_score_statistics(dict(coursePoint=r["credits"], score=r["score"], gpa=r["gpa"]) for r in result)
        return asdict(summary) if summary else dict(total_credit=0.0, weighted_gpa=None, weighted_average=None,
                                                    incomplete_count=len(result), course_count=0)
    if op == "classrooms" and args.export_svg:
        from .exports import export_rooms

        args.exported = export_rooms(result, args)
    if op == "assignments":
        if args.due_from or args.due_to:
            result = [r for r in result if r["due_at"] and (not args.due_from or args.due_from <= r["due_at"][:10])
                      and (not args.due_to or r["due_at"][:10] <= args.due_to)]
        if getattr(args, "undated", False):
            result = [r for r in result if not r["due_at"]]
        if getattr(args, "unknown", False):
            result = [r for r in result if r["status"] == "unknown"]
        if args.overdue:
            now = (today.isoformat()+"T12:00:00+08:00") if mock else clock().isoformat()
            result = [r for r in result if r["status"]=="pending" and r["due_at"] and r["due_at"] < now]
        if args.pending:
            result = [row for row in result if row["status"] == "pending"]
        result.sort(key=lambda row: (row["due_at"] is None, row["due_at"] or "", row["id"]))
    return result


LABELS = dict(question="题目", choice="选项", course="课程", date="日期", location="地点", start_section="起始节次", end_section="结束节次",
              start="开始", end="结束", due_at="截止", status="状态", title="标题", id="编号", course_id="课程编号",
              room="教室", campus="校区", building="楼栋", capacity="座位", credits="学分", score="成绩", gpa="绩点",
              time="时间", session="会话", role="身份", verified="在线核验", version="版本", mode="模式",
              today="今天", service="站点", active="当前账号", profile="别名", network="网络",
              networks="已保存网络", reused="复用已有会话",
              term="学期", week="教学周", teacher="教师", area="区域", floor="楼层", name="名称",
              seat_id="座位号", available="可用", year_num="学年码", year="学年", checked="默认",
              current="当前值", area_name="区域名称", swap="允许换座", sha256="SHA-256",
              total_score="总分", total_grade="总评", items="分项", balance_cents="余额（分）",
              pending_amount_cents="未结算（分）", frozen="冻结", lost="挂失", expire_date="有效期",
              card_type="卡种", records="流水", total="总记录数", attachments="附件", bytes="字节",
              path="文件", total_credit="学分合计", weighted_average="加权均分", weighted_gpa="加权绩点",
              incomplete_count="数据不全门数", course_count="计入学分门数", media_type="媒体类型",
              allow_download="可下载", size="字节", label="轨道", url="链接", instruction="办理步骤", comment="评语",
              answers="拟答内容", deadline="截止日期", percent="评分比例", price="金额（元）", venue="场馆",
              venue_id="场馆编号", area_id="场地区域编号", stock_id="时段编号", details="明细", created_at="创建时间",
              transaction="新流水", order="订单", keyword="关键词", source="来源", webhook_env="推送地址变量",
              files="文件数", courses="课程数", checks="检查轮数", delivered="已投递", removed="已移除")
VALUES = dict(demo="演示", saved="已保存", absent="无", undergrad="本科生", graduate="研究生", mock="演示",
              requires_user_action="待本人办理", matching_transaction_found="已查到匹配的新流水", order_found="已查到新订单",
              order_updated="学校已更新订单状态", cancelled="已取消", draft="待填", preview="预览", live="真实", pending="未提交", submitted="已提交", unknown="未知", valid="有效", invalid="未匹配",
              normal="正常", late="迟到", absence="缺勤", leave="请假", not_required="免考勤",
              direct="直连", webvpn="校园 WebVPN", gateway="WebVPN 网关", east="兴庆", west="雁塔", inno="创新港")


VALUES.update(blocked="已退出", absent="未保存", restricted="无下载权限", over_limit="超过上限",
              skipped_video="跳过视频", unknown_size="大小未知", planned="待下载")
LABELS.update(known_bytes="已知资源字节数", unknown_sizes="大小未知文件数", skipped="已略过文件数",
              reused_files="复用文件数", manifest="归档清单")
LABELS.update(cleared="已清除缓存条数", sites="已登录站点",method="登录方式",provider="来源",paused="暂停自动恢复", checked="最近核验",
              start_date="开始日期",end_date="结束日期",campus="校区",company="单位",category="类别",city="城市",
              major="专业",speaker="主讲",kind="类型",conflict="时间冲突", error="错误", code="代码",
              message="原因",month="月份",through="统计至",count="笔数",spent_cents="支出",recharged_cents="充值",
              daily_cents="日均支出",refund_cents="退款",other_credit_cents="其他收入",merchant="商户",
              normal="正常",absence="缺勤",late="迟到",leave="请假",pending="待确认",display="图形环境",checked_at="查询时间")
SECTIONS = dict(review="逐题拟答",events="日程",due_soon="三天内截止",next_event="下一项",uncertain="待核实",pending="待提交",
                overdue="已过期",unknown="状态未知",undated="无截止时间",errors="未取得的数据",
                live_seats="图书馆当前余座",rooms="空闲教室",merchants="商户支出",courses="按课程汇总",
                auth="登录状态",dependencies="依赖",export="日历文件",checked="最近核验")


def human(data):
    if data is None:
        return "没有符合条件的记录。"
    if isinstance(data, str):
        return data.rstrip()
    if isinstance(data, dict) and data.get("status") == "preview" and "target" in data:
        target = data["target"]
        parts = [human({k: v for k, v in target.items() if not isinstance(v, (list, dict))})]
        for name, label in (("current", "原预约"), ("files", "待交文件"), ("details", "订单明细")):
            if isinstance(target.get(name), (list, dict)) and target[name]:
                parts.append(label + "\n" + human(target[name]))
        return "\n".join(parts)
    if isinstance(data, dict) and "manifest" in data:
        lines = [human({k:v for k,v in data.items() if k != "manifest"})]
        for course in data["manifest"]:
            lines.append("【" + course["course"] + "】")
            for activity in course["activities"]:
                if activity["files"]:
                    lines.append(activity["title"])
                    lines.append(human(activity["files"]))
        return "\n".join(lines)
    if isinstance(data,dict) and any(k in SECTIONS and isinstance(v,(dict,list)) for k,v in data.items()):
        basic = {k:v for k,v in data.items() if k not in SECTIONS and k!="records"}
        if data.get("review"):
            basic.pop("answers", None)
        lines = [human(basic)] if basic else []
        for k,v in data.items():
            if k in SECTIONS and v:
                lines.append("【"+SECTIONS[k]+"】")
                lines.append(human(v))
        return "\n".join(lines) or "没有符合条件的记录。"
    rows = data if isinstance(data, list) else [data]
    def display(key, value, row):
        if key == "session" and value == "invalid":
            return "记录异常"
        if key == "verified" and value is None:
            return "未检查"
        if key == "status" and "teacher" in row and value == "pending":
            return "待考勤"
        if isinstance(value, bool):
            return "是" if value else "否"
        if value is None:
            return "—"
        if key.endswith("_cents") and key in {"spent_cents","daily_cents","recharged_cents","refund_cents","other_credit_cents"}:
            return f"¥{value/100:.2f}"
        if key in ("networks","sites"):
            return "、".join(VALUES.get(v, v) for v in value) or "—"
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return VALUES.get(str(value), str(value))
    return "\n".join("  ".join(f"{LABELS.get(k, k)} {display(k, v, row)}" for k, v in row.items()) for row in rows) or "没有符合条件的记录。"


def card_login_error(args, error):
    """补全校园卡认证指引，避免把用户引回默认的教务登录。"""
    if error.code not in {"AUTH_REQUIRED", "AUTH_EXPIRED", "INTERACTION_REQUIRED", "UNSUPPORTED"}:
        return error
    op = args.operation
    if getattr(args, "gui", False) and error.code == "INTERACTION_REQUIRED":
        return error
    if not (op in {"balance", "transactions"} or (op == "recharge" and args.wait)
            or (op in {"login", "auth_status"} and args.service == "card")):
        return error
    option = f" --profile={args.profile}" if args.profile else ""
    command = f"xjtu auth login --service card --network direct{option}，需要密码窗口时加 --gui"
    if error.code == "UNSUPPORTED" or args.network == "webvpn":
        return unavailable(f"校园卡仅支持直连，不支持单独扫码。请本人在交互终端运行 {command}。")
    return CampusError(error.code, "教务扫码后，校园卡仍可能需要单独验证。"
                       f"请本人在交互终端运行 {command}，按提示完成统一身份认证。", error.exit_code)


def _scope_options(tokens):
    """任意层级均允许指定账号和网络，但不能用后面的参数覆盖目标。"""
    scope, remaining, flags = {}, [], []
    it = iter(tokens)
    for token in it:
        if token == "--":
            remaining.extend([token, *it])
            break
        if token == "--auto-login":
            flags.append(token)
            continue
        key, equals, value = token.partition("=")
        if key not in ("--network", "--profile"):
            remaining.append(token)
            continue
        if not equals:
            value = next(it, "")
            if value.startswith("-"):
                raise invalid(f"{key} 缺少参数值。以连字符开头的别名请用 --profile=别名。")
        if key in scope and scope[key] != value:
            raise invalid(f"{key} 出现了不同的值，请只指定一个目标。")
        scope[key] = value
    return flags + [f"{key}={value}" for key, value in scope.items()] + remaining


def main(argv=None):
    tokens = list(sys.argv[1:] if argv is None else argv)
    structured = "--json" in tokens
    mock = "--mock" in tokens or os.environ.get("XJTU_MOCK") == "1"
    tokens = [token for token in tokens if token not in {"--json", "--mock"}]
    code = 0
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    args = None
    try:
        tokens = _scope_options(tokens)
        captured = io.StringIO()
        try:
            with redirect_stdout(captured):
                parser = build_parser()
                args = parser.parse_args(tokens)
        except SystemExit as finish:
            if finish.code != 0:
                raise
            data = captured.getvalue().rstrip()
        else:
            if args.auto_login:
                from .read_login import ReadLogin
                args.login_flow = ReadLogin(parser, args)
            if args.operation == "schema":
                from .command_schema import describe
                data = describe(parser, args.path)
                args.provider_name = "local"
            else:
                today = clock().date()
                if mock and os.environ.get("XJTU_MOCK_DATE"):
                    today = parse_date(os.environ["XJTU_MOCK_DATE"])
                data = dispatch(args, mock, today)
        reply = dict(ok=True, data=data, meta=dict(source="mock" if mock else "xjtutoolbox", fetched_at=clock().isoformat()))
        if receipt := actions.receipt(args, mock, data):
            reply["meta"]["action"] = receipt
        if args and args.operation == "fitness_scores" and data is None:
            reply["meta"]["message"] = f"{args.year} 学年体测成绩无记录。"
        for key in ("cache_age", "selected_term", "term_basis", "unmapped_courses", "unmapped_course_ids", "failed_courses", "failed_sources", "provider_name"):
            if hasattr(args, key):
                reply["meta"][key] = getattr(args,key)
        if getattr(args, "unmapped_courses", 0):
            reply["meta"]["next_step"] = "仅思源学堂部分课程学期未知。可按 unmapped_course_ids 用 xjtu lms assignments list --course-id 课程编号 补查，不加 --term。"
        if args and (args.operation in {"agenda", "today", "todo", "study_space", "courses", "assignments", "poll", "watch"}
                     or (args.operation == "auth_status" and args.all)):
            incomplete = any(reply["meta"].get(k) for k in ("failed_sources", "failed_courses", "unmapped_courses"))
            reply["meta"]["complete"] = not (incomplete or isinstance(data, dict) and data.get("errors"))
        if args and hasattr(args,"provider_name") and (not mock or args.operation == "schema"):
            reply["meta"]["source"]=args.provider_name
        if args and args.operation in ("jobs","lectures","fairs"):
            reply["meta"].update(page=args.page, scope="page")
        if args is not None and args.operation == "schedule":
            if args.changes_file:
                from .adjustments import conflicts
                reply["meta"]["conflicts"] = conflicts(data)
                reply["meta"]["user_adjustments"] = True
            reply["meta"].update(start_date=args.start.isoformat(), end_date=args.end.isoformat())
        if args is not None and args.operation == "classrooms":
            reply["meta"]["provider"] = args.source
            if not mock and args.source == "public" and not data:
                reply["meta"]["next_step"] = "公开排课文件未找到匹配项。本科生可保留日期、校区和节次，改用 --source jwxt 核实。"
            if hasattr(args, "exported"):
                reply["meta"]["export"] = args.exported
        if structured:
            # 版本随成功的业务结果带回。无需 Agent 单独启动 --version 进程。
            if (not mock and args and args.operation not in LOCAL and args.operation != "refresh"
                    and not receipt and reply["meta"].get("complete", True) and store.version_check_due()):
                reply["meta"]["cli_version"] = __version__
            try:
                rendered = json.dumps(reply, ensure_ascii=False, allow_nan=False)
            except (ValueError, TypeError):
                raise CampusError("UPSTREAM_FORMAT", "校园站点返回了无法表示为 JSON 的数据。", 4) from None
    except Exception as exc:
        if isinstance(exc, CampusError):
            err = card_login_error(args, exc) if args is not None and not mock else exc
        elif isinstance(exc, ImportError):
            err = CampusError("DEPENDENCY_MISSING", "真实模式需要安装依赖：python -m pip install \".[live]\"", 6)
        elif isinstance(exc, PermissionError):
            err = CampusError("STATE_ERROR", "当前进程无权访问所需的本地文件。请核对本机运行权限。", 6)
            err.guidance["reason"] = "PERMISSION_DENIED"
        elif isinstance(exc, sqlite3.Error) and getattr(exc, "sqlite_errorcode", None) in {
            sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_PERM
        }:
            err = CampusError("STATE_ERROR", "无法打开或写入本机会话库。请核对当前系统账号和目录权限。", 6)
            err.guidance["reason"] = "SESSION_ACCESS"
        elif isinstance(exc, (OSError, sqlite3.Error)):
            err = CampusError("STATE_ERROR", "无法访问本地会话或交互文件。", 6)
        elif isinstance(exc, EOFError):
            err = CampusError("CANCELLED", "输入已结束。", 130)
        elif isinstance(exc, OverflowError):
            err = invalid("日期超出支持范围。")
        else:
            err = CampusError("INTERNAL_ERROR", "命令执行失败，已省略可能含有隐私的底层错误详情。", 1)
        code = err.exit_code
        reply = dict(ok=False, error=err.as_dict())
    except KeyboardInterrupt:
        code = 130
        reply = dict(ok=False, error=dict(code="CANCELLED", message="操作已取消。"))
    if code:
        error = reply["error"]
        actions.normalize_error(args, error)
        if (not mock and args and args.operation == "classrooms" and args.source == "public"
                and error["code"] in {"DATA_UNAVAILABLE", "NETWORK_ERROR", "UPSTREAM_ERROR", "UPSTREAM_FORMAT"}):
            error["alternative_source"] = "jwxt"
        if (not mock and args and args.operation not in LOCAL | {"refresh"}
                and "auth_service" not in error):
            error.update(auth_guidance(args, error["code"]))
        if receipt := actions.receipt(args, mock, error=error["code"]):
            error["action"] = receipt
    if structured:
        print(json.dumps(reply, ensure_ascii=False) if code else rendered)
    elif code:
        print(reply["error"]["message"], file=sys.stderr)
        if receipt := reply["error"].get("action"):
            print(receipt["next_step"], receipt["verify_command"], file=sys.stderr)
    else:
        if getattr(args,"term_basis",None) == "calendar_estimate":
            print(f"当前学期按日期估算为 {args.selected_term}，可用 --term 指定。",file=sys.stderr)
        if getattr(args,"unmapped_courses",0):
            print(reply["meta"]["next_step"], file=sys.stderr)
        for event in reply["meta"].get("conflicts", []):
            print(f'课表冲突 {event["date"]} 第{event["start_section"]}–{event["end_section"]}节 '
                  + "、".join(event["courses"]), file=sys.stderr)
        if hasattr(args,"cache_age"):
            print(f"使用了 {args.cache_age} 秒前的缓存，可加 --refresh 重新查询。",file=sys.stderr)
        if args and args.operation in ("jobs","lectures","fairs"):
            print(f"官网第 {args.page} 页，可用 --page 查看其他页。",file=sys.stderr)
        if args and args.operation == "schema":
            from .command_schema import format_description
            print(format_description(data))
        elif args and args.operation == "download_progress":
            from .transfers import describe
            print(describe(data))
        else:
            if mock and reply["meta"].get("action"):
                print("【演示数据，未办理真实业务】")
            print(reply["meta"].get("message") or human(reply["data"]))
        if receipt := reply["meta"].get("action"):
            if receipt.get("preview_id"):
                print(f"账号别名 {receipt['profile']}  网络 {receipt['network']}  {receipt['impact']}")
                print(f"一次性预览编号 {receipt['preview_id']}（10 分钟有效）")
            if receipt.get("next_step") != data.get("instruction"):
                print(" ".join(filter(None, (receipt.get("evidence"), receipt["next_step"]))))
        for key in ("failed_courses", "failed_sources"):
            if reply["meta"].get(key):
                print("部分结果未取得", reply["meta"][key], file=sys.stderr)
    return code
