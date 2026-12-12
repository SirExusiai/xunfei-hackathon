"""使用上游 CAS 状态机建立或复用站点会话。"""
from getpass import getpass
from http.cookiejar import Cookie
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
from urllib.parse import urlsplit

import requests

from . import store
from .core import CampusError, expired, unavailable
from .upstream.attendance.attendance import Attendance, AttendanceNewLogin, attendance_domain
from .upstream.auth.constant import (ATTENDANCE_WEBVPN_URL, CAMPUS_CARD_LOGIN_URL, FITNESS_LOGIN_URL, GMIS_LOGIN_URL,
                                    JWXT_LOGIN_URL, LMS_LOGIN_URL, LIBRARY_LOGIN_URL,
                                    MOBILE_BROWSER_UA, WEBVPN_LOGIN_URL)
from .upstream.auth.new_login import LoginState, NewLogin, is_safety_verify_page
from .upstream.auth.new_qrcode_login import NewQRCodeLogin, QRCodeLoginMixin, QRCodeLoginStatus
from .upstream.auth.vpn import getVPNUrl
from .upstream.auth.util import generate_user_agent
from .upstream.card.launch import CardLaunch
from .upstream.fitness.launch import FitnessLaunch
from .upstream.jwxt.util import JWXTUtil
from .upstream.lms.lms import LMSUtil


class AttendanceQRCodeLogin(QRCodeLoginMixin, AttendanceNewLogin):
    """保留考勤登录的站点票据交换。"""


VENUE_LOGIN = ("https://org.xjtu.edu.cn/openplatform/oauth/authorize?responseType=code&scope=user_info&appId=1659&state=1"
               "&redirectUri=http://202.117.17.144:8080/web/cas/oauth2url.html")

SITE_URLS = dict(qms="https://qms.xjtu.edu.cn/quality-client/my/tasks", venue=VENUE_LOGIN, lms=LMS_LOGIN_URL, library=LIBRARY_LOGIN_URL, fitness=FITNESS_LOGIN_URL,
                 card=CAMPUS_CARD_LOGIN_URL, gateway=WEBVPN_LOGIN_URL)


def vpn_url(url):
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if parsed.scheme in {"http", "https"} and (host == "xjtu.edu.cn" or host.endswith(".xjtu.edu.cn")) and host != "webvpn.xjtu.edu.cn":
        return getVPNUrl(url)
    return url


def at_site(url, host):
    base = "https://" + host + "/"
    return url.startswith(base) or url.startswith(getVPNUrl(base))


class Session(requests.Session):
    def __init__(self, role, data=None):
        super().__init__()
        data = data or {}
        self.role = role
        self.sites = set(data.get("sites", []))
        self.authenticating = False
        self.network = data.get("network", "direct")
        self.gateway_login = False
        self.mobile_login = False
        self.referer_url = data.get("fitness_referer")
        self.headers["User-Agent"] = data.get("ua") or generate_user_agent()
        for attrs in data.get("cookies", []):
            cookie = Cookie(**attrs)
            if not cookie.is_expired():
                self.cookies.set_cookie(cookie)
        if data.get("attendance_token"):
            self.headers["X-Business-Token"] = data["attendance_token"]
        if data.get("card_token"):
            self.headers["Synjones-Auth"] = data["card_token"]

    def snapshot(self):
        rows = []
        for cookie in self.cookies:
            if not cookie.is_expired():
                row = vars(cookie).copy()
                row["rest"] = row.pop("_rest")
                rows.append(row)
        return dict(cookies=rows, ua=self.headers["User-Agent"], sites=sorted(self.sites), network=self.network,
                    fitness_referer=self.referer_url, card_token=self.headers.get("Synjones-Auth"),
                    attendance_token=self.headers.get("X-Business-Token"))

    def send(self, request, **kwargs):
        target = urlsplit(request.url)
        attendance_host = attendance_domain(self.role == "graduate")
        if self.mobile_login:
            request.headers["User-Agent"] = MOBILE_BROWSER_UA
        if request.headers.get("Authorization") and not (request.url == CardLaunch.TOKEN_URL or
                                                          at_site(request.url, "rms-v5.xjtu.edu.cn")):
            request.headers.pop("Authorization", None)
        if not at_site(request.url, attendance_host):
            request.headers.pop("X-Business-Token", None)
        if target.netloc != "ncard.xjtu.edu.cn" or target.scheme != "https":
            request.headers.pop("Synjones-Auth", None)
            request.headers.pop("synAccessSource", None)
        else:
            request.headers["User-Agent"] = MOBILE_BROWSER_UA
            request.headers["synAccessSource"] = "h5"
        # Never forward a CAS form body on a cross-origin 307/308.
        if self.authenticating and request.body and request.method == "POST":
            is_cas = at_site(request.url, "login.xjtu.edu.cn")
            exchange = f"https://{attendance_host}/sa/auth/cas/exchange"
            if not is_cas and request.url not in {exchange, getVPNUrl(exchange), CardLaunch.TOKEN_URL, FitnessLaunch.USER_INFO_URL}:
                raise CampusError("UPSTREAM_ERROR", "认证表单目标异常，已停止登录。", 4)
        kwargs["timeout"] = kwargs.get("timeout") or (8, 20)
        return super().send(request, **kwargs)

    def rebuild_auth(self, prepared_request, response):
        # A preserved login form must never be replayed to another (possibly proxied) site.
        if prepared_request.body and self.authenticating:
            def origin(url):
                parsed = urlsplit(url)
                route = parsed.path.split("/")[:3] if parsed.hostname == "webvpn.xjtu.edu.cn" else []
                return parsed.scheme, parsed.netloc, route
            if origin(prepared_request.url) != origin(response.request.url):
                raise CampusError("UPSTREAM_ERROR", "认证站点重定向异常。", 4)
        super().rebuild_auth(prepared_request, response)

    def get_redirect_target(self, response):
        target = super().get_redirect_target(response)
        if target and self.network == "webvpn" and not self.gateway_login:
            return vpn_url(target)
        return target

    def request(self, method, url, **kwargs):
        if self.network == "webvpn" and not self.gateway_login:
            url = vpn_url(url)
            headers = requests.structures.CaseInsensitiveDict(kwargs.get("headers"))
            if "Referer" in headers:
                headers["Referer"] = vpn_url(headers["Referer"])
            kwargs["headers"] = headers
        response = super().request(method, url, **kwargs)
        if not self.authenticating:
            if response.status_code == 401 or at_site(response.url, "login.xjtu.edu.cn"):
                raise expired()
            if response.status_code == 403:
                raise CampusError("ACCESS_DENIED", "校园站点拒绝当前身份访问。", 5)
            if not kwargs.get("stream") and response.text.lstrip().startswith("<") and (
                is_safety_verify_page(response.text) or
                (not self.gateway_login and "西安交通大学WebVPN - 资源站点" in response.text) or
                ('name="execution"' in response.text and 'name="password"' in response.text)
            ):
                raise expired()
            response.raise_for_status()
        return response


def prompt(message):
    print(message, end="", file=sys.stderr, flush=True)
    value = sys.stdin.readline()
    if not value:
        raise EOFError
    return value.strip()


def require_terminal():
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise CampusError("INTERACTION_REQUIRED", "请本人在交互终端运行 xjtu auth login。", 3)


def read_captcha(driver):
    with TemporaryDirectory(prefix="xjtu-captcha-") as directory:
        image = Path(directory) / "captcha.jpg"
        driver.saveJCaptchaCode(str(image))
        return prompt(f"请打开 {image} 查看图形验证码并输入：")


def scan(driver, opts):
    with TemporaryDirectory(prefix="xjtu-qr-") as directory:
        path = Path(directory) / "login.png"
        path.write_bytes(driver.get_qrcode_image())
        print(f"请打开 {path}，使用移动交通大学扫码，并在手机确认。Ctrl+C 取消。", file=sys.stderr, flush=True)
        deadline = time.monotonic() + 120
        last = None
        while time.monotonic() < deadline:
            try:
                result = driver.poll_qrcode_status()
            except requests.Timeout:
                continue
            if result.status == QRCodeLoginStatus.AUTHORIZED:
                return driver.login_qrcode(result.user_id, result.state_key, **opts)
            if result.status == QRCodeLoginStatus.CANCELLED:
                raise CampusError("CANCELLED", "已在手机取消登录。", 130)
            if result.status not in {QRCodeLoginStatus.WAITING, QRCodeLoginStatus.SCANNED}:
                raise CampusError("AUTH_FAILED", "二维码已失效或站点返回异常，请重新发起扫码。", 3)
            if result.status == QRCodeLoginStatus.SCANNED and result.status != last:
                print("已扫描，等待手机确认。", file=sys.stderr, flush=True)
            last = result.status
            time.sleep(1)
        raise CampusError("AUTH_FAILED", "等待扫码超时，请重新登录。", 3)


def authorize(session, site, *, interactive=False, captcha=False, qr=False):
    role = session.role
    graduate = role == "graduate"
    account = NewLogin.POSTGRADUATE if graduate else NewLogin.UNDERGRADUATE
    session.mobile_login = site == "card"
    session.authenticating = True
    try:
        if session.network == "webvpn" and site in {"card", "fitness", "venue"}:
            raise unavailable("上游该站点仅支持直连，请使用直连账号配置。")
        if site == "attendance":
            session.headers.pop("X-Business-Token", None)
            driver = (AttendanceQRCodeLogin if qr else AttendanceNewLogin)(session, is_postgraduate=graduate)
        else:
            url = SITE_URLS.get(site, GMIS_LOGIN_URL if graduate else JWXT_LOGIN_URL)
            driver = (NewQRCodeLogin if qr else NewLogin)(url, session=session)
        if (session.network == "webvpn" and site != "gateway" and
                "西安交通大学WebVPN - 资源站点" in driver.initial_login_page_html):
            raise expired()
        opts = dict(account_type=account, trust_agent=False)
        resume = driver.login_qrcode if qr else driver.login
        if driver._already_authenticated_response is not None or driver._safety_verify_response is not None:
            state, detail = resume(**opts)
        elif interactive and qr:
            require_terminal()
            state, detail = scan(driver, opts)
        elif interactive:
            require_terminal()
            username = prompt("校园统一认证账号：")
            password = getpass("密码：", stream=sys.stderr)
            if not username or not password:
                raise CampusError("AUTH_FAILED", "账号或密码为空。", 3)
            challenge = read_captcha(driver) if captcha else ""
            state, detail = driver.login(username, password, jcaptcha=challenge, **opts)
            del password
        else:
            # CAS can grant a new service ticket using the saved SSO cookie.
            try:
                state, detail = driver.login(**opts)
            except ValueError:
                raise expired() from None
        for _ in range(8):
            if state == LoginState.SUCCESS:
                if site == "card":
                    CardLaunch(session).initialize()
                if site == "fitness":
                    response = session.get(FITNESS_LOGIN_URL, timeout=20)
                    response.raise_for_status()
                    launch = FitnessLaunch(session, response.url)
                    launch.initialize()
                    session.referer_url = launch.referer_url
                session.sites.add(site)
                return
            if state == LoginState.REQUIRE_ACCOUNT_CHOICE:
                state, detail = resume(**opts)
                continue
            if not interactive:
                raise expired()
            if state == LoginState.REQUIRE_MFA:
                if prompt("需要两步验证，发送短信验证码？[y/N] ").lower() != "y":
                    raise CampusError("CANCELLED", "已取消短信验证。", 130)
                detail.send_verify_code()
                detail.verify_phone_code(getpass("短信验证码：", stream=sys.stderr))
                state, detail = resume(**opts)
            elif state == LoginState.REQUIRE_CAPTCHA and not qr:
                state, detail = driver.login(jcaptcha=read_captcha(driver), **opts)
            elif state == LoginState.FAIL:
                if not qr and "验证码" in str(detail) and "短信" not in str(detail):
                    state, detail = driver.login(jcaptcha=read_captcha(driver), **opts)
                    continue
                raise CampusError("AUTH_FAILED", "认证未通过。请核对凭据；需要图形验证码时使用 --captcha。", 3)
            else:
                break
        raise CampusError("AUTH_FAILED", "认证步骤未完成，请重新登录。", 3)
    finally:
        session.authenticating = False
        session.mobile_login = False


def verify(session, site):
    if site == "qms":
        from .upstream.qms import QMSAutoJudge
        QMSAutoJudge(session).get_tasks()
    elif site == "venue":
        from .upstream.venue import VenueUtil
        page = session.get(VenueUtil.BASE_URL + "/web/index.html").text
        from lxml import html
        if not html.fromstring(page).xpath('//input[(@id="userno" or @name="userno") and string-length(@value)>0]'):
            raise expired()
    elif site == "lms":
        LMSUtil(session).get_my_courses()
    elif site == "attendance":
        Attendance(session, session.role == "graduate").getFlowRecordWithPage(1, 1)
    elif site == "gateway":
        if "西安交通大学WebVPN - 资源站点" not in session.get(WEBVPN_LOGIN_URL).text:
            raise expired()
    elif site == "library":
        page = session.get(LIBRARY_LOGIN_URL).text
        if not any(marker in page for marker in ("btn-group", "tab-select", "qseat", "座位", "scount")):
            raise expired()
    elif site in {"card", "fitness"}:
        from .campus_services import CampusCard, Fitness
        if site == "card":
            CampusCard(session).get_card_info()
        else:
            Fitness(session).get_years()
    elif session.role == "undergrad":
        if not JWXTUtil(session).getUserRoles():
            raise expired()
    else:
        # From upstream app/sessions/gmis_session.py validate_login.
        page = session.get("https://gmis.xjtu.edu.cn/pyxx/pygl/xskbcx").text
        if not any(marker in page for marker in ("drpxq", "xskbcx", "课表")):
            raise expired()


def _probe_campus():
    """沿用 XJTUToolBox 的校内考勤入口探测，独立请求不带账号会话，不跟随登录跳转。"""
    try:
        with requests.get(ATTENDANCE_WEBVPN_URL, allow_redirects=False, timeout=(2, 2)) as response:
            if response.is_redirect:
                host = urlsplit(response.headers["Location"]).hostname
                return not host or host == "xjtu.edu.cn" or host.endswith(".xjtu.edu.cn")
            return 200 <= response.status_code < 300
    except (requests.RequestException, ValueError):
        return False


def can_reach_campus_network(timeout=3):
    # requests 的连接超时不包含 DNS 解析，且可能逐个尝试多个地址。
    reachable = threading.Event()

    def probe():
        if _probe_campus():
            reachable.set()

    worker = threading.Thread(target=probe, daemon=True)
    worker.start()
    worker.join(timeout)
    return reachable.is_set()


def library_vpn_command(profile):
    option = f" --profile={profile}" if profile else ""
    return f"xjtu auth login{option} --service library --network webvpn --qr"


def webvpn_required(profile):
    return CampusError("WEBVPN_REQUIRED",
                       "无法确认校园网直连，图书馆服务需要先登录 WebVPN。请在个人终端运行 "
                       + library_vpn_command(profile) + "。", 3)


def ensure_library_access(session, profile):
    """在访问图书馆或打开办理页前，检查本次连接。只允许当前别名的已验证网关。"""
    if session.network == "direct":
        if not can_reach_campus_network():
            raise webvpn_required(profile)
        return
    if session.network != "webvpn" or "gateway" not in session.sites:
        raise webvpn_required(profile)
    session.gateway_login = True
    try:
        verify(session, "gateway")
    except CampusError as exc:
        if exc.code == "AUTH_EXPIRED":
            raise CampusError("AUTH_EXPIRED", "WebVPN 登录已失效，请在个人终端运行 "
                              + library_vpn_command(profile) + "。", 3) from None
        raise
    except requests.RequestException:
        raise CampusError("NETWORK_ERROR", "无法核验 WebVPN 网关，请检查网络。尚未访问图书馆。", 4) from None
    finally:
        session.gateway_login = False


def login(args):
    require_terminal()
    if args.service == "library" and args.network != "webvpn":
        if can_reach_campus_network():
            args.network = "direct"
        elif args.network == "direct":
            raise webvpn_required(args.profile)
        else:
            args.network = "webvpn"
            print("未检测到校园网直连，先登录 WebVPN 网关。", file=sys.stderr)
    with Session(args.role, {"network": args.network}) as session:
        if args.network == "webvpn":
            if args.service in {"card", "fitness", "venue"}:
                raise unavailable("此站点在上游仅支持直连。")
            session.gateway_login = True
            try:
                authorize(session, "gateway", interactive=True, captcha=args.captcha, qr=args.qr)
                verify(session, "gateway")
            finally:
                session.gateway_login = False
        if args.service == "library" and args.network == "webvpn" and args.qr:
            # 图书馆本身不支持扫码，只复用刚完成网关扫码的 CAS 会话。
            authorize(session, "library")
        else:
            authorize(session, args.service, interactive=True, captcha=args.captcha, qr=args.qr)
        verify(session, args.service)
        store.save(args.role, session.snapshot(), profile=args.profile or "default")
    return dict(session="saved", role=args.role, verified=True, service=args.service,
                profile=args.profile or "default", network=args.network)
