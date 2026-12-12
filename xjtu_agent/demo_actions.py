"""演示业务与真实账号数据库分别保存。只在修改演示记录时创建文件。"""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from . import actions, store
from .core import invalid


def state(key, default, *, update=None, profile=None):
    db_path = store.directory() / "demo-actions.sqlite3"
    if update is None and not db_path.exists():
        return default
    db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS records (profile TEXT,key TEXT,value TEXT,PRIMARY KEY(profile,key))")
        identity = (profile or "demo", key)
        row = db.execute("SELECT value FROM records WHERE profile=? AND key=?", identity).fetchone()
        value = json.loads(row[0]) if row else default
        if update:
            value = update(value)
            db.execute("INSERT OR REPLACE INTO records VALUES (?,?,?)", (*identity, json.dumps(value)))
        return value


DEFAULT_BOOKING = dict(seat_id="A02", area="演示阅览区", status="已预约")


def change_seat(args):
    booking = state("booking", DEFAULT_BOOKING, profile=args.profile)
    if args.operation == "cancel_seat":
        if not booking or booking["seat_id"] != args.seat:
            raise invalid("当前预约与指定座位不符。")
        target = booking
    else:
        if booking and not args.swap:
            raise invalid("已有座位预约，如需换座请使用 --swap。")
        if args.area != "demo-east" or args.seat not in {"A01", "A02"}:
            raise invalid("演示座位不存在。")
        target = dict(campus=state("campus", "east", profile=args.profile), area=args.area,
                      area_name="演示阅览区", seat_id=args.seat, swap=args.swap, current=booking)
    if preview := actions.review(args, target):
        return preview

    def change(current):
        if current != booking:
            raise invalid("当前预约已变化，请重新核对。")
        if args.operation == "cancel_seat":
            return None
        return dict(seat_id=args.seat, area="演示阅览区", status="已预约")
    result = state("booking", DEFAULT_BOOKING, update=change, profile=args.profile)
    return result or dict(seat_id=args.seat, status="cancelled")


def run(api, args):
    op = args.operation
    if op in {"campus", "set_campus"}:
        if op == "set_campus":
            current = state("campus", "east", profile=args.profile)
            if preview := actions.review(args, dict(current=current, campus=args.campus)):
                return preview
        target = (lambda _: args.campus) if op == "set_campus" else None
        return dict(campus=state("campus", "east", update=target, profile=args.profile))
    if op == "layout":
        if args.area != "demo-east":
            return []
        current = api.booking(args)
        rows = []
        for index, seat in enumerate(("A01", "A02")):
            booked = current and current["seat_id"] == seat
            rows.append(dict(seat_id=seat, left=index * 25, top=0, width=20, height=20,
                             state=1 if booked else 2, available=not booked))
        return rows
    if op == "library_manage":
        return dict(status="requires_user_action", url="https://example.invalid/library", instruction="演示馆内办理入口。")
    if op == "reserve" or op == "cancel_seat":
        return change_seat(args)
    if op in {"evaluations", "evaluate", "preview"}:
        def submit(current):
            if current == "submitted":
                raise invalid("该问卷已提交。")
            return "submitted"
        status = state("evaluation", "draft", profile=args.profile)
        base = dict(id="demo-1", course="高等数学", teacher="示例教师")
        if op == "evaluations":
            return [dict(**base, title="课程评教", status=status, deadline=None)]
        if args.id != "demo-1" or status != "draft":
            raise invalid("问卷不在待评列表。")
        score = dict(question_id="score", question_type="SCORING", answer=[], score=args.percent, star=None, input_answers=[])
        comment = dict(question_id="comment", question_type="SHORT_ANSWER", answer=args.comment, score=None,
                       star=None, input_answers=[], preset_replies=[])
        data = dict(**base, percent=args.percent, comment=args.comment,
                    review=[dict(question="教学评分", score=args.percent),
                            dict(question="课堂建议", score=None, comment=args.comment)],
                    answers=[dict(survey_id="example", answers=[score, comment])],
                    status="preview")
        if preview := actions.review(args, data):
            return preview
        data["status"] = state("evaluation", "draft", update=submit, profile=args.profile)
        return data
    if op == "venues":
        return [dict(id=1, name="演示体育馆", address="兴庆校区")]
    if op in {"slots", "venue_book"} and args.venue_id != 1:
        raise invalid("演示数据中没有该场馆。")
    if op == "slots":
        return [dict(area_id=1, stock_id=101, area="羽毛球1号场", date=args.date.isoformat(), time="09:00–10:00",
                     price=10.0, available=True)]
    if op == "venue_book":
        if args.wait:
            new_orders = state("new-orders", {}, update=lambda current: {
                **current, f"demo-book-{len(current) + 1}": "预订成功"}, profile=args.profile)
            order_id = next(reversed(new_orders))
            return dict(status="order_found", venue_id=1, url="https://example.invalid/venue",
                        order=dict(id=order_id, status="预订成功", price=10.0), instruction="演示模式返回模拟订单。")
        return dict(status="requires_user_action", venue_id=1, url="https://example.invalid/venue",
                    instruction="演示模式展示官方预约步骤。")
    if op == "venue_pay":
        if args.id != "demo-pending" or state("pending-order", "预订中", profile=args.profile) != "预订中":
            raise invalid("只有本人处于预订中的订单可进入付款流程。")
        row = dict(id=args.id, price=10.0, status="requires_user_action", url="https://example.invalid/pay",
                   instruction="演示校园支付入口。")
        if args.wait:
            status = state("pending-order", "预订中", update=lambda _: "预订成功", profile=args.profile)
            row.update(status="order_updated", order=dict(id=args.id, status=status))
        return row
    if op in {"orders", "venue_cancel"}:
        orders = {"demo-order": ("order", "预订成功"), "demo-pending": ("pending-order", "预订中")}
        extra = state("new-orders", {}, profile=args.profile)
        if op == "venue_cancel" and args.id not in orders and args.id not in extra:
            raise invalid("没有该演示订单。")
        statuses = {id_: state(key, default, profile=args.profile) for id_, (key, default) in orders.items()}
        statuses.update(extra)
        rows = [dict(id=id_, venue="演示体育馆", created_at=str(api.today), price=10.0, details=[],
                     status=status) for id_, status in statuses.items()]
        if op == "orders":
            return rows
        if preview := actions.review(args, next(row for row in rows if row["id"] == args.id)):
            return preview
        if args.id in extra:
            state("new-orders", {}, update=lambda current: {**current, args.id: "预订取消"}, profile=args.profile)
        else:
            state(*orders[args.id], update=lambda _: "预订取消", profile=args.profile)
        return dict(id=args.id, status="cancelled")
    if op == "homework_submit":
        task = api.assignment(args)
        if args.file:
            if task["status"] != "pending" or any(not Path(p).is_file() for p in args.file):
                raise invalid("请核对作业状态和待交文件。")
            if preview := actions.review(args, dict(id=task["id"], title=task["title"], due_at=task["due_at"])):
                return preview
            def submit(current):
                if current != "pending":
                    raise invalid("该作业已交付。")
                return "submitted"
            state(f"assignment-{task['id']}", "pending", update=submit, profile=args.profile)
        return dict(id=task["id"], title=task["title"], url="https://example.invalid/homework",
                    status="submitted" if args.file else "requires_user_action", instruction="演示数据仅保存在本地。")
    raise ValueError(op)

