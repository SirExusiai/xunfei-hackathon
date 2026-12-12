"""首次查询的调用次数、每周版本提示和认证错误指引。仅使用临时目录。"""

from concurrent.futures import ThreadPoolExecutor
import os
import unittest
from unittest.mock import patch

from test_extensions import ExtensionCase
from test_live import LIVE
from xjtu_agent import __version__, cli, store
from xjtu_agent.core import CampusError


class AgentQueries(ExtensionCase):
    def test_browser_diagnostic_never_opens_the_session_store(self):
        with (patch.object(store, "account", side_effect=AssertionError),
              patch.object(store, "database", side_effect=AssertionError),
              patch("xjtu_agent.submission.check_browser", return_value=dict(file_upload=True))):
            self.assertTrue(self.invoke(["doctor", "--browser"])["data"]["file_upload"])
            self.assertFalse(store.directory().exists())

    def test_business_query_returns_version_once_in_seven_days(self):
        store.directory().mkdir(mode=0o700)
        now = 1_800_000_000
        with (patch.object(cli, "dispatch", return_value=[]) as dispatch,
              patch("socket.socket.connect", side_effect=AssertionError),
              patch("xjtu_agent.command_schema.describe", side_effect=AssertionError),
              patch.object(store, "database", side_effect=AssertionError),
              patch.object(store.time, "time", return_value=now) as timestamp):
            self.assertEqual(self.invoke(["exams", "list"])["meta"]["cli_version"], __version__)
            timestamp.return_value = now + 7 * 86400 - 1
            self.assertNotIn("cli_version", self.invoke(["grades", "list"])["meta"])
            timestamp.return_value += 1
            self.assertEqual(self.invoke(["grades", "list"])["meta"]["cli_version"], __version__)
            self.assertEqual([call.args[0].operation for call in dispatch.call_args_list], ["exams", "grades", "grades"])

    def test_parallel_readers_share_one_check(self):
        store.directory().mkdir(mode=0o700)
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(lambda _: store.version_check_due(), range(12))), 1)

    def test_disabled_or_unavailable_version_cache(self):
        with patch.object(store, "version_check_due", side_effect=AssertionError):
            for cmd in ("--version", "status", "auth status", "schema", "--mock schedule week"):
                self.assertNotIn("cli_version", self.invoke(cmd.split())["meta"])
            self.assertEqual(self.invoke(["exams", "list"], 3)["error"]["code"], "AUTH_REQUIRED")
        self.assertFalse(store.directory().exists())
        store.directory().mkdir(mode=0o700)
        with patch("xjtu_agent.store.open", create=True, side_effect=PermissionError), patch.object(cli, "dispatch", return_value=[]):
            self.assertTrue(self.invoke(["grades", "list"])["ok"])
        marker = store.directory() / ".xjtu-version-check"
        marker.write_bytes(b"unexpected")
        self.assertFalse(store.version_check_due())
        self.assertEqual(marker.read_bytes(), b"unexpected")

    def test_timestamp_cannot_overwrite_a_linked_file(self):
        store.directory().mkdir(mode=0o700)
        original = self.root / "unrelated"
        original.write_bytes(b"100")
        try:
            os.link(original, store.directory() / ".xjtu-version-check")
        except OSError:
            self.skipTest("文件系统不支持硬链接")
        self.assertFalse(store.version_check_due())
        self.assertEqual(original.read_bytes(), b"100")

    def test_ambiguous_scope_never_executes_an_action(self):
        with patch.object(store, "logout", side_effect=AssertionError), patch.object(store, "use", side_effect=AssertionError):
            for cmd in ("--profile A auth logout --profile=B",
                        "--network webvpn auth logout --network direct",
                        "auth use A --profile B", "auth logout --profile --network direct"):
                self.assertEqual(self.invoke(cmd.split(), 2)["error"]["code"], "INVALID_ARGUMENT")
        self.assertFalse(store.directory().exists())
        self.assertEqual(self.invoke("--profile A auth status --profile=A".split())["data"]["profile"], "A")

    def test_first_login_guidance_selects_the_requested_service(self):
        with patch("socket.socket.connect", side_effect=AssertionError):
            for command, site in [
                ("schedule week", "attendance"), ("schedule week --source jwxt", "academic"),
                ("lms assignments list", "lms"), ("fitness years", "fitness"), ("card balance", "card"),
                ("venues list", "venue"), ("library booking", "library"), ("evaluations list", "qms")
            ]:
                with self.subTest(command=command):
                    error = self.invoke(["--profile=示例", *command.split()], 3)["error"]
                    self.assertEqual(error["auth_service"], site)
                    self.assertIn(f"--service {site}", error["message"])
                    self.assertIn("--profile=示例", error["message"])
                    self.assertIn("--profile=示例", error["auth_status_args"])
                    login = error["auth_login_args"]
                    self.assertEqual(login[:4], ["auth", "login", "--service", site])
                    self.assertIn("--profile=示例", login)
                    self.assertIn("--gui" if site in {"fitness", "card", "venue"} else "--qr", login)
                    if site == "qms":
                        self.assertIn("--network=direct", login)
        self.assertFalse(store.directory().exists())

    def test_only_auth_failures_suggest_a_scoped_offline_status(self):
        with patch("socket.socket.connect", side_effect=AssertionError):
            err = self.invoke("--profile 本科 --network direct schedule week".split(), 3)["error"]
            self.assertEqual(err["code"], "AUTH_REQUIRED")
            self.assertEqual(err["auth_status_args"], ["auth", "status", "--json", "--profile=本科", "--network=direct"])
            self.assertEqual(self.invoke(err["auth_status_args"])["data"]["session"], "absent")
            self.assertNotIn("auth_status_args", self.invoke("auth status --check".split(), 3)["error"])
        for code, exit_code, network in (
            ("AUTH_EXPIRED", 3, "direct"), ("WEBVPN_REQUIRED", 3, "webvpn"),
            ("STATE_ERROR", 6, None), ("NETWORK_ERROR", 4, None), ("INVALID_ARGUMENT", 2, None),
            ("ACCESS_DENIED", 5, None), ("INTERACTION_REQUIRED", 3, None), ("LOGIN_IN_PROGRESS", 3, None),
        ):
            with self.subTest(code=code), patch.object(cli, "dispatch", side_effect=CampusError(code, "fixture", exit_code)):
                err = self.invoke("--network direct library booking".split(), exit_code)["error"]
                if network:
                    self.assertEqual(err["auth_status_args"], ["auth", "status", "--json", f"--network={network}"])
                else:
                    self.assertNotIn("auth_status_args", err)


@unittest.skipUnless(LIVE, "需要真实适配器依赖")
class WebVPNRecovery(ExtensionCase):
    def setUp(self):
        super().setUp()
        from xjtu_agent import auth
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))
        with auth.Session("undergrad", dict(sites=["attendance", "academic", "lms"], ua="test")) as session:
            store.save("undergrad", session.snapshot(), profile="A")

    def test_automatic_site_routing_keeps_other_sources_and_honors_explicit_network(self):
        from xjtu_agent import live
        routes = []
        def record(campus, args):
            routes.append((args.operation, campus.session.network))
            if args.operation == "assignments":
                args.unmapped_courses, args.unmapped_course_ids = 1, [42]
            return []

        store.save("undergrad", dict(sites=["academic", "lms", "qms"], network="direct", ua="test"), profile="A")
        store.save("undergrad", dict(sites=["gateway", "attendance", "academic", "lms", "qms"],
                                     network="webvpn", ua="test"), profile="A")
        for name in ("schedule", "exams", "assignments", "evaluations"):
            self.enterContext(patch.object(live.LiveCampus, name, autospec=True, side_effect=record))
        result = self.invoke(["agenda", "--next-week"])
        self.assertCountEqual(routes, [("exams", "direct"), ("assignments", "direct"), ("schedule", "webvpn")])
        self.assertFalse(result["meta"]["complete"])
        self.assertEqual(result["meta"]["unmapped_course_ids"], [42])
        self.assertEqual({k: v["status"] for k, v in result["data"]["coverage"].items()},
                         {"schedule": "ok", "exams": "ok", "lms": "partial"})
        self.invoke(["evaluations", "list"])
        self.invoke("--network webvpn evaluations list".split())
        self.assertEqual(routes[-2:], [("evaluations", "direct"), ("evaluations", "webvpn")])
        self.assertEqual(store.account()["network"], "webvpn")

    def test_live_room_search_reuses_only_the_same_accounts_saved_vpn(self):
        import requests
        from xjtu_agent import live
        cmd = "--profile A classrooms search --campus 兴庆校区 --section 3 --end-section 4 --date 2026-12-16".split()
        def rooms(campus, args):
            self.assertEqual((args.campus, args.section, args.end_section, args.date.isoformat()),
                             ("兴庆校区", 3, 4, "2026-12-16"))
            if campus.session.network == "direct":
                raise requests.ConnectTimeout()
            return [dict(room="101")]
        vpn = dict(network="webvpn", sites=["gateway", "academic"], ua="test")
        with patch.object(live.LiveCampus, "classrooms", autospec=True, side_effect=rooms) as query:
            store.save("undergrad", vpn, profile="B")
            err = self.invoke(cmd, 4)["error"]
            self.assertEqual((err["auth_service"], err["retry_network"]), ("academic", "webvpn"))
            query.assert_called_once()
            store.save("undergrad", vpn, profile="A")
            store.use("A", "direct")
            query.reset_mock()
            self.assertEqual(self.invoke(cmd)["data"], [{"room": "101"}])
            self.assertEqual([c.args[0].session.network for c in query.call_args_list], ["direct", "webvpn"])
            self.assertEqual(store.account()["network"], "direct")
            self.assertIsNone(self.invoke(["--network", "direct", *cmd], 4)["error"]["retry_network"])
            self.assertEqual(query.call_count, 3)

    def test_schedule_timeout_then_scoped_vpn_login_and_same_week(self):
        import requests
        from xjtu_agent import auth, live

        def fake_login(args):
            self.assertEqual((args.profile, args.service, args.network, args.qr), ("A", "attendance", "webvpn", True))
            with auth.Session("undergrad", dict(sites=["attendance", "gateway"], network="webvpn", ua="test")) as session:
                store.save("undergrad", session.snapshot(), profile=args.profile, owner=args.owner)

        cmd = ["schedule", "week", "--next"]
        with (patch.object(live.LiveCampus, "schedule", autospec=True,
                           side_effect=[requests.ConnectTimeout(), [{"course": "数学"}]]) as schedule,
              patch.object(auth, "_new_login", side_effect=fake_login) as login):
            err = self.invoke(cmd, 4)["error"]
            self.assertEqual((err["code"], err["network"], err["retry_network"], err["auth_service"]),
                             ("NETWORK_ERROR", "direct", "webvpn", "attendance"))
            self.assertNotIn("auth_status_args", err)
            self.assertEqual(err["profile"], "A")
            scope = ["--profile=A", "--network=webvpn"]
            missing = self.invoke([*scope, *cmd], 3)["error"]
            self.assertEqual(missing["code"], "AUTH_REQUIRED")
            self.assertEqual(self.invoke(missing["auth_status_args"])["data"]["session"], "absent")
            login.assert_not_called()
            self.invoke([*scope, "auth", "login", "--service", "attendance", "--qr"])
            result = self.invoke([*scope, *cmd])
            self.assertEqual(result["data"], [{"course": "数学"}])
            self.assertEqual([c.args[0].session.network for c in schedule.call_args_list], ["direct", "webvpn"])
            self.assertEqual(schedule.call_args_list[0].args[1].start.isoformat(), result["meta"]["start_date"])
            login.assert_called_once()

    def test_partial_schedule_exposes_recovery_without_replaying_other_queries(self):
        import requests
        from xjtu_agent import live
        exam = dict(course="英语", date=cli.clock().date().isoformat(), start="14:00", end="16:00")
        with (patch.object(live.LiveCampus, "schedule", side_effect=requests.Timeout()) as schedule,
              patch.object(live.LiveCampus, "assignments", return_value=[]) as tasks,
              patch.object(live.LiveCampus, "exams", return_value=[exam]) as exams):
            for cmd in (["today"], ["agenda", "--next", "7"]):
                result = self.invoke(cmd)
                self.assertFalse(result["meta"]["complete"])
                self.assertEqual(result["data"]["events"][0]["course"], "英语")
                err, = result["data"]["errors"]
                self.assertEqual((err["source"], err["auth_service"], err["retry_network"]),
                                 ("schedule", "attendance", "webvpn"))
            self.assertEqual([fn.call_count for fn in (tasks, schedule, exams)], [2, 2, 2])

    def test_no_network_switch_for_pinned_vpn_tls_or_other_sites(self):
        import requests
        from xjtu_agent import auth, live
        with patch.object(live.LiveCampus, "schedule", side_effect=requests.Timeout()) as schedule:
            cmd = ["schedule", "today"]
            self.assertIsNone(self.invoke(["--network", "direct", *cmd], 4)["error"]["retry_network"])
            self.assertNotIn("retry_network", self.invoke([*cmd, "--source", "jwxt"], 4)["error"])
            for failure in (requests.exceptions.SSLError(), requests.exceptions.ProxyError()):
                schedule.side_effect = failure
                self.assertIsNone(self.invoke(cmd, 4)["error"]["retry_network"])
            with auth.Session("undergrad", dict(sites=["attendance"], network="webvpn", ua="test")) as session:
                store.save("undergrad", session.snapshot(), profile="A")
            schedule.side_effect = requests.Timeout()
            err = self.invoke(cmd, 4)["error"]
            self.assertEqual(err["network"], "webvpn")
            self.assertIsNone(err["retry_network"])
