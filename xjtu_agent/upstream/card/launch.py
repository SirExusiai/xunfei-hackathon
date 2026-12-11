# Adapted from XJTUToolBox, 2026-12-12. See THIRD_PARTY.md (GPL-3.0).
from urllib.parse import parse_qs, unquote, urlparse
from ..auth.util import ServerError
from ..auth.constant import CAMPUS_CARD_LOGIN_URL
from .campus_card import CardProfile

class CardLaunch:
    TOKEN_URL = "https://ncard.xjtu.edu.cn/berserker-auth/oauth/token"
    USER_URL = "https://ncard.xjtu.edu.cn/berserker-base/user?synAccessSource=h5"
    TOKEN_BASIC_AUTH = "Basic bW9iaWxlX3NlcnZpY2VfcGxhdGZvcm06bW9iaWxlX3NlcnZpY2VfcGxhdGZvcm1fc2VjcmV0"

    def _store_token(self) -> None:
        self.session.headers["Synjones-Auth"] = f"bearer {self.access_token}"
        self.session.headers["synAccessSource"] = "h5"

    def _load_user_profile(self) -> None:
        response = self.session.get(
            self.USER_URL,
            timeout=15,
        )
        if not response.ok:
            raise ServerError(1, "校园卡用户资料请求失败")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ServerError(1, "校园卡用户资料返回了无法解析的数据") from exc
        if not isinstance(payload, dict):
            raise ServerError(1, "校园卡用户资料返回的数据格式错误")
        if "code" in payload and str(payload["code"]) != "200":
            raise ServerError(1, "校园卡用户资料查询失败")

        data = payload.get("data")
        if not isinstance(data, dict):
            raise ServerError(1, "校园卡用户资料返回的数据格式错误")

        values: dict[str, str] = {}
        for field in ("name", "sno", "cardAccount"):
            value = data.get(field)
            if isinstance(value, bool) or not isinstance(value, (str, int)):
                raise ServerError(1, "校园卡用户资料缺少必要字段")
            text = str(value).strip()
            if not text:
                raise ServerError(1, "校园卡用户资料缺少必要字段")
            values[field] = text

        self.user_name = values["name"]
        self.student_no = values["sno"]
        self.card_account = values["cardAccount"]

    def _complete_login(self) -> bool:
        response = self.session.get(CAMPUS_CARD_LOGIN_URL, allow_redirects=True, timeout=20)
        if self._try_ticket(response.url):
            return True
        response = self.session.get(CAMPUS_CARD_LOGIN_URL, allow_redirects=True, timeout=20)
        return self._try_ticket(response.url)

    def _try_ticket(self, url: str) -> bool:
        if "ticket=" not in url or urlparse(url).netloc != "ncard.xjtu.edu.cn":
            return False
        ticket = unquote(parse_qs(urlparse(url).query).get("ticket", [""])[0])
        if not ticket:
            return False
        token_response = self.session.post(
            self.TOKEN_URL,
            headers={"Authorization": self.TOKEN_BASIC_AUTH},
            data={
                "username": ticket,
                "password": ticket,
                "grant_type": "password",
                "scope": "all",
                "loginFrom": "h5",
                "logintype": "sso",
                "device_token": "h5",
                "synAccessSource": "h5",
            },
            timeout=20,
        )
        try:
            token = token_response.json().get("access_token")
        except ValueError:
            return False
        if not token:
            return False
        self.access_token = token
        self._store_token()
        self._load_user_profile()
        return True


    def __init__(self, session):
        self.session = session

    def initialize(self):
        if not self._complete_login():
            raise ServerError(401, "校园卡登录尚未完成。")
        return CardProfile(self.user_name, self.student_no, self.card_account)
