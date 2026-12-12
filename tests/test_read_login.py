"""No real credentials, sockets, windows or campus actions."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_extensions import ExtensionCase
from test_live import LIVE
from xjtu_agent import cli, store
from xjtu_agent.core import CampusError


class LoginGuard(ExtensionCase):
    def test_opt_in_only_and_no_write_or_export(self):
        with patch.object(cli, "_request", side_effect=AssertionError):
            for cmd in ("auth login --qr", "auth logout", "lms assignments submit 12 --file f --preview",
                        "library cancel --seat A02 --preview", "agenda --export-ics test.ics",
                        "classrooms search --campus 兴庆校区 --section 3 --export-svg test.svg"):
                with self.subTest(cmd=cmd):
                    err = self.invoke(["--auto-login", *cmd.split()], 2)["error"]
                    self.assertEqual(err["code"], "INVALID_ARGUMENT")
            self.assertTrue(self.invoke(["--mock", "agenda", "--auto-login", "--next-week"])["ok"])
        self.assertEqual(self.invoke(["exams", "list"], 3)["error"]["code"], "AUTH_REQUIRED")

    def test_state_and_public_data_never_launch_login(self):
        for cmd, code in (("exams list", "STATE_ERROR"),
                          ("classrooms search --campus 兴庆校区 --section 3 --source public", "AUTH_REQUIRED")):
            with patch.object(cli, "_request", side_effect=CampusError(code, "fixture", 3)) as request:
                self.assertEqual(self.invoke(["--auto-login", *cmd.split()], 3)["error"]["code"], code)
                request.assert_called_once()

    def test_permission_error_is_actionable_without_leaking_private_path(self):
        with patch.object(store, "selected_session", side_effect=PermissionError("private-path")) as selected:
            result = self.invoke(["--auto-login", "exams", "list"], 6)
            selected.assert_called_once()
            self.assertEqual(result["error"]["reason"], "PERMISSION_DENIED")
            self.assertNotIn("private-path", str(result))
            self.assertNotIn("auth_login_args", result["error"])

    def test_cancel_and_repeated_expiry_do_not_loop(self):
        expired = CampusError("AUTH_EXPIRED", "fixture", 3)
        for error in (CampusError("CANCELLED", "fixture", 130), expired):
            calls = [expired, error] if error.exit_code == 130 else [expired, {}, expired]
            with patch.object(cli, "_request", side_effect=calls) as request:
                reply = self.invoke(["exams", "list", "--auto-login"], error.exit_code)
                self.assertTrue(reply["error"]["login_attempted"])
                self.assertEqual(request.call_count, len(calls))
                self.assertEqual(request.call_args_list[1].args[0].service, "academic")

    def test_partial_agenda_prompts_only_once(self):
        def missing(args):
            if args.operation == "login":
                raise CampusError("INTERACTION_REQUIRED", "fixture", 3)
            raise CampusError("AUTH_REQUIRED", "fixture", 3)

        with patch.object(cli, "_request", side_effect=missing) as request:
            reply = self.invoke(["--auto-login", "agenda", "--next-week"])
            self.assertEqual([c.args[0].operation for c in request.call_args_list],
                             ["assignments", "login", "schedule", "exams"])
            self.assertEqual(len(reply["data"]["errors"]), 3)
            self.assertTrue(reply["data"]["errors"][0]["login_attempted"])

    def test_unsolicited_account_switch_is_not_persisted(self):
        store.save("undergrad", dict(network="direct"), profile="A", activate=False)
        store.save("undergrad", dict(network="webvpn"), profile="A", activate=False)
        store.save("undergrad", dict(network="direct"), profile="B", activate=False)
        self.assertEqual((store.account()["profile"], store.account()["network"]), ("A", "direct"))
        self.assertIsNotNone(store.read(profile="A", network="webvpn"))
        self.assertFalse(store.account("B")["active"])


@unittest.skipUnless(LIVE, "需要真实适配器依赖")
class DesktopLogin(ExtensionCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))

    def fake_login(self, args):
        from xjtu_agent import auth
        self.assertTrue(args.for_query)
        self.assertFalse(args.force or args.remember or args.env_file)
        with auth.Session("undergrad", dict(sites=[args.service], network=args.network, ua="fixture")) as session:
            store.save("undergrad", session.snapshot(), profile=args.profile, owner=args.owner, activate=False)

    def test_first_read_then_reuse(self):
        from xjtu_agent import auth, live
        with (patch.object(auth, "_new_login", side_effect=self.fake_login) as login,
              patch.object(live.LiveCampus, "exams", return_value=[]) as exams):
            for _ in range(2):
                self.invoke(["--profile=本科", "exams", "list", "--auto-login"])
            login.assert_called_once()
            args = login.call_args.args[0]
            self.assertEqual((args.service, args.profile, args.network, args.qr), ("academic", "本科", "direct", True))
            self.assertEqual(exams.call_count, 2)

    def test_off_campus_first_run_and_gui_only_service(self):
        from xjtu_agent import auth, live
        with (patch.object(auth, "_new_login", side_effect=self.fake_login) as login,
              patch.object(auth, "can_reach_campus_network", return_value=False),
              patch.object(live.LiveCampus, "schedule", return_value=[]),
              patch.object(live.LiveCampus, "balance", return_value={})):
            self.invoke(["schedule", "today", "--auto-login"])
            self.invoke(["card", "balance", "--auto-login"])
            self.assertEqual([(a.service, a.network, a.qr, a.gui) for a, in (c.args for c in login.call_args_list)],
                             [("attendance", "webvpn", True, False), ("card", "direct", False, True)])

    def test_timeout_repairs_only_schedule_and_keeps_default(self):
        import requests
        from xjtu_agent import auth, live
        store.save("undergrad", dict(sites=["attendance", "academic", "lms"], network="direct", ua="test"), profile="A")
        with (patch.object(auth, "_new_login", side_effect=self.fake_login) as login,
              patch.object(live.LiveCampus, "schedule", autospec=True, side_effect=[requests.Timeout(), []]) as week,
              patch.object(live.LiveCampus, "exams", return_value=[]) as exams,
              patch.object(live.LiveCampus, "assignments", return_value=[]) as tasks):
            result = self.invoke(["agenda", "--next-week", "--auto-login"])
            self.assertFalse(result["data"]["errors"])
            self.assertEqual([c.args[0].session.network for c in week.call_args_list], ["direct", "webvpn"])
            self.assertEqual(week.call_args.args[1].start.isoformat(), result["data"]["start_date"])
            login.assert_called_once()
            exams.assert_called_once()
            tasks.assert_called_once()
            self.assertEqual(store.account()["network"], "direct")

    def test_no_retry_on_logout_or_explicit_direct(self):
        import requests
        from xjtu_agent import auth, live
        store.save("undergrad", dict(sites=["attendance"], network="direct", ua="test", blocked=["academic"]))
        with (patch.object(auth, "login", side_effect=AssertionError),
              patch.object(live.LiveCampus, "schedule", side_effect=requests.Timeout())):
            self.assertTrue(self.invoke(["--auto-login", "exams", "list"], 3)["error"]["login_blocked"])
            self.invoke(["--auto-login", "--network", "direct", "schedule", "today"], 4)

    def test_webvpn_cannot_prompt_twice(self):
        from xjtu_agent import auth
        driver = SimpleNamespace(session=SimpleNamespace(for_query=True, scan_id="fixture"))
        with patch.object(auth.qr_popup, "open_window", side_effect=AssertionError), self.assertRaises(CampusError) as error:
            auth.scan(driver, {})
        self.assertEqual(error.exception.code, "INTERACTION_REQUIRED")

    def test_no_desktop_no_qr_image_or_file(self):
        from xjtu_agent import auth
        driver = SimpleNamespace(session=SimpleNamespace(for_query=True))
        with patch.object(auth.qr_popup, "open_window", return_value=None), self.assertRaises(CampusError) as error:
            auth.scan(driver, {})
        self.assertEqual(error.exception.code, "INTERACTION_REQUIRED")

    def test_vpn_fallback_respects_explicit_logout_on_other_network(self):
        import requests
        from xjtu_agent import auth, live
        store.save("undergrad", dict(sites=[], blocked=["attendance"], network="webvpn", ua="test"))
        store.save("undergrad", dict(sites=["attendance"], network="direct", ua="test"))
        with (patch.object(auth, "_resume", side_effect=AssertionError),
              patch.object(auth, "_new_login", side_effect=AssertionError),
              patch.object(live.LiveCampus, "schedule", side_effect=requests.Timeout())):
            result = self.invoke(["--auto-login", "schedule", "today"], 3)
            self.assertTrue(result["error"]["login_blocked"])
