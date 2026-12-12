"""使用上游 CAS 状态机建立或复用站点会话。"""
from contextlib import ExitStack
from getpass import getpass
from http.cookiejar import Cookie
import math
from pathlib import Path
from queue import Empty, Queue
import sys
from tempfile import TemporaryDirectory
import threading
import time
from urllib.parse import urlsplit

import requests

from . import password_popup, qr_popup, store, credentials, session_state as state
from .core import CampusError, expired, invalid, unavailable
from .upstream.attendance.attendance import Attendance, AttendanceNewLogin, attendance_domain
from .upstream.auth.constant import (ATTENDANCE_WEBVPN_URL, CAMPUS_CARD_LOGIN_URL, FITNESS_LOGIN_URL, GMIS_LOGIN_URL,
                                    JWXT_LOGIN_URL, LMS_LOGIN_URL, LIBRARY_LOGIN_URL,
                                    MOBILE_BROWSER_UA, WEBVPN_LOGIN_URL)
from .upstream.auth.new_login import LoginState, NewLogin, is_safety_verify_page
from .upstream.auth.new_qrcode_login import NewQRCodeLogin, QRCodeLoginMixin, QRCodeLoginStatus
from .upstream.auth.vpn import getVPNUrl
from .upstream.auth.util import ServerError, generate_user_agent
from .upstream.card.launch import CardLaunch
from .upstream.fitness.launch import FitnessLaunch
from .upstream.jwxt.util import JWXTUtil
from .upstream.lms.lms import LMSUtil


class AttendanceQRCodeLogin(QRCodeLoginMixin, AttendanceNewLogin):
    """保留考勤登录的站点票据交换。"""


class CardLogin(NewLogin):
    def postLogin(self, login_response):
        try:
            CardLaunch(self.session).initialize(login_response.url)
        except ServerError as exc:
            if str(exc.code) == "401":
                raise expired() from None
            raise


VENUE_LOGIN = ("https://org.xjtu.edu.cn/openplatform/oauth/authorize?responseType=code&scope=user_info&appId=1659&state=1"
               "&redirectUri=http://202.117.17.144:8080/web/cas/oauth2url.html")

FITNESS_HOST = urlsplit(FITNESS_LOGIN_URL).hostname
SITE_URLS = dict(qms="https://qms.xjtu.edu.cn/quality-client/my/tasks", venue=VENUE_LOGIN, lms=LMS_LOGIN_URL, library=LIBRARY_LOGIN_URL, fitness=FITNESS_LOGIN_URL,
                 gateway=WEBVPN_LOGIN_URL)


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
            cookie = Cookie(**{k:v for k,v in attrs.items() if k != "scope"})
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
        kwargs["timeout"] = kwargs.get("timeout") or (8, 20 if self.authenticating else getattr(self, "read_timeout", 20))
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
        if self.authenticating and urlsplit(response.url).hostname == "ncard.xjtu.edu.cn":
            if response.status_code == 401:
                raise expired()
            response.raise_for_status()
        # 体测登录回调和初始化也可能返回网关错误，优先保留 HTTP 状态，避免误判会话失效。
        if 500 <= response.status_code < 600 and FITNESS_HOST in (urlsplit(url).hostname, urlsplit(response.url).hostname):
            response.raise_for_status()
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


def require_terminal(message="请本人在交互终端运行 xjtu auth login。"):
    if not (sys.stdin and sys.stdin.isatty() and sys.stderr and sys.stderr.isatty()):
        raise CampusError("INTERACTION_REQUIRED", message, 3)


def read_captcha(driver):
    with TemporaryDirectory(prefix="xjtu-captcha-") as directory:
        image = Path(directory) / "captcha.jpg"
        driver.saveJCaptchaCode(str(image))
        return prompt(f"请打开 {image} 查看图形验证码并输入：")


def _wait_for_scan(driver, window, timeout=120):
    # 网络轮询不占用 Tk 主线程。只有主线程能决定是否提交扫码授权。
    events = Queue()
    stop = threading.Event()
    deadline = time.monotonic() + timeout

    def poll():
        while not stop.is_set() and time.monotonic() < deadline:
            try:
                result = driver.poll_qrcode_status()
            except requests.Timeout:
                stop.wait(0.1)
                continue
            except Exception as exc:
                events.put(exc)
                return
            events.put(result)
            if result.status not in {QRCodeLoginStatus.WAITING, QRCodeLoginStatus.SCANNED}:
                return
            stop.wait(1)

    worker = threading.Thread(target=poll, daemon=True)
    scanned = False
    worker.start()
    try:
        while (remaining := deadline - time.monotonic()) > 0:
            if window and not window.refresh(scanned, math.ceil(remaining)):
                raise CampusError("CANCELLED", "已取消扫码登录。", 130)
            try:
                result = events.get(timeout=min(remaining, 0.05 if window else 0.25))
            except Empty:
                continue
            if isinstance(result, Exception):
                raise result
            if result.status == QRCodeLoginStatus.AUTHORIZED:
                if window and not window.refresh(scanned, math.ceil(remaining)):
                    raise CampusError("CANCELLED", "已取消扫码登录。", 130)
                return result
            if result.status == QRCodeLoginStatus.CANCELLED:
                raise CampusError("CANCELLED", "已在手机取消登录。", 130)
            if result.status not in {QRCodeLoginStatus.WAITING, QRCodeLoginStatus.SCANNED}:
                raise CampusError("AUTH_FAILED", "二维码已失效或站点返回异常，请重新发起扫码。", 3)
            if result.status == QRCodeLoginStatus.SCANNED and not scanned:
                scanned = True
                print("已扫描，等待手机确认。", file=sys.stderr, flush=True)
        raise CampusError("AUTH_FAILED", "等待扫码超时，请重新登录。", 3)
    finally:
        stop.set()
        worker.join(timeout=1.2)


def scan(driver, opts):
    session = getattr(driver, "session", None)
    from_query = getattr(session, "for_query", False) is True
    if from_query and getattr(session, "scan_id", None):
        raise CampusError("INTERACTION_REQUIRED", "网关扫码后站点仍要求本人验证，本次查询不再申请二维码。", 3)
    no_display = "当前环境无法显示扫码窗口。请本人在本机交互终端运行相同的登录命令。"
    with ExitStack() as stack:
        window = qr_popup.open_window()
        if window:
            stack.callback(window.close)
        elif from_query:
            raise CampusError("INTERACTION_REQUIRED", "无法显示扫码窗口，请允许 Agent 在本人桌面运行。", 3)
        else:
            require_terminal(no_display)
        image = driver.get_qrcode_image()
        if window and window.show(image):
            print("请在本机扫码窗口中使用移动交通大学扫码，并在手机确认。", file=sys.stderr, flush=True)
        else:
            if window:
                stack.close()
                window = None
                if from_query:
                    raise CampusError("INTERACTION_REQUIRED", "扫码窗口显示失败，本次登录已停止。", 3)
                require_terminal(no_display)
            directory = stack.enter_context(TemporaryDirectory(prefix="xjtu-qr-"))
            path = Path(directory) / "login.png"
            path.write_bytes(image)
            print(f"请打开 {path}，使用移动交通大学扫码，并在手机确认。Ctrl+C 取消。", file=sys.stderr, flush=True)
        result = _wait_for_scan(driver, window)
    if hasattr(driver, "session"):
        driver.session.scan_id = credentials.fingerprint(result.user_id)
    return driver.login_qrcode(result.user_id, result.state_key, **opts)


def authorize(session, site, *, interactive=False, captcha=False, qr=False):
    gui = interactive and getattr(session, "gui", False)

    def challenge_code():
        if gui:
            return password_popup.ask("captcha", site, session.network, image=driver.getJCaptchaCode())[0]
        return read_captcha(driver)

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
        elif site == "card":
            session.headers.pop("Synjones-Auth", None)
            driver = CardLogin(CAMPUS_CARD_LOGIN_URL, session=session)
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
            state, detail = scan(driver, opts)
        elif interactive:
            if getattr(session, "pair", None):
                if getattr(session, "automatic", False) and getattr(session, "login_id", None):
                    raise expired()
                username, password = session.pair
            else:
                if gui:
                    username, password = password_popup.ask("password", site, session.network, remember=session.remember)
                else:
                    require_terminal()
                    username = prompt("校园统一认证账号：")
                    password = getpass("密码：", stream=sys.stderr)
                if getattr(session, "remember", False):
                    session.pair = (username, password)
            session.login_id = credentials.fingerprint(username)
            if not username or not password:
                raise CampusError("AUTH_FAILED", "账号或密码为空。", 3)
            challenge = challenge_code() if captcha else ""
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
            if getattr(session, "automatic", False) and state in (LoginState.REQUIRE_MFA, LoginState.REQUIRE_CAPTCHA):
                raise CampusError("INTERACTION_REQUIRED", "校方要求本人验证，请运行 xjtu auth login。", 3)
            if not interactive:
                raise expired()
            if state == LoginState.REQUIRE_MFA:
                if gui:
                    password_popup.ask("confirm", site, session.network)
                else:
                    require_terminal("校方要求短信验证，请本人在交互终端完成登录。")
                    if prompt("需要两步验证，发送短信验证码？[y/N] ").lower() != "y":
                        raise CampusError("CANCELLED", "已取消短信验证。", 130)
                detail.send_verify_code()
                code = password_popup.ask("sms", site, session.network)[0] if gui else getpass("短信验证码：", stream=sys.stderr)
                detail.verify_phone_code(code)
                state, detail = resume(**opts)
            elif state == LoginState.REQUIRE_CAPTCHA and not qr:
                state, detail = driver.login(jcaptcha=challenge_code(), **opts)
            elif state == LoginState.FAIL:
                if not getattr(session, "automatic", False) and not qr and "验证码" in str(detail) and "短信" not in str(detail):
                    state, detail = driver.login(jcaptcha=challenge_code(), **opts)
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
        page = VenueUtil.parse_page(session.get(VenueUtil.BASE_URL + "/web/index.html"))
        if not page.xpath('//input[(@id="userno" or @name="userno") and string-length(@value)>0]'):
            VenueUtil.check_booking_time(page)
            raise expired()
    elif site == "lms":
        LMSUtil(session).get_my_courses()
    elif site == "attendance":
        Attendance(session, session.role == "graduate").getFlowRecordWithPage(1, 1)
    elif site == "gateway":
        page = session.get(WEBVPN_LOGIN_URL).text
        if "西安交通大学WebVPN - 资源站点" not in page:
            if not any(marker in page for marker in ("登录已过期", "请重新登录", "登录已失效")):
                raise CampusError("UPSTREAM_FORMAT", "无法确认 WebVPN 的登录状态，请检查网关服务。", 4)
            raise expired()
    elif site == "library":
        page = session.get(LIBRARY_LOGIN_URL).text
        if not any(marker in page for marker in ("btn-group", "tab-select", "qseat", "座位", "scount")):
            raise CampusError("UPSTREAM_FORMAT", "图书馆未返回可核验的座位页面，请稍后再试。", 4)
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


def verify_library_gateway(session, profile):
    """在通过 WebVPN 访问图书馆前核验当前别名的网关。"""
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


def _select_login_network(args, account):
    if args.network is None:
        if args.service in state.DIRECT_ONLY:
            args.network = "direct"
        elif args.service != "library":
            args.network = account.get("network", "direct")
        elif args.qr or account.get("network") == "webvpn":
            args.network = "webvpn"
    if args.network == "webvpn" and args.service in state.DIRECT_ONLY:
        raise unavailable("此站点在上游仅支持直连。")
    if args.service == "library" and args.network != "webvpn":
        if can_reach_campus_network():
            args.network = "direct"
        elif args.network == "direct":
            raise webvpn_required(args.profile)
        else:
            args.network = "webvpn"
            print("未检测到校园网直连，改用 WebVPN。", file=sys.stderr)


def _verified(session, site):
    """仅明确的认证失效可以触发后续登录。超时、数据异常和权限错误直接上报。"""
    try:
        verify(session, site)
        return True
    except CampusError as exc:
        if exc.code != "AUTH_EXPIRED":
            raise
    except ServerError as exc:
        if str(exc.code) != "401":
            raise
    return False


def verified_gateway(session):
    """Return the live gateway cookies, including any rotated by verification."""
    if session.network != "webvpn" or "gateway" not in session.sites:
        return None
    session.gateway_login = True
    try:
        return session.snapshot() if _verified(session, "gateway") else None
    finally:
        session.gateway_login = False


def _resume(args, saved):
    version, role, data = saved
    with Session(role, state.select(data, args.service)) as session:
        if session.network == "webvpn":
            args.gateway = verified_gateway(session)
            if args.gateway is None:
                return False
        renew = args.service not in session.sites or not _verified(session, args.service)
        if renew:
            # 首次访问本站或站点票据失效，先用同一网络的 CAS 会话静默换票。
            try:
                authorize(session, args.service)
                verify(session, args.service)
            except CampusError as exc:
                if exc.code != "AUTH_EXPIRED":
                    raise
                if session.network == "direct":
                    return False
                # 网关仍然有效，站点需要独立验证时不要再申请网关二维码。
                if args.qr and args.service == "library":
                    raise CampusError("INTERACTION_REQUIRED", "WebVPN 已登录，图书馆仍需验证。请在个人终端去掉 --qr 使用密码登录。", 3) from None
                return False
        updated = state.updated(data, session, args.service)
        updated["identity"] = data.get("identity") or getattr(session, "verified_id", None)
        if not store.save(role, updated, previous=version, profile=args.profile, owner=args.owner):
            state.changed()
        if not getattr(args, "for_query", False):
            store.use(args.profile, args.network)
        return True


def validate_identity(profile, role, session):
    identity = getattr(session, "verified_id", None) or getattr(session, "login_id", None)
    if not identity and getattr(session, "scan_id", None):
        identity = session.scan_id
    for network in ("direct", "webvpn"):
        saved = store.read(profile=profile, network=network)
        if not saved:
            continue
        data = saved[2]
        known = data.get("identity")
        if not known and data.get("sites") and identity:
            if "academic" in data["sites"] and role == "undergrad":
                with Session(role, state.select(data, "academic")) as old:
                    _verified(old, "academic")
                    known = getattr(old, "verified_id", None)
            if not known:
                raise CampusError("IDENTITY_UNKNOWN", "旧会话无法核验账号，请使用新别名或先退出旧账号。", 3)
        if known and known != identity:
            raise CampusError("ACCOUNT_MISMATCH", "账号不一致，请使用独立别名登录。", 3)
        if not identity and data.get("sites") and session.sites:
            raise CampusError("IDENTITY_UNKNOWN", "无法核验账号，请使用独立别名。", 3)
    return identity


def _new_login(args):
    # 新登录完成前必须核对同一别名的另一份会话。如果它不可读，不浪费一次校方认证。
    other = "webvpn" if args.network == "direct" else "direct"
    store.read(profile=args.profile, network=other)
    path = args.env_file
    if not args.qr and not path and not args.pair and not args.gui:
        require_terminal()
    old = args.saved[2] if args.saved else {}
    initial = args.gateway or {"network": args.network, "ua": old.get("ua")}
    with Session(args.role, initial) as session:
        session.pair = credentials.read_file(path, args.fix_permissions) if path else args.pair
        session.remember = args.remember
        session.for_query = getattr(args, "for_query", False)
        # QR authentication can still require SMS confirmation in a non-TTY agent.
        session.gui = args.gui or session.for_query
        session.automatic = args.automatic
        if args.network == "webvpn" and args.gateway is None:
            session.gateway_login = True
            try:
                authorize(session, "gateway", interactive=True, captcha=args.captcha, qr=args.qr)
                verify(session, "gateway")
            finally:
                session.gateway_login = False
        if args.service == "library" and args.network == "webvpn" and args.qr:
            authorize(session, "library")
        else:
            authorize(session, args.service, interactive=True, captcha=args.captcha, qr=args.qr)
        verify(session, args.service)
        identity = validate_identity(args.profile, args.role, session)
        data = state.updated(old, session, args.service)
        if args.saved:
            data.setdefault("generation", args.saved[0])
        data.update(identity=identity, method="qr" if args.qr else "password")
        prior = store.provider(args.profile)
        binding = None
        if path or args.remember:
            if not session.pair or not getattr(session, "login_id", None):
                raise CampusError("AUTH_FAILED", "未验证密码，未启用自动恢复。", 3)
            binding = credentials.binding(session.pair, path)
        try:
            if args.automatic:
                if not store.save(args.role, data, previous=args.saved[0], profile=args.profile, owner=args.owner):
                    state.changed()
            else:
                store.save(args.role, data, profile=args.profile, owner=args.owner, provider=binding,
                           activate=not session.for_query)
        except BaseException:
            credentials.remove(binding)
            raise
        if binding:
            credentials.remove(prior)


def login(args):
    args.profile = args.profile or "default"
    args.automatic = False
    args.pair = None
    args.gateway = None
    fresh = args.force or args.remember or args.env_file
    with store.login_lock(args.profile, wait=0 if fresh else store.LOGIN_WAIT) as args.owner:
        account = store.account(args.profile) or {}
        args.role = args.role or account.get("role", "undergrad")
        if account and account["role"] != args.role:
            raise invalid("该别名已绑定其他身份，请为新身份使用不同别名。")
        _select_login_network(args, account)
        args.saved = store.read(profile=args.profile, network=args.network)
        if getattr(args, "for_query", False) and args.saved:
            # A logout may have occurred while waiting for the lock or on the alternate network.
            state.check_signed_out(args.saved[2], args.service)
        reused = bool(not fresh and args.saved and _resume(args, args.saved))
        if not reused:
            provider = store.provider(args.profile) if not fresh and not args.qr and not args.gui and args.saved else None
            if provider and not provider.get("paused"):
                recover(args.profile, args.service, args.network, args.saved, args.owner, gateway=args.gateway)
                store.use(args.profile, args.network)
            else:
                _new_login(args)
        return dict(session="saved", role=args.role, verified=True, service=args.service,
                    profile=args.profile, network=args.network, reused=reused)


def recover(profile, site, network, saved, owner, *, gateway=None):
    from types import SimpleNamespace
    config = store.provider(profile)
    if not config or config.get("paused"):
        raise expired()
    try:
        args = SimpleNamespace(profile=profile, service=site, network=network, role=saved[1],
                               automatic=True, pair=credentials.load(config), owner=owner, saved=saved, gateway=gateway,
                               captcha=False, qr=False, gui=False, env_file=None, remember=False)
        _new_login(args)
    except CampusError as exc:
        if exc.code in {"AUTH_FAILED", "ACCOUNT_MISMATCH", "INTERACTION_REQUIRED"}:
            store.pause(profile)
        raise
    return store.read(profile=profile, network=network)
