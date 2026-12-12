"""校园卡单点认证及本人补登录。只用临时数据库和合成 HTTP 响应。"""
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

from test_extensions import ExtensionCase
from test_live import LIVE, reply
from xjtu_agent import store

if LIVE:
    import requests
    from xjtu_agent import auth


class CardGuidance(ExtensionCase):
    def test_missing_session_and_unsupported_login(self):
        for cmd, code in (
            ("card balance", 3), ("card transactions", 3),
            ("auth status --service card --check", 3),
            ("auth login --service card --qr", 5),
            ("--network webvpn card balance", 5),
        ):
            with self.subTest(cmd=cmd):
                err = self.invoke(["--profile", "本科", *cmd.split()], code)["error"]
                self.assertIn("xjtu auth login --service card", err["message"])
                self.assertIn("--profile=本科", err["message"])
                self.assertIn("--network direct", err["message"])
                self.assertNotIn("--qr", err["message"])


@unittest.skipUnless(LIVE, "需要真实适配器依赖")
class CardAuth(ExtensionCase):
    CAS = "https://login.xjtu.edu.cn/cas/login"
    CALLBACK = "https://ncard.xjtu.edu.cn/redirect?ticket=fixture-ticket"

    def setUp(self):
        super().setUp()
        self.entries = 0
        self.exchanges = 0
        self.queries = 0
        self.entry = "ticket"
        self.exchange_status = 200
        self.card_error = None
        self.enterContext(patch.object(requests.adapters.HTTPAdapter, "send", side_effect=self.respond))

    def save(self, **data):
        with auth.Session("undergrad", {"ua": "fixture", "sites": ["academic"], **data}) as s:
            store.save(s.role, s.snapshot(), profile="本科")
        return store.read()

    def respond(self, req, **kwargs):
        if req.url.endswith("/home/currentUser.do"):
            self.assertNotIn("Synjones-Auth", req.headers)
            groups = [{"roleId": "1", "roleName": "学生", "currentRole": True}]
            return reply(req, {"code": "0", "datas": {"userId": "fixture-user", "userGroups": groups}})
        if req.url == auth.CAMPUS_CARD_LOGIN_URL:
            self.entries += 1
            self.assertNotIn("Synjones-Auth", req.headers)
            if self.entry == "timeout":
                raise requests.Timeout()
            if self.entry == "password":
                return reply(req, '<input name="execution" value="fixture">', self.CAS)
            if self.entry == "ticket" and self.entries == 1:
                return reply(req, "ok", self.CALLBACK)
            if self.entry == "later" and self.entries == 3:
                return reply(req, "ok", self.CALLBACK)
            return reply(req, "no ticket")
        if req.url.endswith("/mfa/detect"):
            return reply(req, {"data": {"state": "fixture", "need": False}})
        if req.url == self.CAS and req.method == "POST":
            return reply(req, "ok", self.CALLBACK)
        if req.url == auth.CardLaunch.TOKEN_URL:
            self.exchanges += 1
            self.assertEqual(parse_qs(req.body)["username"], ["fixture-ticket"])
            return reply(req, {"access_token": "fixture-token"}, status=self.exchange_status)
        if req.url == auth.CardLaunch.USER_URL:
            return reply(req, {"code": 200, "data": {"name": "fixture-name", "sno": "fixture-id", "cardAccount": "1"}})
        if "/tsm/queryCard?" in req.url:
            self.queries += 1
            if self.card_error:
                return reply(req, self.card_error)
            self.assertEqual(req.headers.get("Synjones-Auth"), "bearer fixture-token")
            return reply(req, {"code": 200, "data": {"card": [{"elec_accamt": 0, "unsettle_amount": 0}]}})
        self.fail("非预期的请求")

    def test_first_callback_ticket_and_reuse(self):
        self.save()
        for _ in range(2):
            result = self.invoke(["card", "balance"])
            self.assertEqual(result["data"]["balance_cents"], 0)
            self.assertNotIn("fixture", str(result))
        self.assertEqual((self.entries, self.exchanges, self.queries), (1, 1, 2))
        self.assertEqual(store.read()[2]["sites"], ["academic", "card"])

    def test_delayed_ticket(self):
        self.save()
        self.entry = "later"
        self.invoke(["card", "balance"])
        self.assertEqual((self.entries, self.exchanges, self.queries), (3, 1, 1))

    def test_exchange_failure_is_not_replayed(self):
        saved = self.save()
        self.exchange_status = 502
        err = self.invoke(["card", "balance"], 4)["error"]
        self.assertEqual(err["code"], "UPSTREAM_ERROR")
        self.assertNotIn("auth login", err["message"])
        self.assertEqual((self.entries, self.exchanges, self.queries), (1, 1, 0))
        self.assertEqual(store.read(), saved)

    def test_no_terminal_or_failed_verification_preserves_session(self):
        saved = self.save()
        self.entry = "password"
        cmd = "auth login --service card --profile=本科".split()
        err = self.invoke(cmd, 3)["error"]
        self.assertEqual(err["code"], "INTERACTION_REQUIRED")
        self.assertIn("--service card", err["message"])
        self.assertEqual(store.read(), saved)
        self.entry = "ticket"
        self.entries = 0
        self.card_error = {"code": "401", "message": "fixture-private"}
        err = self.invoke(cmd, 3)["error"]
        self.assertEqual(err["code"], "AUTH_EXPIRED")
        self.assertIn("--service card", err["message"])
        self.assertEqual(store.read(), saved)

    def test_interactive_card_login_then_balance(self):
        saved = self.save()
        self.assertTrue(self.invoke("auth status --check --service academic".split())["data"]["verified"])
        self.entry = "password"
        error = self.invoke(["card", "balance"], 3)["error"]
        self.assertEqual(error["code"], "AUTH_EXPIRED")
        self.assertEqual(error["auth_status_args"], ["auth", "status", "--json", "--profile=本科", "--network=direct"])
        self.assertIn("xjtu auth login --service card", error["message"])
        self.assertIn("--profile=本科", error["message"])
        self.assertEqual(store.read(), saved)
        with patch.object(auth, "require_terminal"), patch.object(auth, "prompt", return_value="fixture-user"), \
                patch.object(auth, "getpass", return_value="fixture-password"), \
                patch.object(auth.NewLogin, "encrypt_password", return_value="encrypted"):
            login = self.invoke("auth login --service card --network direct --profile=本科".split())
        self.assertTrue(login["data"]["verified"])
        self.assertNotIn("fixture", str(login))
        self.assertEqual(self.queries, 1)
        self.assertEqual(self.invoke(["card", "balance"])["data"]["balance_cents"], 0)
        self.assertEqual((self.exchanges, self.queries), (1, 2))

    def test_gui_card_password_no_terminal_or_persistence(self):
        self.entry = "password"
        cmd = "auth login --service card --gui".split()
        with patch("sys.stdin", None), patch.object(auth.password_popup, "ask",
                return_value=("fixture-user", "fixture-password")) as ask, \
                patch.object(auth.NewLogin, "encrypt_password", return_value="encrypted"):
            result = self.invoke(cmd)
            self.assertTrue(result["data"]["verified"])
            self.assertTrue(self.invoke(cmd)["data"]["reused"])
            ask.assert_called_once_with("password", "card", "direct", remember=False)
        self.assertNotIn("fixture-password", str((result, store.read())))
        self.assertIsNone(store.provider("default"))

    def test_gui_failure_preserves_login(self):
        saved = self.save()
        self.entry = "password"
        cmd = "auth login --profile 本科 --service card --gui --force".split()
        for option in (["--qr"], ["--env-file", "unused"]):
            self.invoke(cmd + option, 2)
        with patch.object(auth.password_popup, "ask", side_effect=auth.CampusError("CANCELLED", "取消", 130)):
            self.invoke(cmd, 130)
        with patch.dict("sys.modules", tkinter=None):
            self.assertIn("Tkinter", self.invoke(cmd, 3)["error"]["message"])
        self.assertEqual(store.read(), saved)
        self.assertEqual(self.exchanges, 0)

    def test_expiry_messages_do_not_disclose_server_response(self):
        for message in ("未登录", "已在其他设备登录"):
            with self.subTest(message=message):
                saved = self.save(sites=["academic", "card"], card_token="bearer old")
                self.card_error = {"code": 500, "message": message + " fixture-private"}
                self.entry = "password"
                err = self.invoke(["card", "balance"], 3)["error"]
                self.assertEqual(err["code"], "AUTH_EXPIRED")
                self.assertIn("--service card", err["message"])
                self.assertNotIn("fixture", str(err))
                self.assertEqual(store.read(), saved)

    def test_no_ticket_and_timeout(self):
        saved = self.save()
        self.entry = "missing"
        err = self.invoke(["card", "balance"], 3)["error"]
        self.assertIn("--service card", err["message"])
        self.entry = "timeout"
        self.assertEqual(self.invoke(["card", "balance"], 4)["error"]["code"], "NETWORK_ERROR")
        self.assertEqual(store.read(), saved)
