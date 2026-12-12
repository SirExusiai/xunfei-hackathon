"""Split a network snapshot into shared SSO and independent service state."""

from .core import clock, CampusError

HOSTS = {
    "academic": ("jwxt", "gmis"),
    "attendance": ("bk-kq", "yjs-kq"),
    "lms": ("lms", "rms-v5", "identity1"),
    "fitness": ("tyxylp",),
    "card": ("ncard",),
    "qms": ("qms",),
    "venue": ("202.117.17.144",),
    "library": ("rg.lib",),
}
FIELDS = {"attendance": "attendance_token", "card": "card_token", "fitness": "fitness_referer"}
DIRECT_ONLY = {"card", "fitness", "venue"}
# 上游这三个站点默认不因校外环境切换 WebVPN，但允许显式选网。
PREFER_DIRECT = {"academic", "qms", "lms"}


def service_for(operation, args):
    """业务请求和未登录提示共用同一份站点路由，无需先加载网络依赖。"""
    if operation == "check":
        return args.service
    if operation in {"assignments", "courses", "assignment", "attachment", "replays", "tracks",
                     "recording", "archive", "homework_submit"}:
        return "lms"
    if operation in {"attendance", "terms", "records", "attendance_summary"} or (
        operation == "schedule" and args.source == "attendance"
    ):
        return "attendance"
    if operation in {"balance", "transactions", "recharge", "card_summary"}:
        return "card"
    if operation in {"years", "fitness_scores"}:
        return "fitness"
    if operation in {"availability", "areas", "seats", "booking", "reserve", "cancel_seat",
                     "library_manage", "campus", "set_campus", "layout"}:
        return "library"
    if operation in {"evaluations", "evaluate", "preview"}:
        return "qms"
    if operation in {"venues", "slots", "orders", "venue_book", "venue_pay", "venue_cancel"}:
        return "venue"
    return "academic"


def login_method(site, network):
    return "--gui" if site in DIRECT_ONLY or (site == "library" and network == "direct") else "--qr"


def check_signed_out(data, site):
    if site in data.get("blocked", []):
        error = CampusError("AUTH_REQUIRED", f"已退出该站点，请运行 xjtu auth login --service {site}。", 3)
        error.guidance["login_blocked"] = True
        raise error


def auth_guidance(args, code):
    """只描述如何核对、登录失败站点，由本人同意后再打开本机窗口。"""
    if code not in {"AUTH_REQUIRED", "AUTH_EXPIRED", "WEBVPN_REQUIRED"}:
        return {}
    site = service_for(args.operation, args)
    network = "webvpn" if code == "WEBVPN_REQUIRED" else getattr(args, "selected_network", None) or args.network
    if network is None and site in PREFER_DIRECT | DIRECT_ONLY:
        network = "direct"
    scope = [f"--profile={args.profile}"] if args.profile else []
    if network:
        scope.append(f"--network={network}")
    method = login_method(site, network)
    return dict(auth_service=site, auth_status_args=["auth", "status", "--json", *scope],
                auth_login_args=["auth", "login", "--service", site, *scope, method, "--json"])


def scope(cookie):
    host = cookie["domain"].lstrip(".").removesuffix(".xjtu.edu.cn")
    if host == "webvpn":
        from .upstream.auth.vpn import getCiphertext

        path = cookie["path"]
        for site, names in HOSTS.items():
            if any(getCiphertext(n + ".xjtu.edu.cn") in path for n in names):
                return site
        return "shared"
    if host in ("org", "login"):
        return "shared"
    return next((k for k, names in HOSTS.items() if host in names), None)


def select(data, site):
    if not data.get("scoped"):
        return data
    view = dict(data)
    view["cookies"] = [c for c in data["cookies"] if c["scope"] in ("shared", site)]
    view["cookies"] = [{k: v for k, v in c.items() if k != "scope"} for c in view["cookies"]]
    for other, field in FIELDS.items():
        if other != site:
            view.pop(field, None)
    return view


def drop(data, site):
    result = dict(data)
    result["cookies"] = [c for c in data.get("cookies", []) if (c.get("scope") or scope(c)) != site]
    result["sites"] = sorted(set(data.get("sites", [])) - {site})
    result["blocked"] = sorted(set(data.get("blocked", [])) | {site})
    result["checked"] = {k: v for k, v in data.get("checked", {}).items() if k != site}
    if site in FIELDS:
        result.pop(FIELDS[site], None)
    return result


def updated(old, session, site):
    new = session.snapshot()
    # Retain service cookies only for the same account. Replace the shared
    # cookie jar as a unit, including removals and expirations.
    retained = [
        dict(c, scope=label)
        for c in old.get("cookies", [])
        if (label := c.get("scope") or scope(c)) not in (None, site, "shared")
    ]
    cookies = [dict(c, scope=scope(c) or site) for c in new["cookies"]]
    unique = {(c["domain"], c["path"], c["name"]): c for c in retained + cookies}
    new.update(
        scoped=True,
        cookies=list(unique.values()),
        sites=sorted(set(old.get("sites", [])) | set(new["sites"]) | {site}),
        blocked=sorted(set(old.get("blocked", [])) - {site}),
        checked={**old.get("checked", {}), site: clock().isoformat()},
        identity=old.get("identity"),
        method=old.get("method"),
    )
    if "generation" in old:
        new["generation"] = old["generation"]
    if getattr(session, "academic_term", None):
        new["term"] = session.academic_term
        new["term_date"] = clock().date().isoformat()
    elif old.get("term"):
        new.update(term=old["term"], term_date=old.get("term_date"))
    verified = getattr(session, "verified_id", None)
    if verified and new["identity"] and new["identity"] != verified:
        raise CampusError("ACCOUNT_MISMATCH", "教务核验账号不一致，请使用独立别名。", 3)
    if verified:
        new["identity"] = verified
    for other, field in FIELDS.items():
        if site != other and old.get(field):
            new[field] = old[field]
    return new


def changed():
    raise CampusError("SESSION_CHANGED", "账号或会话已变更，请核对后再查询。", 3)
