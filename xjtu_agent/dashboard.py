"""Read-only compositions. Keep successful sources when a different one fails."""

from collections import Counter, defaultdict
from datetime import timedelta, datetime, timezone
from types import SimpleNamespace

from . import __version__, discovery, store
from .session_state import HOSTS, auth_guidance
from .core import clock, CampusError, invalid, parse_date, CST
from .upstream.library.floors import CAMPUS_FLOORS

OPERATIONS = {"agenda", "today", "todo", "card_summary", "attendance_summary", "study_space", "doctor"}
CAMPUSES = {"兴庆校区": "east", "雁塔校区": "west", "创新港校区": "inno"}


def register(sub, top, card, library, attendance):
    doctor = sub(top, "doctor", "离线检查依赖、显示环境及本地登录状态", "doctor")
    doctor.add_argument("--browser", action="store_true", help="仅用虚构文件和离线表单检查作业上传组件，不读取会话")
    for op, label in [
        ("agenda", "统一日程与冲突"),
        ("today", "今日安排与近期截止"),
        ("todo", "作业待办与过期项目"),
    ]:
        node = sub(top, op, label, op)
        node.add_argument("--term", default="current", help="作业学期，默认 current")
        node.add_argument("--refresh", action="store_true", help="刷新作业缓存")
        if op == "agenda":
            period = node.add_mutually_exclusive_group()
            # Python 3.11 的 argparse 可能把显式传入的整数 7 当成未提供的默认值，跳过互斥检查。
            period.add_argument("--next", type=int, help="从今天算起的天数，默认 7 天")
            period.add_argument("--next-week", action="store_true", help="下个自然周，周一至周日")
            node.add_argument("--export-ics", help="保存到新的 ICS 文件")
            node.add_argument(
                "--include", choices=["lectures", "fairs"], action="append", help="加入公开活动，可重复"
            )
    sub(card, "summary", "按月汇总校园卡流水", "card_summary").add_argument("--month", help="YYYY-MM，默认本月")
    sub(attendance, "summary", "按课程汇总考勤", "attendance_summary").add_argument(
        "--term", default="current", help="学期码，默认 current"
    )
    sub(library, "availability", "当前校区各区域实时余座", "availability").add_argument(
        "--campus", choices=list(CAMPUS_FLOORS)
    )
    node = sub(top, "study-space", "连续节次空教室与图书馆当前余座", "study_space")
    node.add_argument("--campus", required=True, help="完整校区名称，如兴庆校区")
    node.add_argument("--building", help="仅查询指定楼栋")
    node.add_argument("--section", type=int, required=True, help="开始节次")
    node.add_argument("--end-section", type=int, help="结束节次")
    node.add_argument("--date", help="YYYY-MM-DD，默认今天")


def export(path, events):
    from hashlib import sha256
    from .exports import save_file

    def escape(value):
        return (
            str(value)
            .replace("\\", "\\\\")
            .replace("\r", "")
            .replace("\n", "\\n")
            .replace(",", "\\,")
            .replace(";", "\\;")
        )

    def fold(line):
        chunk = b""
        for char in line:
            if len(chunk) + len(char.encode()) > 75:
                yield chunk
                chunk = b" "
            chunk += char.encode()
        yield chunk

    def instant(day, t):
        dt = datetime.fromisoformat(day + "T" + t).replace(tzinfo=CST)
        return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//XJTU Agent//Campus//ZH"]
    now = clock().astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for event in events:
        uid = sha256(
            str([event.get(k) for k in ("source", "id", "title", "date", "start", "location")]).encode()
        ).hexdigest()
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid}@xjtu-agent",
                "DTSTAMP:" + now,
                "SUMMARY:" + escape(event["title"]),
                "DTSTART:" + instant(event["date"], event["start"]),
            ]
        )
        if event.get("end"):
            lines.append("DTEND:" + instant(event.get("end_date") or event["date"], event["end"]))
        if event.get("location"):
            lines.append("LOCATION:" + escape(event["location"]))
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return save_file(path, [b"\r\n".join(part for line in lines for part in fold(line)) + b"\r\n"])


def paged(call, op, start, end):
    records = []
    for page in range(1, 101):
        data = call(op, since=start, until=end, page=page, page_size=100)
        batch = data["records"] if op == "transactions" else data
        records.extend(batch)
        if op == "transactions":
            if len(records) == data["total"]:
                return records
        elif len(batch) < 100:
            return records
        if not batch:
            break
    raise CampusError("UPSTREAM_FORMAT", "分页结果不完整，请缩小时间范围。", 4)


def card_summary(args, today, call):
    import calendar

    first = parse_date((args.month or today.strftime("%Y-%m")) + "-01")
    last = min(today, first.replace(day=calendar.monthrange(first.year, first.month)[1]))
    if first > last:
        raise invalid("不能查询未来月份。")
    rows = paged(call, "transactions", first.isoformat(), last.isoformat())
    totals = Counter()
    merchants = Counter()
    for row in rows:
        amount, kind = row["amount_cents"], row["type_name"]
        if amount < 0:
            totals["spent"] -= amount
            merchants[row["merchant"]] -= amount
        elif any(s in kind for s in ("充值", "圈存")):
            totals["recharged"] += amount
        elif any(s in kind for s in ("退", "冲正")):
            totals["refund"] += amount
        else:
            totals["other"] += amount
    return dict(
        month=first.strftime("%Y-%m"),
        through=last.isoformat(),
        count=len(rows),
        spent_cents=totals["spent"],
        daily_cents=round(totals["spent"] / last.day),
        recharged_cents=totals["recharged"],
        refund_cents=totals["refund"],
        other_credit_cents=totals["other"],
        merchants=[dict(merchant=k, spent_cents=v) for k, v in merchants.most_common()],
    )


def attendance_summary(args, today, call):
    terms = call("terms")
    term = next(
        (
            t
            for t in terms
            if (
                t["start"] <= today.isoformat() <= t["end"]
                if args.term == "current"
                else t["term"] == args.term
            )
        ),
        None,
    )
    if not term:
        raise invalid("未找到该学期，请先查询 schedule terms。")
    lessons = call("schedule", period="term", term=term["term"], source="attendance", changes_file=None)
    rows = paged(call, "records", term["start"], term["end"])
    counts = defaultdict(Counter)
    for r in rows:
        matches = {
            l["course"]
            for l in lessons
            if l["date"] == r["date"] and l["start_section"] <= r["start_section"] <= l["end_section"]
        }
        course = r.get("course") or (matches.pop() if len(matches) == 1 else "未匹配课程")
        r["course"] = course
        counts[course][r["status"]] += 1
    return dict(term=term["term"], courses=[dict(course=k, **v) for k, v in counts.items()], records=rows)


def agenda(args, today, mock, call, attempt, errors):
    n = getattr(args, "next", 1)
    if n is None:
        n = 7
    if not 1 <= n <= 366:
        raise invalid("请指定 1–366 天。")
    start = today + timedelta(days=7 - today.weekday()) if getattr(args, "next_week", False) else today
    end = start + timedelta(days=n - 1)
    now = clock().isoformat() if not mock else today.isoformat() + "T12:00:00+08:00"
    tasks = attempt(
        "lms",
        lambda: call(
            "assignments",
            course_id=None,
            term=args.term,
            refresh=args.refresh,
            pending=False,
            overdue=False,
            partial=True,
        ),
    )
    buckets = dict(pending=[], overdue=[], undated=[], unknown=[])
    for t in tasks:
        if t["status"] == "submitted":
            continue
        key = (
            "unknown"
            if t["status"] != "pending"
            else "undated"
            if not t["due_at"]
            else "overdue"
            if t["due_at"] < now
            else "pending"
        )
        buckets[key].append(t)
    if args.operation == "todo":
        return dict(term=args.term, **buckets, errors=errors)
    events = []
    unknown = []
    sources = {
        "schedule": attempt(
            "schedule",
            lambda: call(
                "schedule", period="range", source="attendance", changes_file=None, first=start, last=end
            ),
        ),
        "exams": attempt("exams", lambda: call("exams", term=None)),
    }
    for feed in dict.fromkeys(getattr(args, "include", None) or []):
        sources[feed] = attempt(feed, lambda: discovery.query(feed, start, count=n, mock=mock))
    sources["lms"] = [
        dict(t, date=t["due_at"][:10], start=t["due_at"][11:16])
        for t in buckets["pending"] + buckets["overdue"]
    ]
    # 区分站点查询失败、时段内无记录，以及只有部分作业能确定学期。
    coverage = {}
    failed = {row["source"]: row["code"] for row in errors}
    for source, rows in sources.items():
        status = "ok"
        if source in failed:
            status = "partial" if failed[source] == "PARTIAL" else "error"
        elif source == "lms" and getattr(args, "unmapped_courses", 0):
            status = "partial"
        stats = coverage[source] = dict(status=status, in_range=0, outside_range=0, uncertain=0)
        if source == "lms":
            stats["uncertain"] = len(buckets["undated"]) + len(buckets["unknown"])
        for r in rows:
            item = dict(r, source=source, title=r.get("title") or r.get("course"))
            if r.get("date") and not start.isoformat() <= r["date"] <= end.isoformat():
                stats["outside_range"] += 1
                continue
            if not r.get("date") or not r.get("start"):
                unknown.append(item)
                stats["uncertain"] += 1
            else:
                stats["in_range"] += 1
                events.append(item)
    events.sort(key=lambda e: (e["date"], e["start"]))
    for i, event in enumerate(events):
        for previous in events[:i]:
            if (
                (previous["date"], previous["start"]) == (event["date"], event["start"])
                or previous.get("end")
                and (previous.get("end_date") or previous["date"], previous["end"])
                > (
                    event["date"],
                    event["start"],
                )
            ):
                previous["conflict"] = event["conflict"] = True
    result = dict(
        start_date=start.isoformat(),
        end_date=end.isoformat(),
        coverage=coverage,
        term=args.term,
        events=events,
        uncertain=unknown + buckets["undated"] + buckets["unknown"],
        errors=errors,
    )
    if args.operation == "today":
        result["next_event"] = next((e for e in events if e["start"] >= now[11:16]), None)
        result["due_soon"] = [
            t for t in buckets["pending"] if t["due_at"][:10] <= (today + timedelta(days=2)).isoformat()
        ]
    if getattr(args, "export_ics", None):
        result["export"] = export(args.export_ics, events)
    return result


def site_status(record, args, mock):
    """Read local metadata only. A saved ticket is not proof of current validity."""
    rows = []
    errors = {}
    readable = False
    for net in ([args.network] if args.network else ["direct", "webvpn"]):
        data = {}
        if mock and net == "direct":
            data = {"sites": list(HOSTS)}
        elif not mock and net in record.get("networks", []):
            try:
                saved = store.read(profile=record["profile"], network=net)
            except store.SessionRecordError as exc:
                errors[net] = exc
            else:
                if saved:
                    readable = True
                    data = saved[2]
        # 网关是 WebVPN 的独立会话，不属于业务站点的 Cookie 域表。
        for site in (("gateway", *HOSTS) if net == "webvpn" else HOSTS):
            if net == "webvpn" and site in ("card", "fitness", "venue"):
                continue
            state = "blocked" if site in data.get("blocked", []) else (
                "saved" if site in data.get("sites", []) else "absent"
            )
            rows.append(dict(service=site, network=net, session="invalid" if net in errors else state,
                             checked=data.get("checked", {}).get(site), verified=None))
    if errors:
        if not readable:
            raise next(iter(errors.values()))
        args.failed_sources = [dict(source=net, code=exc.code) for net, exc in errors.items()]
    return rows


def run(args, mock, today, dispatch):
    op = args.operation
    if op == "doctor" and getattr(args, "browser", False):
        from .submission import check_browser
        return check_browser()
    errors = []
    if not mock and not args.profile:
        args.profile = (store.account() or {}).get("profile")

    def call(operation, **kwargs):
        sub = SimpleNamespace(operation=operation, profile=args.profile, network=args.network,
                              login_flow=getattr(args, "login_flow", None), **kwargs)
        try:
            result = dispatch(sub, mock, today)
        except CampusError as exc:
            if not mock:
                exc.guidance.update(auth_guidance(sub, exc.code))
            raise
        for key in ("cache_age", "selected_term", "term_basis", "unmapped_courses", "unmapped_course_ids", "failed_courses"):
            if hasattr(sub, key):
                setattr(args, key, getattr(sub, key))
        if getattr(sub, "failed_courses", None):
            errors.append(dict(source="lms", code="PARTIAL", courses=sub.failed_courses))
        return result

    def attempt(source, fn):
        try:
            return fn()
        except CampusError as exc:
            if exc.exit_code in (2, 130):
                raise
            errors.append(dict(source=source, **exc.as_dict()))
            return []

    if op == "doctor":
        import importlib.util
        import platform
        from .qr_popup import diagnose

        display = "mock" if mock else diagnose()
        status = call("auth_status", check=False)
        status.pop("profile", None)
        return dict(
            version=__version__,
            python=platform.python_version(),
            dependencies={
                m: bool(importlib.util.find_spec(m))
                for m in ("requests", "lxml", "Crypto", "fake_useragent", "keyring", "tkinter")
            },
            display=display,
            auth=status,
        )
    if op == "card_summary":
        return card_summary(args, today, call)
    if op == "attendance_summary":
        return attendance_summary(args, today, call)
    if op == "study_space":

        def rooms(source):
            return call(
                "classrooms",
                source=source,
                campus=args.campus,
                building=args.building,
                date=args.date,
                section=args.section,
                end_section=args.end_section,
                export_svg=None,
            )

        items = attempt("jwxt", lambda: rooms("jwxt"))
        provider = "jwxt"
        if errors:
            items = attempt("public", lambda: rooms("public"))
            provider = "public"
        seats = (
            attempt("library", lambda: call("availability", campus=CAMPUSES[args.campus]))
            if args.campus in CAMPUSES
            else []
        )
        return dict(
            provider=provider,
            rooms=sorted(items, key=lambda r: -(r["capacity"] or 0)),
            live_seats=seats,
            checked_at=clock().isoformat(),
            errors=errors,
        )
    return agenda(args, today, mock, call, attempt, errors)
