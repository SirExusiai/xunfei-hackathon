"""首次查询的调用次数、每周版本提示和认证错误指引。仅使用临时目录。"""

from concurrent.futures import ThreadPoolExecutor
import os
from unittest.mock import patch

from test_extensions import ExtensionCase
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
