"""面向 Agent 的办理与通知子命令。"""
import re

from .core import CampusError, invalid, parse_date

NEWS = {"sources", "news", "changes", "subscribe", "unsubscribe", "subscriptions", "poll", "watch"}
DIRECT_WRITES = {"evaluate", "reserve", "cancel_seat", "set_campus", "venue_cancel"}
HANDOFFS = {"library_manage", "venue_book", "venue_pay", "recharge"}
WRITES_AND_HANDOFFS = DIRECT_WRITES | HANDOFFS | {"homework_submit"}
SERVICES = {"reserve", "cancel_seat", "library_manage", "layout", "campus", "set_campus", "evaluations", "preview", "evaluate", "venues", "slots",
            "orders", "venue_book", "venue_pay", "venue_cancel", "homework_submit"}


def wait_option(node):
    node.add_argument("--wait", type=int, metavar="秒", help="等待本人办理后复查学校记录，1–900 秒")


def register(sub, commands, top, schedule, library, card, lms, tasks):
    def consent(node, *, separate_preview=False):
        mode = node.add_mutually_exclusive_group()
        if not separate_preview:
            mode.add_argument("--preview", action="store_true", help="只读核对目标和影响，生成十分钟内有效的一次性预览编号")
        mode.add_argument("--confirm", action="store_true", help="本人已核对目标与内容，执行一次写入")
        node.add_argument("--preview-id", metavar="预览编号", help="与 --confirm 同用，绑定刚核对的预览")
    def visit(node):
        node.add_argument("--open", action="store_true", help="打开学校官方页面供本人办理")
    def pages(node):
        node.add_argument("--pages", type=int, default=1, help="读取最近几页通知，1–30")
    def source(node, default):
        node.add_argument("--source", default=default, metavar="栏目编号", help="teaching 为教务通知，courses 为课程安排，其他栏目见 notices sources")
        node.add_argument("--keyword", default="", metavar="标题关键词", help="仅匹配标题包含此词的通知")

    news = commands(sub(top, "notices", "查询、订阅及推送学校和学院通知"), "通知命令")
    sub(news, "sources", "列出学校部门和学院的公开通知栏目", "sources").add_argument("--keyword", default="", help="按名称或编号筛选栏目")
    for parent, name, label, op, channel in [(news, "list", "查询公开教学通知", "news", "teaching"),
                                              (schedule, "changes", "查询公开调停课及教学安排公告", "changes", "courses")]:
        node = sub(parent, name, label, op)
        pages(node)
        source(node, channel)
    node = sub(news, "subscribe", "保存一条通知订阅", "subscribe")
    source(node, "teaching")
    node.add_argument("--webhook-env", default="", metavar="环境变量名", help="可选，向该变量内的 HTTPS 地址推送公开通知")
    sub(news, "subscriptions", "列出本地订阅", "subscriptions")
    sub(news, "unsubscribe", "移除指定订阅", "unsubscribe").add_argument("id", type=int, metavar="订阅编号")
    pages(sub(news, "poll", "检查订阅，投递并返回新增通知", "poll"))
    node = sub(news, "watch", "在前台定期检查并投递，Ctrl+C 停止", "watch")
    pages(node)
    node.add_argument("--interval", type=int, default=300, help="检查间隔秒数，最短 30 秒")
    node.add_argument("--count", type=int, help="可选，达到此轮数退出")

    sub(library, "layout", "查询实时座位平面坐标和状态", "layout").add_argument("--area", required=True, metavar="区域码")
    sub(library, "campus", "查看账号当前的图书馆校区", "campus")
    node = sub(library, "set-campus", "修改本人的图书馆校区", "set_campus")
    node.add_argument("campus", choices=["east", "west", "inno"], help="兴庆 east、雁塔 west、创新港 inno")
    consent(node)
    visit(sub(library, "manage", "进入本人预约页，在馆时按学校显示的按钮签到、暂离或返回", "library_manage"))
    node = sub(library, "reserve", "申请预约座位并核对当前预约记录", "reserve")
    node.add_argument("--area", required=True, metavar="区域码", help="使用 library areas 返回的码")
    node.add_argument("--seat", required=True, metavar="座位号")
    node.add_argument("--swap", action="store_true", help="允许将已有预约换成目标座位")
    consent(node)
    node = sub(library, "cancel", "取消本人当前指定座位的预约", "cancel_seat")
    node.add_argument("--seat", required=True, metavar="当前座位号")
    consent(node)

    group = commands(sub(top, "evaluations", "本科 QMS 学生评教"), "评教命令")
    sub(group, "list", "列出本人的问卷、教师和状态", "evaluations")
    for name, op in [("preview", "preview"), ("submit", "evaluate")]:
        node = sub(group, name, "预览拟填答卷" if name == "preview" else "提交指定答卷", op)
        node.add_argument("id", metavar="问卷编号")
        node.add_argument("--percent", required=True, type=float,
                          help="本人评价比例，0 最低、100 最高。单选和矩阵默认分值越小越好，数字打分越大越好")
        node.add_argument("--comment", required=True, help="本人拟提交的评语")
        if name == "submit":
            consent(node, separate_preview=True)

    group = commands(sub(top, "venues", "体育场馆和订单"), "场馆命令")
    sub(group, "list", "查询场馆及编号", "venues")
    for name, op in [("slots", "slots"), ("book", "venue_book")]:
        node = sub(group, name, "查询可约时段" if name == "slots" else "进入学校场馆预订页", op)
        node.add_argument("--venue-id", type=int, required=True, help="场馆编号")
        if name == "slots":
            node.add_argument("--date", help="YYYY-MM-DD，默认今天")
        else:
            visit(node)
            wait_option(node)
    sub(group, "orders", "查询本人订单", "orders")
    node = sub(group, "pay", "打开指定待处理订单的学校支付页并可复核订单状态", "venue_pay")
    node.add_argument("id", metavar="订单编号")
    visit(node)
    wait_option(node)
    node = sub(group, "cancel", "取消指定场馆订单", "venue_cancel")
    node.add_argument("id", metavar="订单编号")
    consent(node)

    node = sub(card, "recharge", "查看学校充值流程，并可核对本人付款后的新增流水", "recharge")
    visit(node)
    wait_option(node)
    node.add_argument("--amount", metavar="元", help="等待核对的充值金额，如 20.00")
    node = sub(tasks, "submit", "在学校作业页面交付文件或取得办理入口", "homework_submit")
    node.add_argument("assignment_id", type=int, metavar="作业编号")
    method = node.add_mutually_exclusive_group()
    method.add_argument("--file", action="append", metavar="文件", help="通过浏览器提交本人文件，可重复；需要 browser 扩展")
    visit(method)
    consent(node)
    progress = sub(lms, "progress", "查看指定目标的下载进度，不联网、不读取账号", "download_progress")
    progress.add_argument("--output", required=True, metavar="原文件", help="与下载命令相同的输出路径")
    node = sub(lms, "archive", "将已发布的课件、作业附件和回放归档到 ZIP", "archive")
    selection = node.add_mutually_exclusive_group(required=True)
    selection.add_argument("--course-id", type=int, help="归档一门课程")
    selection.add_argument("--all", action="store_true", help="归档当前账号全部课程")
    node.add_argument("--output", metavar="新ZIP文件", help="实际归档时必填")
    node.add_argument("--dry-run", action="store_true", help="只查看元数据、权限及预计大小")
    node.add_argument("--materials-only", action="store_true", help="只归档资料活动")
    node.add_argument("--skip-video", action="store_true", help="略过课程回放和视频附件")
    node.add_argument("--max-bytes", type=int, help="资源总字节上限，跳过未知大小及超出预算的文件")
    node.add_argument("--resume", action="store_true", help="保留并校验已完成文件，成功后清理")
    download_options(node)


def download_options(node):
    node.add_argument("--read-timeout", type=int, default=60, metavar="秒",
                      help="读取目录或文件时连续无数据的超时秒数（1–600，默认 60），不限总时长")


def validate(args, today):
    op = args.operation
    if not 1 <= getattr(args, "read_timeout", 60) <= 600:
        raise invalid("--read-timeout 必须在 1–600 秒之间。")
    if op == "archive":
        if not args.dry_run and not args.output:
            raise invalid("归档需要 --output，预检可用 --dry-run。")
        if args.max_bytes is not None and args.max_bytes < 1:
            raise invalid("--max-bytes 必须为正整数。")
        if args.resume and args.dry_run:
            raise invalid("--dry-run 不使用 --resume。")
    if op == "homework_submit" and not args.file and (args.preview or args.preview_id is not None or args.confirm):
        raise invalid("作业预览和确认仅用于 --file 提交。页面办理请省略确认参数。")
    if op == "homework_submit" and args.file and args.confirm and not args.preview_id:
        raise CampusError("CONFIRMATION_REQUIRED", "请先预览作业文件，核对并确认后传入 --confirm 和本次 --preview-id。", 2)
    if op in DIRECT_WRITES or (op == "homework_submit" and args.file):
        if args.preview_id is not None and (not args.confirm or not re.fullmatch("[0-9a-f]{32}", args.preview_id)):
            raise invalid("请将预览返回的 --preview-id 与 --confirm 一起使用。")
        if not args.confirm and not getattr(args, "preview", False):
            hint = "evaluations preview" if op == "evaluate" else "--preview"
            raise CampusError("CONFIRMATION_REQUIRED", f"请先用 {hint} 核对，再由本人确认后加 --confirm 和 --preview-id 执行。", 2)
    if op in {"preview", "evaluate"} and (not 0 <= args.percent <= 100 or not args.comment.strip()):
        raise invalid("评分须在 0–100 之间，评语不能为空。")
    if op == "subscribe" and args.webhook_env and not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", args.webhook_env):
        raise invalid("请传入存放 Webhook 地址的环境变量名。")
    if getattr(args, "wait", None) is not None and not 1 <= args.wait <= 900:
        raise invalid("等待时间应为 1–900 秒。")
    if op == "recharge":
        from decimal import Decimal
        if args.amount and not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,2})?", args.amount):
            raise invalid("请输入精确到分的正数金额。")
        args.cents = int(Decimal(args.amount) * 100) if args.amount else None
        if args.cents == 0 or (args.wait and not args.cents):
            raise invalid("复核充值时请用 --amount 指定本人准备支付的正数金额。")
    if op == "slots":
        args.date = parse_date(args.date) if args.date else today


def portal(data, args, mock):
    if getattr(args, "open", False) and not mock:
        import webbrowser

        if not webbrowser.open(data["url"], new=2):
            raise CampusError("BROWSER_ERROR", "无法启动浏览器，省略 --open 可获取官网地址。", 6)
    return data


def recharge():
    return dict(status="requires_user_action", url="https://nic.xjtu.edu.cn/info/1681/8594.htm",
                instruction="进入移动交通大学的校园卡充值页面，核对本人卡号和金额后付款。用 card transactions 查看到账流水。")

