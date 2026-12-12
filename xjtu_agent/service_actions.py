"""已核实的校园业务与需要本人在官方页面完成的步骤。"""
from collections import Counter
from datetime import timedelta
from functools import partial
import sys
import time
from urllib.parse import urlencode

from . import action_cli, actions
from .core import CampusError, clock, invalid
from .upstream.card.campus_card import CampusCard
from .upstream.library.seats import BASE_URL as LIBRARY_URL, Library, cancel_seat, reserve_seat
from .upstream.lms.lms import LMSUtil
from .upstream.qms import QMSAutoJudge
from .upstream.venue import VenueAPIError, VenueUtil


class ServiceActions:
    def layout(self, args):
        return Library(self.session).layout(args.area)

    def campus(self, args):
        return Library(self.session).campus()

    def set_campus(self, args):
        return Library(self.session).campus(args.campus, before_write=partial(actions.review, args))

    def library_manage(self, args):
        url = LIBRARY_URL + "/my/"
        if self.session.network == "webvpn":
            from .auth import vpn_url
            url = vpn_url(url)
        return dict(status="requires_user_action", url=url, instruction="到馆后进入本人预约，按页面提供的签到、暂离或返回按钮办理。")

    def reserve(self, args):
        return reserve_seat(Library(self.session), args.area, args.seat, args.swap,
                            before_write=partial(actions.review, args))

    def cancel_seat(self, args):
        return cancel_seat(Library(self.session), args.seat, before_write=partial(actions.review, args))

    def _questionnaires(self):
        if self.graduate:
            raise CampusError("UNSUPPORTED", "此命令面向本科评教。", 5)
        judge = QMSAutoJudge(self.session)
        pending, done = judge.get_questionnaires()
        return judge, pending + done

    def evaluations(self, args):
        _, rows = self._questionnaires()
        return [dict(id=q.response_id, title=q.plan_title, course=q.course_name, teacher=q.BPJS,
                     status="submitted" if q.finished else "draft", deadline=str(q.deadline) if q.deadline else None)
                for q in rows]

    def evaluate(self, args):
        judge, rows = self._questionnaires()
        q = next((q for q in rows if q.response_id == args.id), None)
        if not q or q.finished:
            raise invalid("该问卷不在本人的待评列表。")
        detail = judge._get_response_detail(q)
        review = []
        answers = judge.build_more_survey_answers(detail, args.percent, args.comment, review=review)
        data = dict(id=q.response_id, course=q.course_name, teacher=q.BPJS, percent=args.percent,
                    comment=args.comment, answers=answers, review=review, status="preview")
        if preview := actions.review(args, data, detail):
            return preview
        judge.submit_prepared(q, detail, answers)
        args.waiting_for_record = True
        _, finished = judge.get_questionnaires()
        if not any(item.response_id == q.response_id for item in finished):
            raise CampusError("ACTION_UNVERIFIED", "已发送评教，学校尚未显示已完成，请先查 evaluations list。", 4)
        data["status"] = "submitted"
        return data

    preview = evaluate

    def venues(self, args):
        return [dict(id=v.id, name=v.name, address=v.address) for v in VenueUtil(self.session).get_venues()]

    def slots(self, args):
        return [dict(area_id=s.area_id, stock_id=s.stock_id, area=s.area_name, date=s.date,
                     time=s.time_slot, price=s.price, available=s.is_available)
                for s in VenueUtil(self.session).get_available_slots(args.venue_id, args.date.isoformat())]

    def orders(self, args):
        return [self._order(o) for o in VenueUtil(self.session).get_orders()]

    @staticmethod
    def _order(o):
        return dict(id=o.orderid, venue=o.venue_name, created_at=o.createdate, status=o.status_text,
                    price=o.price, details=[dict(date=d.date, area=d.area_name, time=d.time_slot) for d in o.details])

    def venue_book(self, args):
        if not any(v["id"] == args.venue_id for v in self.venues(args)):
            raise invalid("场馆不在学校返回的列表中。")
        result = dict(status="requires_user_action", venue_id=args.venue_id,
                    url=f"{VenueUtil.BASE_URL}/web/product/show.html?id={args.venue_id}",
                    instruction="在场馆页面选择时段、完成校方滑块验证并确认订单，随后用 venues orders 核对。")

        if not args.wait:
            return result
        api = VenueUtil(self.session)
        def matching():
            return {o.orderid: o for o in api.get_orders() if o.status in (0, 1) and
                    any(d.service_id == str(args.venue_id) for d in o.details)}
        before = matching()
        def lookup():
            for order_id, order in matching().items():
                if order_id not in before:
                    return dict(id=order_id, status=order.status_text, price=order.price)
        result["order"] = await_record(args, result, lookup)
        result.update(status="order_found", instruction="已查到该场馆的新订单，请按订单状态核对付款。")
        return result

    def recharge(self, args):
        result = action_cli.recharge()
        api = CampusCard(self.session)
        day = clock().date()
        def matching():
            _, rows = api.get_transactions(day - timedelta(days=1), clock().date(), page=1, page_size=100)
            return Counter((r.time, r.amount_cents, r.balance_cents, r.type_name) for r in rows
                           if r.amount_cents == args.cents and any(w in r.type_name for w in ("充值", "圈存")))
        before = matching()
        def lookup():
            recent = matching() - before
            if recent:
                timestamp, amount, balance, kind = next(iter(recent))
                return dict(time=timestamp, amount_cents=amount, balance_cents=balance, type_name=kind)
        result["transaction"] = await_record(args, result, lookup)
        result.update(status="matching_transaction_found", instruction="已查到与目标金额匹配的新充值流水。")
        return result

    def venue_cancel(self, args):
        api = VenueUtil(self.session)
        order = next((o for o in api.get_orders() if o.orderid == args.id), None)
        if order is None:
            raise invalid("未找到本人的这笔订单。")
        if preview := actions.review(args, self._order(order), order.status):
            return preview
        if order.status != 2:
            try:
                api.cancel_order(order.orderid)
                args.waiting_for_record = True
                cancelled = any(o.orderid == args.id and o.status == 2 for o in api.get_orders())
            except VenueAPIError:
                raise CampusError("ACTION_UNVERIFIED", "取消请求发出后场馆系统返回提示页，请先查 venues orders，勿重复取消。", 4) from None
            if not cancelled:
                raise CampusError("ACTION_UNVERIFIED", "学校尚未确认取消，请先查 venues orders。", 4)
        return dict(id=args.id, status="cancelled")

    def venue_pay(self, args):
        api = VenueUtil(self.session)
        def own_order():
            return next((o for o in api.get_orders() if o.orderid == args.id), None)
        order = own_order()
        if order is None or order.status != 0:
            raise invalid("只有本人处于预订中的订单可进入付款流程。")
        url = f"{VenueUtil.PAY_BASE_URL}/pay/show.html?" + urlencode({"id": order.orderid})
        result = dict(id=order.orderid, price=order.price, status="requires_user_action", url=url,
                      instruction="在校方支付页面核对订单与金额，由本人确认付款。")
        if args.wait:
            def changed():
                latest = own_order()
                if latest is not None and latest.status != 0:
                    return dict(id=latest.orderid, status=latest.status_text)
            result["order"] = await_record(args, result, changed)
            result.update(status="order_updated", instruction="学校订单状态已更新，支付凭证请在付款渠道核对。")
        return result

    def homework_submit(self, args):
        detail = LMSUtil(self.session).get_homework_detail(args.assignment_id)
        if detail.get("published") is not True or int(detail["id"]) != args.assignment_id:
            raise invalid("作业未发布或编号不匹配。")
        course = int(detail["course_id"])
        url = f"{LMSUtil.BASE_URL}/course/{course}/learning-activity#/{args.assignment_id}"
        if self.session.network == "webvpn":
            from .auth import vpn_url
            url = vpn_url(url)
        row = dict(id=args.assignment_id, title=detail["title"], url=url, status="requires_user_action",
                   instruction="在作业页面选择“提交作业”，核对文件并保存。用 lms assignments show 核对学校记录。")
        if args.file:
            from .submission import submit_files
            task = self.assignment(args)
            if task["id"] != args.assignment_id or task["title"] != detail["title"] or task["status"] != "pending":
                raise invalid("该作业状态并非明确未提交，请在学校页面核对已有记录。")
            target = dict(id=args.assignment_id, course_id=course, title=task["title"], due_at=task["due_at"])
            if preview := actions.review(args, target, detail.get("updated_at")):
                return preview
            submit_files(self.session, args, url, detail["title"])
            args.waiting_for_record = True
            receipt = self.assignment(args)
            if receipt["id"] != args.assignment_id or receipt["title"] != task["title"] or receipt["status"] != "submitted":
                raise CampusError("ACTION_UNVERIFIED", "已在页面交付，学校记录尚未确认，请查看作业详情。", 4)
            row.update(status="submitted", instruction="学校已返回已提交状态。")
        return row



def await_record(args, result, lookup):
    action_cli.portal(result, args, False)
    args.waiting_for_record = True
    print(f'{result["instruction"]} {result["url"]}', file=sys.stderr, flush=True)
    deadline = time.monotonic() + args.wait
    while True:
        found = lookup()
        if found is not None:
            return found
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CampusError("ACTION_UNVERIFIED", "等待期内未查到匹配的新记录，请在学校系统核对办理结果。", 4)
        time.sleep(min(5, remaining))
