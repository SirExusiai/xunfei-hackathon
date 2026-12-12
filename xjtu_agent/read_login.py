"""A local, interactive recovery budget shared by all reads in one CLI invocation."""

import os

from . import store
from .core import CampusError, invalid
from .session_state import login_method, service_for, PREFER_DIRECT, DIRECT_ONLY


READS = {
    "schedule", "terms", "exams", "grades", "grade_summary", "attendance", "records", "classrooms",
    "courses", "assignments", "assignment", "replays", "tracks", "evaluations",
    "booking", "campus", "areas", "seats", "availability", "layout", "venues", "slots", "orders",
    "balance", "transactions", "years", "fitness_scores",
}
GROUPS = {"agenda", "today", "todo", "study_space", "attendance_summary", "card_summary"}


class ReadLogin:
    def __init__(self, parser, args):
        if (args.operation not in READS | GROUPS or getattr(args, "export_svg", None)
                or getattr(args, "export_ics", None)):
            raise invalid("--auto-login 仅支持个人只读查询，不能用于办理、下载或导出。")
        self.parser = parser
        self.used = False
        self.profile = args.profile

    def query(self, args, request):
        if args.operation not in READS or (args.operation == "classrooms" and args.source == "public"):
            return request(args)
        if self.profile:
            args.profile = self.profile
        try:
            return request(args)
        except CampusError as exc:
            if self.used or exc.guidance.get("login_blocked"):
                raise
            vpn = exc.code == "WEBVPN_REQUIRED" or (
                exc.code == "NETWORK_ERROR" and getattr(exc, "retry_network", None) == "webvpn"
            )
            if (vpn and args.network == "direct") or (not vpn and exc.code not in {"AUTH_REQUIRED", "AUTH_EXPIRED"}):
                raise
        finally:
            # Pin the resolved account even when a separate process switches the active profile.
            self.profile = args.profile or "default"

        if (os.name == "nt" and not os.environ.get("XJTU_STATE_DIR")
                and any(part.lower().startswith("#!sandbox.") for part in store.directory().parts)):
            error = CampusError("STATE_ERROR", "当前进程使用隔离会话目录。请授权在本人桌面运行原查询。", 6)
            error.guidance["reason"] = "ISOLATED_SESSION"
            raise error

        site = service_for(args.operation, args)
        network = "webvpn" if vpn else args.network
        if not network:
            if site in DIRECT_ONLY | PREFER_DIRECT:
                network = "direct"
            elif getattr(args, "selected_network", None) == "webvpn":
                network = "webvpn"
            else:
                from .auth import can_reach_campus_network
                network = "direct" if can_reach_campus_network() else "webvpn"
        args.profile, args.network, args.selected_network = self.profile, network, network
        # Build a fresh login from trusted local routing, never from a remote error message.
        login = self.parser.parse_args(["auth", "login", "--service", site, login_method(site, network)])
        login.profile, login.network, login.for_query = self.profile, network, True
        self.used = True
        try:
            request(login)
            return request(args)
        except CampusError as exc:
            exc.guidance["login_attempted"] = True
            raise
