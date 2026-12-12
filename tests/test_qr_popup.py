"""扫码登录离线回放。CI 不需要桌面、手机、学校账号或真实二维码。"""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from test_extensions import ExtensionCase
from test_live import LIVE, reply
from xjtu_agent import qr_popup, store
from xjtu_agent.cli import main
from xjtu_agent.core import CampusError

if LIVE:
    import requests
    from xjtu_agent import auth
    from xjtu_agent.auth import QRCodeLoginStatus as Status


@unittest.skipUnless(LIVE, "需要真实适配器依赖")
class QRPopupTests(ExtensionCase):
    def setUp(self):
        super().setUp()
        self.window = Mock(spec=qr_popup.QRWindow)
        self.window.show.return_value = True
        self.window.refresh.return_value = True
        self.open = self.enterContext(patch.object(qr_popup, "open_window", return_value=self.window))
        self.enterContext(patch("sys.stdin", None))
        self.log = self.enterContext(redirect_stderr(io.StringIO()))
        self.driver = Mock()
        self.driver.get_qrcode_image.return_value = b"fixture-image"

    def test_gui_challenges_and_sms_consent(self):
        self.driver._already_authenticated_response = self.driver._safety_verify_response = None
        mfa = Mock()
        state = auth.LoginState
        self.enterContext(patch.object(auth, "NewLogin", return_value=self.driver))
        with auth.Session("undergrad", {"ua": "fixture"}) as session:
            session.gui, session.remember = True, False
            self.driver.login.side_effect = [(state.REQUIRE_MFA, mfa)]
            cancel = CampusError("CANCELLED", "取消", 130)
            with patch.object(auth.password_popup, "ask", side_effect=[("demo", "pw"), cancel]):
                with self.assertRaises(CampusError):
                    auth.authorize(session, "academic", interactive=True)
            mfa.send_verify_code.assert_not_called()
            self.driver.login.side_effect = [(state.REQUIRE_CAPTCHA, None), (state.REQUIRE_MFA, mfa),
                                             (state.SUCCESS, None)]
            with patch.object(auth.password_popup, "ask",
                              side_effect=[("demo", "pw"), ("abcd",), (), ("000000",)]) as ask:
                auth.authorize(session, "academic", interactive=True)
            self.assertEqual([c.args[0] for c in ask.call_args_list], ["password", "captcha", "confirm", "sms"])
            self.assertEqual(self.driver.login.call_args_list[-2].kwargs["jcaptcha"], "abcd")
            mfa.send_verify_code.assert_called_once()
            mfa.verify_phone_code.assert_called_once_with("000000")

    def test_agent_without_tty_scans_gateway_once_and_saves_verified_library(self):
        self._replay_gateway(auto=False)

    def test_read_login_without_tty_scans_then_returns_booking_and_reuses(self):
        self._replay_gateway(auto=True)

    def _replay_gateway(self, auto):
        cas = "https://login.xjtu.edu.cn/cas/login"
        target = auth.vpn_url(auth.LIBRARY_LOGIN_URL)
        statuses = iter(["2", "3"])
        seen = []

        def respond(req, **opts):
            path = urlsplit(req.url).path
            seen.append(path)
            if req.url == auth.WEBVPN_LOGIN_URL:
                if len(seen) == 1:
                    return reply(req, '<input name="execution" value="e">', cas)
                return reply(req, "西安交通大学WebVPN - 资源站点")
            if path.endswith("/qrcode"):
                return reply(req, "fixture-image")
            if path.endswith("/comet"):
                return reply(req, {"code": 0, "data": {"stateKey": "fixture-key",
                             "qrCode": {"status": next(statuses), "userId": "fixture-user"}}})
            if req.url == cas and req.method == "POST":
                self.window.close.assert_called_once()
                return reply(req, "成功")
            if req.url == target:
                return reply(req, "<html>图书馆座位</html>")
            self.fail("非预期请求")

        with patch.object(requests.adapters.HTTPAdapter, "send", side_effect=respond), \
                patch.object(auth, "TemporaryDirectory", side_effect=AssertionError("桌面模式不应写二维码文件")), \
                redirect_stdout(io.StringIO()) as out:
            if auto:
                cmd = "library booking --auto-login --profile A --network webvpn".split()
                with patch("xjtu_agent.live.LiveCampus.booking", return_value={"seat": "A01"}) as booking:
                    rc = main([*cmd, "--json"])
                    again = self.invoke(cmd)
                    self.assertEqual(booking.call_count, 2, out.getvalue())
            else:
                rc = main("auth login --profile A --service library --qr --json".split())
                again = self.invoke("auth login --profile A --service library --qr".split())
        self.assertEqual(rc, 0, out.getvalue())
        if auto:
            self.assertEqual(json.loads(out.getvalue())["data"], {"seat": "A01"})
            self.assertEqual(again["data"], {"seat": "A01"})
        else:
            self.assertTrue(json.loads(out.getvalue())["data"]["verified"])
            self.assertFalse(json.loads(out.getvalue())["data"]["reused"])
            self.assertTrue(again["data"]["reused"])
        self.assertEqual(store.read(profile="A")[2]["sites"], ["gateway", "library"])
        self.open.assert_called_once()
        self.window.show.assert_called_once_with(b"fixture-image")
        self.assertTrue(any(call.args[0] for call in self.window.refresh.call_args_list))
        self.assertEqual(seen.count("/cas/qr/qrcode"), 1)
        for value in ("fixture-image", "fixture-key", "fixture-user", "login.png"):
            self.assertNotIn(value, out.getvalue() + self.log.getvalue())

    def test_close_discards_authorization(self):
        self.window.refresh.return_value = False
        self.driver.poll_qrcode_status.return_value = SimpleNamespace(status=Status.AUTHORIZED)
        with self.assertRaises(CampusError) as error:
            auth.scan(self.driver, {})
        self.assertEqual(error.exception.exit_code, 130)
        self.window.close.assert_called_once()
        self.driver.login_qrcode.assert_not_called()

    def test_phone_cancel_expiry_and_network_error_close_window(self):
        for result, expected in [(SimpleNamespace(status=Status.CANCELLED), 130),
                                 (SimpleNamespace(status=Status.EXPIRED), 3),
                                 (requests.ConnectionError(), 4)]:
            with self.subTest(result=result):
                self.window.reset_mock()
                self.driver.reset_mock()
                self.driver.poll_qrcode_status.side_effect = [result]
                with patch.object(auth, "NewQRCodeLogin", return_value=self.driver):
                    self.driver._already_authenticated_response = None
                    self.driver._safety_verify_response = None
                    self.invoke(["auth", "login", "--qr"], expected)
                self.driver.get_qrcode_image.assert_called_once()
                self.driver.login_qrcode.assert_not_called()
                self.window.close.assert_called_once()
                self.assertIsNone(store.read())

    def test_timeout_closes_without_renewing(self):
        wait = auth._wait_for_scan
        self.driver.poll_qrcode_status.return_value = SimpleNamespace(status=Status.WAITING)
        with patch.object(auth, "_wait_for_scan", side_effect=lambda d, w: wait(d, w, timeout=0.02)), \
                self.assertRaises(CampusError) as error:
            auth.scan(self.driver, {})
        self.assertEqual(error.exception.code, "AUTH_FAILED")
        self.window.close.assert_called_once()
        self.driver.get_qrcode_image.assert_called_once()
        self.driver.login_qrcode.assert_not_called()

    def test_headless_agent_never_requests_qr(self):
        self.open.return_value = None
        with self.assertRaises(CampusError) as error:
            auth.scan(self.driver, {})
        self.assertEqual(error.exception.code, "INTERACTION_REQUIRED")
        self.driver.get_qrcode_image.assert_not_called()

    def test_image_display_failure_falls_back_without_new_code(self):
        self.window.show.return_value = False
        self.driver.poll_qrcode_status.return_value = SimpleNamespace(status=Status.CANCELLED)
        with patch.object(auth, "require_terminal"), self.assertRaises(CampusError):
            auth.scan(self.driver, {})
        self.driver.get_qrcode_image.assert_called_once()
        self.window.close.assert_called_once()
        path = self.log.getvalue().split("请打开 ")[1].split("，")[0]
        self.assertFalse(Path(path).exists())

    def test_no_terminal_password_and_mfa_still_require_personal_terminal(self):
        with patch.object(auth, "authorize") as grant:
            self.assertEqual(self.invoke(["auth", "login"], 3)["error"]["code"], "INTERACTION_REQUIRED")
            grant.assert_not_called()
        self.driver._already_authenticated_response = None
        self.driver._safety_verify_response = None
        mfa = Mock()
        with patch.object(auth, "NewQRCodeLogin", return_value=self.driver), \
                patch.object(auth, "scan", return_value=(auth.LoginState.REQUIRE_MFA, mfa)):
            result = self.invoke(["auth", "login", "--qr"], 3)
            self.assertEqual(result["error"]["code"], "INTERACTION_REQUIRED")
        mfa.send_verify_code.assert_not_called()
        self.assertIsNone(store.read())
