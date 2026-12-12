# Adapted from XJTUToolBox, 2026-12-12. See THIRD_PARTY.md (GPL-3.0).
from __future__ import annotations
import json
import re
from html import unescape
from ...core import CampusError, invalid
from typing import Any
from urllib.parse import quote, urljoin
from lxml import html as lxml_html
from lxml.etree import ParserError
from dataclasses import dataclass
import requests
from .floors import CAMPUS_FLOORS
from .feedback import NOTICES, notice
from ..auth.vpn import getVPNUrl

BASE_URL = "http://rg.lib.xjtu.edu.cn:8086"
# 学校 /my/ 空列表页使用“入馆申请”，其他页面也有“预约”措辞。
NO_BOOKING_TOKENS = ("暂无入馆申请", "暂无预约", "没有预约", "无预约")


def _page_text(tree):
    text = tree.xpath("//body//text()[not(ancestor::script or ancestor::style "
                      "or ancestor::template or ancestor::*[@hidden])]")
    return re.sub(r"\s+", "", "".join(text))


@dataclass
class SeatInfo:
    seat_id: str
    available: bool


@dataclass
class AreaStats:
    available: int
    total: int


class Library:
    """图书馆座位系统客户端。session 需为已登录的共享会话（登录态由调用方保证）。"""

    def __init__(self, session: requests.Session):
        self.session = session
        self.area_stats: dict[str, AreaStats] = {}

    # ---- 请求封装 ----

    def _get(self, url: str, ajax: bool = False, timeout: int = 15, *, allow_redirects=True) -> requests.Response:
        headers = {}
        if ajax:
            headers = {
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json, text/javascript, */*; q=0.01",
            }
        return self.session.get(url, headers=headers, timeout=timeout, allow_redirects=allow_redirects)

    def _parse_json(self, body: str) -> dict[str, Any]:
        if not (body.lstrip().startswith("{") or body.lstrip().startswith("[")):
            raise ValueError("图书馆接口返回异常（非 JSON 响应）")
        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            raise ValueError("图书馆接口返回了无法解析的数据") from exc

    @staticmethod
    def _parse_scount(scount: Any) -> dict[str, AreaStats]:
        """scount: {区域码: [总数, 空闲]} → 统计；字段缺失/类型不符则跳过（UI 不显示统计即可）。"""
        result: dict[str, AreaStats] = {}
        for key, value in (scount or {}).items():
            if not key or not isinstance(value, list) or len(value) < 2:
                continue
            try:
                result[key] = AreaStats(available=int(value[1]), total=int(value[0]))
            except (TypeError, ValueError):
                continue
        return result

    # ---- 动作一：查询座位状态 ----

    def get_seats(self, area_code: str) -> tuple[list[SeatInfo], dict[str, AreaStats]]:
        response = self._get(f"{BASE_URL}/qseat?sp={quote(area_code, safe='')}", ajax=True)
        payload = self._parse_json(response.text)
        if not isinstance(payload.get("seat"), dict):
            raise ValueError("座位列表格式异常")
        stats = self._parse_scount(payload.get("scount"))
        if stats:
            self.area_stats = stats
        seats = [
            SeatInfo(seat_id=seat_id, available=int(status) == 0)
            for seat_id, status in (payload.get("seat") or {}).items()
        ]
        seats.sort(key=lambda item: (item.seat_id[:1], item.seat_id))
        return seats, self.area_stats

    def get_area_names(self, floor_code: str) -> dict[str, str]:
        """楼层区域码 → 中文名（来源：qspace 的 sp 字段，跟随账号当前校区）。

        与前端列表查询（yCheck → /qspace?floor=）同源；一次请求拿整层区域名。
        """
        response = self._get(f"{BASE_URL}/qspace?lang=zh&floor={quote(floor_code, safe='')}", ajax=True)
        payload = self._parse_json(response.text)
        if not isinstance(payload.get("sp"), dict):
            raise ValueError("楼层区域格式异常")
        return {key: name for key, name in payload["sp"].items() if key}

    def get_my_booking(self, *, feedback=None) -> dict | None:
        response = self._get(f"{BASE_URL}/my/", timeout=12, allow_redirects=feedback is None)
        if feedback is not None:
            if response.is_redirect:
                raise CampusError("BOOKING_REDIRECT", "预约记录页发生跳转，未能核实当前预约。", 4)
            feedback.add(response, "booking_page")
        return self._booking_from_html(_body(response))

    def layout(self, area):
        payload = self._parse_json(self._get(f"{BASE_URL}/qseatuist?sp={quote(area, safe='')}", ajax=True).text)
        rows = []
        for key, value in payload.items():
            if not key or key in ("cancel", "spacecancel") or not isinstance(value, list) or len(value) < 5:
                continue
            left, top, width, height = map(float, value[:4])
            rows.append(dict(seat_id=key, left=left, top=top, width=width, height=height,
                             state=int(value[4]), available=int(value[4]) == 2))
        return rows

    def campus(self, target=None, *, before_write=None):
        url = BASE_URL + "/modify"
        tree = lxml_html.fromstring(self._get(url).text)
        options = tree.xpath("//select[@id='rplace']/option[@selected]/@value")
        if len(options) != 1 or options[0] not in CAMPUS_FLOORS:
            raise CampusError("UPSTREAM_FORMAT", "无法识别图书馆当前校区。", 4)
        if target is None:
            return dict(campus=options[0])
        if target == options[0]:
            if before_write and (preview := before_write(dict(current=options[0], campus=target))):
                return preview
            return dict(campus=options[0])
        data = dict(rplace=target, subit="确认")
        for key, xpath in (("csrf_token", "//input[@name='csrf_token']/@value"),
                           ("email", "//input[@id='email']/@value"), ("tel", "//input[@id='tel']/@value")):
            values = tree.xpath(xpath)
            if len(values) != 1:
                raise CampusError("UPSTREAM_FORMAT", "学校校区设置表单与预期不符。", 4)
            data[key] = values[0]
        if before_write and (preview := before_write(dict(current=options[0], campus=target))):
            return preview
        self.session.post(url, data=data, timeout=20, allow_redirects=False).raise_for_status()
        try:
            updated = self.campus()
        except (CampusError, requests.RequestException, ParserError, ValueError):
            raise CampusError("ACTION_UNVERIFIED", "未能核实修改后的校区，请先查询 library campus。", 4) from None
        if updated["campus"] != target:
            raise CampusError("ACTION_UNVERIFIED", "学校尚未显示目标校区，请先查询 library campus。", 4)
        return updated

    # ---- 预约页解析 ----

    def _booking_from_html(self, html: str, url: str = "") -> dict | None:
        booking, _ = self._parse_booking_page(html)
        return booking

    @staticmethod
    def _parse_booking_page(html: str):
        """只有明确的空状态或仅有历史卡片时才返回 None，避免误判预约或取消结果。"""
        tree = lxml_html.document_fromstring(html.strip() or "<html/>")
        for node in tree.xpath("//template | //body//*[@hidden]"):
            node.drop_tree()
        cards = tree.find_class("well")
        if not cards:
            visible = _page_text(tree)
            if tree.find_class("notwell") or any(token in visible for token in NO_BOOKING_TOKENS):
                return None, tree
            raise CampusError("UPSTREAM_FORMAT", "图书馆未返回可识别的预约状态。", 4)
        if len(cards) != 1:
            raise CampusError("UPSTREAM_FORMAT", "图书馆返回多张当前预约卡片，请在校方页面核对。", 4)
        card = cards[0]
        hrs = card.xpath(".//hr")
        # 第一个 hr 后是“区域名&nbsp;座位号”，数字座位号须保留前导零。
        tail = (hrs[0].tail or "").strip() if hrs else ""
        area, _, seat = tail.rpartition("\xa0")
        if not area.strip() or not seat.strip():
            raise CampusError("UPSTREAM_FORMAT", "当前预约卡片缺少区域或座位号，请在校方页面核对。", 4)
        status_nodes = card.xpath(
            ".//div[contains(@class, 'cta-button')]//h3[not(@class)]")
        status_text = status_nodes[0].text_content().strip() if status_nodes else ""
        return dict(seat_id=seat.strip(), area=area.strip(), status=status_text), tree


CONFIRM_RE = re.compile(r"showConfirmModal\('[^']*', '(\w+)', '(\d+)'\)")


def _body(response):
    if response.encoding and response.encoding.lower() == "iso-8859-1" and response.content:
        try:
            return response.content.decode("utf-8")
        except UnicodeDecodeError:
            pass
    return response.text


class _Feedback:
    """Collect only recognized reason codes. A page can consume a one-time notice."""
    def __init__(self):
        self.reason = self.source = None

    def add(self, response, source):
        if self.reason is None:
            code = notice(_body(response), booking_page=source == "booking_page")
            if code:
                self.reason, self.source = code, source


def _read_destination(response):
    # Never follow a supplied URL. Only the fixed, query-free seat selection page
    # may be read before /my/. The same paths with query parameters can write.
    if response.status_code not in (301, 302, 303, 307, 308):
        return None
    location = response.headers.get("Location")
    if not location or response.status_code in (307, 308):
        return "unknown"
    target = urljoin(response.url, location)
    for path in ("/seat/", "/my/"):
        landing = BASE_URL + path
        if target in (landing, getVPNUrl(landing)):
            return path
    return "unknown"


_REQUEST_ERRORS = (CampusError, requests.RequestException, ParserError, ValueError)


def _issue(exc):
    if isinstance(exc, requests.Timeout):
        return "TIMEOUT"
    if isinstance(exc, requests.HTTPError):
        return "HTTP_ERROR"
    if isinstance(exc, requests.RequestException):
        return "NETWORK_ERROR"
    if isinstance(exc, CampusError) and exc.code in {"AUTH_EXPIRED", "ACCESS_DENIED", "BOOKING_REDIRECT"}:
        return exc.code
    return "UNRECOGNIZED_PAGE"


def _reserve_and_check(api, url, current, area, seat):
    feedback = _Feedback()
    submit_issue = verification_issue = None
    stage = "submission"
    try:
        response = api._get(url, allow_redirects=False)
        response.raise_for_status()
        feedback.add(response, stage)
        destination = _read_destination(response)
        if destination == "unknown":
            submit_issue = "UNEXPECTED_REDIRECT"
        elif not feedback.reason and destination == "/seat/":
            stage = "result_page"
            landing = api._get(BASE_URL + "/seat/", allow_redirects=False)
            landing.raise_for_status()
            feedback.add(landing, stage)
            if landing.is_redirect:
                submit_issue = "UNEXPECTED_REDIRECT"
    except _REQUEST_ERRORS as exc:
        submit_issue = _issue(exc)
        if isinstance(exc, requests.HTTPError) and exc.response is not None:
            feedback.add(exc.response, stage)

    # Even a lost submission response can be reconciled by a single read.
    try:
        result = api.get_my_booking(feedback=feedback)
    except _REQUEST_ERRORS as exc:
        verification_issue = _issue(exc)
        check = "unavailable"
    else:
        if result and result["seat_id"] == seat and result.get("area") == area:
            return result
        if result is None:
            check = "empty"
        elif current and all(result.get(key) == current.get(key) for key in ("area", "seat_id")):
            check = "unchanged"
        else:
            check = "different"

    evidence = {
        "empty": "复查时没有查到当前预约。",
        "unchanged": "复查时仍是原座位，未确认换座成功。",
        "different": "复查到的区域或座位号与目标不符。",
        "unavailable": "未能读取或识别当前预约记录。",
    }[check]
    if feedback.reason:
        reason, source = feedback.reason, feedback.source
        message = NOTICES[reason] + evidence
    elif verification_issue:
        reason, source = "VERIFICATION_" + verification_issue, "verification"
        message = {
            "TIMEOUT": "复查预约记录超时，无法判断预约是否生效。",
            "AUTH_EXPIRED": "复查时登录失效，无法判断预约是否生效。",
            "ACCESS_DENIED": "复查时校方拒绝访问预约记录，无法判断预约是否生效。",
            "HTTP_ERROR": "复查预约记录时校方返回 HTTP 错误，无法判断预约是否生效。",
            "NETWORK_ERROR": "复查预约记录时网络异常，无法判断预约是否生效。",
            "BOOKING_REDIRECT": "复查预约记录时页面跳转，无法判断预约是否生效。",
        }.get(verification_issue, evidence + "无法判断预约是否生效。")
    elif submit_issue:
        reason, source = "SUBMIT_" + submit_issue, stage
        message = {
            "TIMEOUT": "读取预约结果页超时。" if stage == "result_page" else "提交预约时连接超时。",
            "AUTH_EXPIRED": "办理预约时登录失效。",
            "ACCESS_DENIED": "校方拒绝访问预约页面。",
            "UNEXPECTED_REDIRECT": "预约页面发生未识别的跳转，已停止跟随。",
            "HTTP_ERROR": "办理预约时校方返回 HTTP 错误。",
            "NETWORK_ERROR": "办理预约时网络异常。",
        }.get(submit_issue, "未能获取有效的预约响应。") + evidence
    else:
        reason = {"empty": "NO_BOOKING_RECORD", "unchanged": "BOOKING_UNCHANGED",
                  "different": "BOOKING_MISMATCH"}[check]
        source = "verification"
        message = evidence + "未识别到校方给出的具体原因，无法确认预约是否生效。"

    rejected = feedback.reason is not None and check in {"empty", "unchanged"}
    error = CampusError("ACCESS_DENIED" if rejected else "ACTION_UNVERIFIED", message, 5 if rejected else 4)
    error.guidance.update(reason=reason, reason_source=source, booking_check=check)
    if submit_issue:
        error.guidance["submit_issue"] = submit_issue
    if verification_issue:
        error.guidance["verification_issue"] = verification_issue
    raise error


def _cancel_and_check(api, url):
    """校方取消使用 GET，发出后只复查，不能因会话失效或响应异常而重放。"""
    try:
        response = api._get(url, allow_redirects=False)
        response.raise_for_status()
        return api.get_my_booking()
    except _REQUEST_ERRORS:
        raise CampusError("ACTION_UNVERIFIED", "操作结果未确认，请先查 library booking，勿重复提交。", 4) from None


def reserve_seat(api, area, seat, swap, *, before_write=None):
    current = api.get_my_booking()
    if current and not swap:
        raise invalid("已有座位预约。如需换座，核对目标后使用 --swap。")
    if current and current["seat_id"] == seat:
        raise invalid("当前预约已有同号座位，请先核对区域和座位号。")
    if not any(r.seat_id == seat and r.available for r in api.get_seats(area)[0]):
        raise invalid("该区域未查到标为空闲的目标座位，未发送预约。")
    campus = api.campus()["campus"]
    names = [api.get_area_names(f) for f in CAMPUS_FLOORS[campus]]
    expected = [floor[area] for floor in names if area in floor]
    if len(expected) != 1 or not expected[0] or sum(list(floor.values()).count(expected[0]) for floor in names) != 1:
        raise CampusError("AREA_UNVERIFIED", "无法唯一确定区域名称，未发送预约。", 4)
    if before_write:
        target = dict(campus=campus, area=area, area_name=expected[0], seat_id=seat, swap=swap, current=current)
        if preview := before_write(target):
            return preview
    endpoint = "/updateseat/" if current and swap else "/seat/"
    url = f"{BASE_URL}{endpoint}?kid={quote(seat, safe='')}&sp={quote(area, safe='')}"
    return _reserve_and_check(api, url, current, expected[0], seat)


def cancel_seat(api, seat, *, before_write=None):
    page = api._get(f"{BASE_URL}/my/")
    current, tree = api._parse_booking_page(page.text)
    if not current or current["seat_id"] != seat:
        raise invalid("当前预约与指定座位不符。")
    card = tree.find_class("well")[0]
    pairs = CONFIRM_RE.findall(unescape(lxml_html.tostring(card, encoding="unicode")))
    if not pairs:
        # 部分页面把操作按钮放在当前卡片之外，排除历史预约后再查找。
        for history in tree.find_class("notwell"):
            history.drop_tree()
        pairs = CONFIRM_RE.findall(unescape(lxml_html.tostring(tree, encoding="unicode")))
    ids = {key for action, key in pairs if action == "cancel"}
    if len(ids) != 1:
        raise CampusError("ACCESS_DENIED", "该预约当前未提供取消操作。", 5)
    booking_id = ids.pop()
    if before_write and (preview := before_write(current, booking_id)):
        return preview
    remaining = _cancel_and_check(api, f"{BASE_URL}/my/?cancel=1&ri={booking_id}")
    if remaining is not None:
        raise CampusError("ACTION_UNVERIFIED", "取消后仍有有效预约，请先核对当前状态。", 4)
    return dict(seat_id=seat, status="cancelled")
