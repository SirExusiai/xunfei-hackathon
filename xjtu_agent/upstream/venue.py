# Adapted from XJTUToolBox, 2026-12-12. See THIRD_PARTY.md (GPL-3.0).
"""体育场馆预约 API 封装。

基于 http://202.117.17.144:8080/web/ 的 JSON API。
"""

from __future__ import annotations

import re
import unicodedata

from lxml import html
import requests


class VenueAPIError(Exception):
    """学校返回了场馆提示页，不能当作业务数据使用。"""


class VenueBookingTimeError(VenueAPIError):
    """只携带本地生成的原因和经校验的校方时段，排除网页原文。"""


_BOOKING_TIME = r"预[订定约](?:时间|时段)"
_LIMIT = re.compile(rf"(?:不在|未在|非|不是|超出|未进入|不属于)[^。!?,;]{{0,10}}{_BOOKING_TIME}"
                    rf"|{_BOOKING_TIME}(?:限制|未开始|已过|已截止)")
_CLOCK = r"(?:(?:[01]?[0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?|24:00)"
_HOURS = re.compile(rf"(?:{_BOOKING_TIME}|开放时间)(?:段|为|是|从|每天|每日|:|开始)*"
                    rf"({_CLOCK})(?:至|到|[-–—~]+)({_CLOCK})(?![0-9:])")


class VenueInfo:
    """场馆基本信息。"""

    def __init__(self, venue_id: int, name: str, address: str = "",
                 icon: str = "", category: str = "", advanceday: int = 7,
                 advancenum: int = 8):
        self.id = int(venue_id)     # 服务端 JSON id 是字符串，转 int
        self.name = name
        self.address = address
        self.icon = icon            # CSS class: "icon icon-sports square x64"
        self.category = category    # G/X/C/J
        self.advanceday = int(advanceday)  # 提前预订天数
        self.advancenum = int(advancenum)  # 单次最多可订数量

    def __repr__(self) -> str:
        return f"Venue({self.id}, {self.name})"


class AreaSlot:
    """单个时段/场地的可预订信息。"""

    def __init__(self, area_id: int, area_name: str, stock_id: int,
                 time_slot: str, price: float, date_str: str,
                 status: int = 1, using_num: int = 0, all_count: int = 0):
        self.area_id = area_id       # findOkArea item.id
        self.area_name = area_name   # sname
        self.stock_id = stock_id     # findOkArea item.stockid
        self.time_slot = time_slot   # "18:30-19:30"
        self.price = price
        self.date = date_str
        self.status = status         # 1=可预订, 2=已预订/锁定
        self.using_num = using_num
        self.all_count = all_count
        self.is_available = status == 1

    def __repr__(self) -> str:
        return f"Slot({self.area_name} {self.time_slot} ¥{self.price})"


class OrderDetail:
    """单个订单明细（一场地一时段）。"""

    def __init__(self, date_str: str, time_slot: str, area_name: str,
                 price: float, service_id: str, service_name: str):
        self.date = date_str          # stock.s_date
        self.time_slot = time_slot    # stock.time_no
        self.area_name = area_name    # stockdetail.sname
        self.price = float(price)
        self.service_id = service_id  # serviceid
        self.service_name = service_name  # service.name

    def __repr__(self) -> str:
        return f"OrderDetail({self.date} {self.time_slot} {self.area_name})"


class OrderInfo:
    """订单信息（从 searchorder API 解析）。"""

    STATUS_TEXT = {0: "预订中", 1: "预订成功", 2: "预订取消"}

    def __init__(self, orderid: str, status: int, createdate: str,
                 price: float, details: list[OrderDetail]):
        self.orderid = str(orderid)
        self.status = int(status)
        self.createdate = createdate  # "2026-08-03 21:34:43"
        self.price = float(price)
        self.details = details

    @property
    def status_text(self) -> str:
        return self.STATUS_TEXT.get(self.status, f"未知({self.status})")

    @property
    def venue_name(self) -> str:
        return self.details[0].service_name if self.details else ""

    def __repr__(self) -> str:
        return f"Order({self.orderid}, {self.status_text})"


class VenueUtil:
    """体育场馆 API 工具类。"""

    BASE_URL = "http://202.117.17.144:8080"
    # 支付相关（浏览器手动登录后再支付，绕开 cookie 注入限制）
    PAY_BASE_URL = "http://202.117.17.144"
    LOGIN_URL = f"{PAY_BASE_URL}/xjtu/cas/login.html"
    UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
          "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

    def __init__(self, session: requests.Session):
        self.session = session

    # ------------------------------------------------------------------
    # 底层请求
    # ------------------------------------------------------------------

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        """统一请求方法，自动添加 /web/ 前缀、Referer 和 UA。"""
        url = f"{self.BASE_URL}{path}"
        headers = kwargs.pop("headers", {})
        headers.setdefault("Referer", f"{self.BASE_URL}/web/index.html")
        headers.setdefault("User-Agent", self.UA)
        r = self.session.request(method, url, headers=headers, timeout=30, **kwargs)
        # 非开放时间等场景：服务器返回 200 + HTML 提示页而非 JSON。
        body = r.content.removeprefix(b"\xef\xbb\xbf").lstrip()
        is_html = "html" in r.headers.get("Content-Type", "").lower()
        if r.status_code == 200 and (body.startswith(b"<") or (is_html and not body.startswith((b"[", b"{")))):
            self.check_booking_time(self.parse_page(r))
            raise VenueAPIError()
        return r

    @staticmethod
    def parse_page(r: requests.Response) -> html.HtmlElement:
        """提示页可能用 GBK，即使 HTTP 头未声明或声明有误。"""
        try:
            text = r.content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = r.content.decode("gb18030", errors="replace")
        return html.document_fromstring(text)

    @staticmethod
    def check_booking_time(page: html.HtmlElement) -> None:
        """同时检查标题和正文。只输出可识别的原因和时间，避免回显个人信息。"""
        title = page.findtext(".//title") or ""
        nodes = page.xpath("//body//text()[not(ancestor::script or ancestor::style or ancestor::template)]")
        text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", title + "。" + "".join(nodes)))
        if not re.search(_BOOKING_TIME, text):
            return
        hours = _HOURS.search(text)
        if re.search(rf"(?:未到|没到)(?:可)?{_BOOKING_TIME}|{_BOOKING_TIME}(?:未到|尚未开始)", text):
            reason = "体育场馆未到可预订时间"
        elif re.search(rf"(?:已过|超过)(?:可)?{_BOOKING_TIME}|{_BOOKING_TIME}已结束", text):
            reason = "体育场馆预订时间已结束"
        elif hours or re.search(_BOOKING_TIME, title) or _LIMIT.search(text):
            reason = "体育场馆当前受预订时间限制"
        else:
            # 订单页中也有“预订时间”字段，单独出现的字段名不代表限制。
            return
        if hours:
            reason += f"，校方提示的时段为 {hours[1]}–{hours[2]}"
        raise VenueBookingTimeError(reason + "。请在开放时段查询。")

    # ------------------------------------------------------------------
    # 场馆列表
    # ------------------------------------------------------------------

    def get_venues(self) -> list[VenueInfo]:
        """获取场馆列表（从 JSON API 分页获取）。"""
        venues: list[VenueInfo] = []
        page = 1
        while True:
            r = self._request("GET", "/web/product/productData.html", params={
                "page": str(page),
                "rows": "8",
                "merccode": "100001",
                "remark": "defaultProList",
            })
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, list) or len(data) == 0:
                break
            for item in data:
                if not isinstance(item, dict):
                    continue
                venues.append(VenueInfo(
                    venue_id=item.get("id", 0),
                    name=self._decode(item.get("name", "")),
                    address=self._decode(item.get("address", "")),
                    icon=item.get("icon", ""),
                    category=item.get("firstchart", ""),
                    advanceday=int(item.get("advanceday", 7)),
                    advancenum=int(item.get("advancenum", 8)),
                ))
            page += 1
            if len(data) < 8:
                break

        return venues

    # ------------------------------------------------------------------
    # 时段查询
    # ------------------------------------------------------------------

    def get_available_slots(self, service_id: int, date_str: str) -> list[AreaSlot]:
        """获取可预订时段。"""
        r = self._request("GET", "/web/product/findOkArea.html", params={
            "s_date": date_str,
            "serviceid": str(service_id),
        })
        r.raise_for_status()
        return self._parse_slots(r.json(), date_str, str(service_id))

    def get_locked_slots(self, service_id: int, date_str: str) -> list[AreaSlot]:
        """获取已被锁定的时段。"""
        r = self._request("GET", "/web/product/findLockArea.html", params={
            "s_date": date_str,
            "serviceid": str(service_id),
        })
        r.raise_for_status()
        return self._parse_slots(r.json(), date_str, str(service_id))

    @staticmethod
    def _parse_slots(data: dict, date_str: str, service_id: str) -> list[AreaSlot]:
        """解析时段 JSON（findOkArea / findLockArea 通用）。"""
        items = data.get("object")
        if not isinstance(items, list):
            return []
        slots: list[AreaSlot] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            stock = item.get("stock", {}) or {}
            slots.append(AreaSlot(
                area_id=item.get("id", 0),
                area_name=item.get("sname", ""),
                stock_id=item.get("stockid", 0),
                time_slot=stock.get("time_no", ""),
                price=float(stock.get("price", 0)),
                date_str=date_str,
                status=int(item.get("status", 0)),
                using_num=int(stock.get("using_num", 0)),
                all_count=int(stock.get("all_count", 0)),
            ))
        return slots

    # ------------------------------------------------------------------
    # 工具
    # ------------------------------------------------------------------

    @staticmethod
    def _decode(text: str) -> str:
        """处理可能的 GBK 乱码（服务器返回 GBK 编码时 requests 可能误判为 latin-1）。"""
        if text and any(ord(c) > 127 and ord(c) < 256 for c in text):
            try:
                return text.encode("latin-1").decode("gbk")
            except (UnicodeDecodeError, UnicodeEncodeError):
                pass
        return text

    # ------------------------------------------------------------------
    # 预订
    # ------------------------------------------------------------------

    def get_orders(self) -> list[OrderInfo]:
        """获取全部订单（循环分页拉取，每页 20 条）。"""
        orders: list[OrderInfo] = []
        page = 1
        while True:
            r = self._request("GET", "/web/yyuser/searchorder.html", params={
                "page": str(page), "rows": "20",
                "status": "", "iscomment": "",
                "stockSDate": "", "stockEDate": "",
            })
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, list) or len(data) == 0:
                break
            for item in data:
                if isinstance(item, dict):
                    orders.append(self._parse_order(item))
            if len(data) < 20:
                break
            page += 1
        # 按下单时间倒序（新的在前）
        orders.sort(key=lambda o: o.createdate, reverse=True)
        return orders

    @staticmethod
    def _parse_order(item: dict) -> OrderInfo:
        """解析单个订单 dict 为 OrderInfo。"""
        details: list[OrderDetail] = []
        od_list = item.get("orderdetail")
        if isinstance(od_list, list):
            for od in od_list:
                if not isinstance(od, dict):
                    continue
                stock = od.get("stock") or {}
                sd = od.get("stockdetail") or {}
                svc = od.get("service") or {}
                details.append(OrderDetail(
                    date_str=stock.get("s_date") or "",
                    time_slot=stock.get("time_no") or "",
                    area_name=sd.get("sname") or "",
                    price=od.get("price") or 0,
                    service_id=str(od.get("serviceid") or ""),
                    service_name=svc.get("name") or "",
                ))
        return OrderInfo(
            orderid=item.get("orderid") or "",
            status=int(item.get("status") or 0),
            createdate=item.get("createdate") or "",
            price=item.get("price") or 0,
            details=details,
        )

    def cancel_order(self, orderid: str) -> dict:
        """取消订单。返回 {result, message}。"""
        r = self._request("POST", "/web/order/delorder.html", allow_redirects=False, data={
            "orderid": str(orderid), "json": "true",
        }, headers={
            "Referer": f"{self.BASE_URL}/web/yyuser/searchorder.html",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Origin": self.BASE_URL,
        })
        r.raise_for_status()
        try:
            return r.json()
        except ValueError:
            return {"result": "0", "message": r.text[:100]}
