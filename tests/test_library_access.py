"""图书馆网络判断、网关复核和业务隔离，全部使用本地响应。"""
import threading
import unittest
from unittest.mock import patch

from test_extensions import ExtensionCase
from test_live import LIVE, reply
from xjtu_agent import store

if LIVE:
    import requests
    from xjtu_agent import auth


@unittest.skipUnless(LIVE, "需要真实适配器依赖")
class LibraryAccess(ExtensionCase):
    def save(self, network="direct", sites=("library",), profile="A"):
        with auth.Session("undergrad", dict(network=network, sites=sites, ua="fixture")) as session:
            store.save("undergrad", session.snapshot(), profile=profile)

    def transport(self, fn):
        return self.enterContext(patch.object(requests.adapters.HTTPAdapter, "send", side_effect=fn))

    def test_off_campus_requires_vpn_before_any_library_operation(self):
        self.save()
        original = store.read(profile="A")
        self.save("webvpn", ["gateway", "library"], profile="B")
        transport = self.transport(requests.ConnectTimeout())
        for command in (
            "library booking", "library campus", "library areas --floor xingqing2floor",
            "library seats --area east1", "library layout --area east1", "library manage",
            "library reserve --area east1 --seat A01 --confirm", "library cancel --seat A01 --confirm",
            "library set-campus east --confirm", "auth status --check --service library",
        ):
            with self.subTest(command=command):
                transport.reset_mock()
                error = self.invoke(["--profile", "A", *command.split()], 3)["error"]
                self.assertEqual(error["code"], "WEBVPN_REQUIRED")
                self.assertIn("--profile=A", error["message"])
                self.assertIn("--network webvpn", error["message"])
                transport.assert_called_once()
                request = transport.call_args.args[0]
                self.assertEqual(request.url, auth.ATTENDANCE_WEBVPN_URL)
                self.assertNotIn("Cookie", request.headers)
                self.assertNotIn("Authorization", request.headers)
        self.assertEqual(store.read(profile="A"), original)
        self.assertEqual(store.read()[2]["network"], "webvpn")

    def test_campus_probe_is_anonymous_and_rechecked_after_network_change(self):
        self.save()
        seen = []

        def respond(req, **kwargs):
            seen.append(req.url)
            if req.url == auth.ATTENDANCE_WEBVPN_URL:
                r = reply(req, "", status=302)
                host = "login.xjtu.edu.cn" if len(seen) == 1 else "portal.example.invalid"
                r.headers["Location"] = f"https://{host}/cas/login"
                return r
            return reply(req, "<p>暂无入馆申请</p>")

        self.transport(respond)
        self.assertIsNone(self.invoke(["library", "booking"])["data"])
        error = self.invoke(["library", "booking"], 3)["error"]
        self.assertEqual(error["code"], "WEBVPN_REQUIRED")
        self.assertEqual(seen, [auth.ATTENDANCE_WEBVPN_URL, "http://rg.lib.xjtu.edu.cn:8086/my/",
                                auth.ATTENDANCE_WEBVPN_URL])

    def test_probe_has_total_time_limit(self):
        done = threading.Event()
        try:
            with patch.object(auth, "_probe_campus", side_effect=lambda: done.wait(2)):
                self.assertFalse(auth.can_reach_campus_network(timeout=0.02))
        finally:
            done.set()

    def test_gateway_failure_stops_before_writes_or_site_login(self):
        self.save("webvpn", ["gateway", "library"])
        failures = iter(["<html>登录已过期</html>", requests.Timeout()])

        def respond(req, **kwargs):
            self.assertEqual(req.url, auth.WEBVPN_LOGIN_URL)
            result = next(failures)
            if isinstance(result, Exception):
                raise result
            return reply(req, result)

        transport = self.transport(respond)
        cmd = "--profile A library cancel --seat A01 --confirm".split()
        error = self.invoke(cmd, 3)["error"]
        self.assertEqual(error["code"], "AUTH_EXPIRED")
        self.assertIn("--profile=A", error["message"])
        self.assertEqual(self.invoke(cmd, 4)["error"]["code"], "NETWORK_ERROR")
        self.save("webvpn", ["library"])
        self.assertEqual(self.invoke(cmd, 3)["error"]["code"], "WEBVPN_REQUIRED")
        self.assertEqual(transport.call_count, 2)

    def test_password_login_selects_route_before_cas(self):
        cases = [(True, "direct", ["library"]), (False, "webvpn", ["gateway", "library"])]
        for on_campus, route, sites in cases:
            with self.subTest(route=route), patch.object(auth, "require_terminal"), \
                    patch.object(auth, "can_reach_campus_network", return_value=on_campus), \
                    patch.object(auth, "authorize") as authorize, patch.object(auth, "verify") as verify:
                args = ["auth", "login", "--service", "library", "--profile", route]
                if not on_campus:
                    self.assertEqual(self.invoke([*args, "--network", "direct"], 3)["error"]["code"],
                                     "WEBVPN_REQUIRED")
                    authorize.assert_not_called()
                    verify.assert_not_called()
                self.assertEqual(self.invoke(args)["data"]["network"], route)
                self.assertEqual([call.args[1] for call in authorize.call_args_list], sites)
                self.assertEqual([call.args[1] for call in verify.call_args_list], sites)

    def test_local_and_mock_commands_do_not_probe(self):
        transport = self.transport(AssertionError("不应联网"))
        self.invoke(["library", "floors"])
        self.invoke(["--mock", "library", "booking"])
        error = self.invoke(["library", "booking"], 3)["error"]
        self.assertIn("--service library", error["message"])
        transport.assert_not_called()
