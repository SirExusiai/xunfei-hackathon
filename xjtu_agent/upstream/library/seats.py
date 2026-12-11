# Adapted from XJTUToolBox, 2026-12-12. See THIRD_PARTY.md (GPL-3.0).
from __future__ import annotations
import json
import re
from html import unescape
from ...core import CampusError, invalid
from typing import Any
from urllib.parse import quote
from lxml import html as lxml_html
from dataclasses import dataclass
import requests

BASE_URL = "http://rg.lib.xjtu.edu.cn:8086"

# 各校区的真实楼层码（floor-selector 渲染值，楼层数也随之固定），按层数升序
from .floors import CAMPUS_FLOORS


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

    def _get(self, url: str, ajax: bool = False, timeout: int = 15) -> requests.Response:
        headers = {}
        if ajax:
            headers = {
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json, text/javascript, */*; q=0.01",
            }
        return self.session.get(url, headers=headers, timeout=timeout)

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

    def get_my_booking(self) -> dict | None:
        response = self._get(f"{BASE_URL}/my/", timeout=12)
        booking = self._booking_from_html(response.text, response.url)
        if booking is None:
            html = lxml_html.fromstring(response.text or "<html/>")
            if html.xpath("//div[@class='well']") or not (
                html.xpath("//div[@class='notwell']") or any(w in html.text_content() for w in ("暂无预约", "没有预约", "无预约"))
            ):
                raise CampusError("UPSTREAM_FORMAT", "图书馆未返回可识别的预约状态。", 4)
        return booking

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

    def campus(self, target=None):
        url = BASE_URL + "/modify"
        tree = lxml_html.fromstring(self._get(url).text)
        options = tree.xpath("//select[@id='rplace']/option[@selected]/@value")
        if len(options) != 1 or options[0] not in CAMPUS_FLOORS:
            raise CampusError("UPSTREAM_FORMAT", "无法识别图书馆当前校区。", 4)
        if target is None or target == options[0]:
            return dict(campus=options[0])
        data = dict(rplace=target, subit="确认")
        for key, xpath in (("csrf_token", "//input[@name='csrf_token']/@value"),
                           ("email", "//input[@id='email']/@value"), ("tel", "//input[@id='tel']/@value")):
            values = tree.xpath(xpath)
            if len(values) != 1:
                raise CampusError("UPSTREAM_FORMAT", "学校校区设置表单与预期不符。", 4)
            data[key] = values[0]
        self.session.post(url, data=data, timeout=20).raise_for_status()
        updated = self.campus()
        if updated["campus"] != target:
            raise CampusError("ACTION_UNVERIFIED", "学校尚未显示目标校区，请先查询 library campus。", 4)
        return updated

    # ---- 预约页解析 ----

    def _booking_from_html(self, html: str, url: str = "") -> dict | None:
        """从 /my/ 页解析当前有效预约。

        页面结构固定：当前预约卡片是 ``class="well"``（历史卡为 notwell），
        无 well 卡即无当前预约。座位行 = 卡内第 1 个 <hr> 的 tail（区域名&nbsp;座位号）；
        状态 = cta-button 内第 1 个无 class 的 h3。
        入馆后仅渲染“中途离开/返回”的卡片同样适用（与按钮种类无关）。
        """
        try:
            tree = lxml_html.fromstring(html)
        except Exception:
            return None
        cards = tree.xpath("//div[@class='well']")
        if not cards:
            return None
        card = cards[0]
        hrs = card.xpath(".//hr")
        if not hrs or not (hrs[0].tail or "").strip():
            return None
        tail = hrs[0].tail.strip()
        if "\xa0" not in tail:  # 座位行固定为 “区域名&nbsp;座位号”，异常结构归为无预约
            return None
        area, seat = tail.rsplit("\xa0", 1)
        area, seat = area.strip(), seat.strip()
        status_nodes = card.xpath(
            ".//div[contains(@class, 'cta-button')]//h3[not(@class)]")
        status_text = status_nodes[0].text_content().strip() if status_nodes else ""
        return dict(seat_id=seat, area=area, status=status_text)


CONFIRM_RE = re.compile(r"showConfirmModal\('[^']*', '(\w+)', '(\d+)'\)")


def reserve_seat(api, area, seat, swap):
    current = api.get_my_booking()
    if current and not swap:
        raise invalid("已有座位预约。如需换座，核对目标后使用 --swap。")
    if current and current["seat_id"] == seat:
        raise invalid("当前预约已有同号座位，请先核对区域和座位号。")
    if not any(r.seat_id == seat and r.available for r in api.get_seats(area)[0]):
        raise invalid("该区域的座位当前不可预约，请重新查询。")
    endpoint = "/updateseat/" if current and swap else "/seat/"
    response = api._get(f"{BASE_URL}{endpoint}?kid={quote(seat, safe='')}&sp={quote(area, safe='')}")
    response.raise_for_status()
    result = api.get_my_booking()
    if result and result["seat_id"] == seat:
        return result
    raise CampusError("ACTION_UNVERIFIED", "学校未确认目标座位，请先查询 library booking。", 4)


def cancel_seat(api, seat):
    page = api._get(f"{BASE_URL}/my/")
    current = api._booking_from_html(page.text)
    if not current or current["seat_id"] != seat:
        raise invalid("当前预约与指定座位不符。")
    from lxml import etree
    cards = lxml_html.fromstring(page.text).xpath("//div[@class='well']")
    markup = unescape(etree.tostring(cards[0], encoding="unicode", method="html"))
    pairs = CONFIRM_RE.findall(markup) or CONFIRM_RE.findall(unescape(page.text))
    ids = {key for action, key in pairs if action == "cancel"}
    if len(ids) != 1:
        raise CampusError("ACCESS_DENIED", "该预约当前未提供取消操作。", 5)
    api._get(f"{BASE_URL}/my/?cancel=1&ri={ids.pop()}").raise_for_status()
    if api.get_my_booking() is not None:
        raise CampusError("ACTION_UNVERIFIED", "取消后仍有有效预约，请先核对当前状态。", 4)
    return dict(seat_id=seat, status="cancelled")
