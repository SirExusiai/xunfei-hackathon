"""Map reservation notices to fixed, disclosure-safe messages. Never return page text."""
import json
import re
import unicodedata

from lxml import html as lxml_html
from lxml.etree import ParserError


# Based on the categories in XJTUToolBox library/seats.py::_failure_reason.
# A seat list, a clock reading or a general instruction is not a refusal.
NOTICES = {
    "BOOKING_NOT_REQUIRED": "校方提示当前无需预约。请核对该区域是否开放。",
    "AREA_CLOSED": "校方提示该区域当前未开放。",
    "OUTSIDE_BOOKING_HOURS": "校方提示当前不在预约时间内。",
    "BOOKING_CLOSED": "校方提示当前未开放预约。",
    "BOOKING_COOLDOWN": "校方提示 30 分钟内不能重复预约。",
    "SEAT_TAKEN": "校方提示该座位已被预约或占用。",
    "EXISTING_BOOKING": "校方提示已有其他预约，未自动换座。",
    "LIBRARY_MAINTENANCE": "校方提示座位系统正在维护。",
}
PATTERNS = (
    ("BOOKING_NOT_REQUIRED", r"(?:无需|不需要|不需|不用)预约|免预约(?:时段|时间|入馆)"),
    ("AREA_CLOSED", r"(?:区域|阅览室|阅览区|楼层|场馆|自习室)(?:当前|暂时|暂|尚|已|目前)?(?:未开放|不开放|关闭|停止开放|暂停开放)"),
    ("BOOKING_COOLDOWN", r"30分钟(?:之?内)?(?:不能|不可|无法|请勿|不允许|禁止)(?:重复|再次|重新|线上|在线)*预约|(?:请|需等待)30分钟后(?:再|方可)"),
    ("SEAT_TAKEN", r"已被(?:他人|其他人|其他读者|别人)?(?:预约|占用|占座|预订|选走)|座位已(?:占用|被占)"),
    ("EXISTING_BOOKING", r"已有(?:其他|其它|有效)?(?:座位)?预约|已经预约|存在(?:其他|其它)?预约|(?:您|你)已预约"),
    ("OUTSIDE_BOOKING_HOURS", r"不在(?:座位|线上|在线)?预约(?:开放)?(?:时间|时段)|非预约时段|未到预约时间|预约时间(?:未到|已过|已结束)"),
    ("BOOKING_CLOSED", r"(?:预约|选座)(?:系统)?(?:暂时|当前|暂|尚|已)?(?:未开放|不开放|关闭)|(?:未开放|暂停|停止|不开放)(?:座位)?预约|^未开放[!。]?$"),
    ("LIBRARY_MAINTENANCE", r"(?:系统|平台|服务器|网站)(?:正在|暂时|临时)?维护|维护中"),
)


def _classify(text):
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))
    if not text or len(text) > 240:
        return None
    # Static rules and cancellation confirmations often mention a 30-minute penalty.
    if re.search(r"须知|使用规则|注意事项|(?:如果|若|一旦).*预约|取消(?:预约|申请)?后.{0,8}30分钟|预约成功|换座成功", text):
        return None
    matches = [code for code, pattern in PATTERNS if re.search(pattern, text)]
    return matches[0] if len(matches) == 1 else None


def _literal_alert(script):
    # Only a literal, immediate alert. Never run JS or inspect unused handlers.
    match = re.fullmatch(
        r"""\s*(?:window\.)?alert\s*\(\s*(['"])([^'"\r\n]{1,512})\1\s*\)\s*;?\s*"""
        r"(?:(?:window\.)?history\.back\(\)\s*;?)?\s*", script or "",
    )
    if match:
        return re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), match[2])
    return ""


def notice(body, *, booking_page=False):
    """Accept only an unambiguous notice, excluding history, hidden UI and scripts."""
    if not isinstance(body, str) or not body.strip():
        return None
    try:
        if body.lstrip().startswith("{"):
            obj = json.loads(body)
            candidates = [obj.get(key) for key in ("message", "msg", "error", "info")]
        else:
            tree = lxml_html.document_fromstring(body)
            for el in tree.xpath("//template|//noscript|//style|//footer|//nav|//button|//*[@hidden or @aria-hidden='true']"):
                el.drop_tree()
            for el in tree.xpath("//*[@style]"):
                if re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", el.get("style"), re.I):
                    el.drop_tree()
            for cls in ("well", "notwell"):
                for el in tree.find_class(cls):
                    el.drop_tree()
            candidates = [_literal_alert(s.text) for s in tree.xpath("//script[not(@src)]")]
            for el in tree.xpath("//script"):
                el.drop_tree()
            for el in tree.xpath("//*[@role='alert' or @class]"):
                if el.get("role") == "alert" or set(el.get("class", "").split()) & {
                    "alert", "alert-danger", "alert-warning", "flash", "error", "message", "toast"
                }:
                    candidates.append(el.text_content())
            if not any(candidates):
                visible = "".join(tree.xpath("//body//text()"))
                # A maintenance or error page can replace /my/ entirely. Do not
                # attribute general instructions on a normal account page to this attempt.
                if not booking_page or (not tree.xpath("//a|//form") and
                                        not re.search(r"入馆申请|暂无预约|没有预约|无预约", visible)):
                    candidates.append(visible)
    except (ParserError, ValueError, RecursionError, AssertionError):
        return None
    codes = {_classify(value) for value in candidates if isinstance(value, str)} - {None}
    return codes.pop() if len(codes) == 1 else None
