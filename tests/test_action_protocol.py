"""写操作协议。所有学校响应均为合成数据，禁止真实提交。"""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from test_extensions import ExtensionCase
from test_live import LIVE, reply
from xjtu_agent import actions, store, submission
from xjtu_agent.core import CampusError


class ActionProtocol(ExtensionCase):
    def preview(self, cmd):
        result = self.invoke([*cmd, "--preview"])
        receipt = result["meta"]["action"]
        self.assertEqual(receipt["status"], "preview")
        self.assertEqual(receipt["expires_in_seconds"], 600)
        self.assertIn("impact", receipt)
        return ["--confirm", "--preview-id", receipt["preview_id"]]

    def test_confirmation_scope_expiry_and_single_use(self):
        cmd = "--mock library set-campus west".split()
        self.assertEqual(self.invoke(cmd, 2)["error"]["code"], "CONFIRMATION_REQUIRED")
        confirm = self.preview(cmd)
        self.assertEqual(self.invoke("--mock library campus".split())["data"]["campus"], "east")
        for flags in (["--profile", "B"], ["--network", "webvpn"]):
            error = self.invoke([*cmd, *flags, *confirm], 3)["error"]
            self.assertEqual(error["code"], "PREVIEW_CHANGED")
        self.invoke(cmd + ["--confirm"], 3)
        self.invoke(cmd + ["--preview", *confirm], 2)
        self.invoke(cmd + confirm[1:], 2)
        self.invoke(cmd[:-1] + ["inno", *confirm], 3)
        self.invoke(cmd + confirm, 3)  # mismatched target invalidates this ID
        with patch("xjtu_agent.store.time.time", return_value=1):
            expired = self.preview(cmd)
        self.assertEqual(self.invoke(cmd + expired, 3)["error"]["code"], "PREVIEW_CHANGED")
        self.assertEqual(self.invoke("--mock library campus".split())["data"]["campus"], "east")
        confirm = self.preview(cmd)
        result = self.invoke(cmd + confirm)
        self.assertEqual(result["meta"]["action"]["status"], "verified")
        self.assertEqual(self.invoke(cmd + confirm, 3)["error"]["code"], "PREVIEW_CHANGED")
        self.assertFalse((store.directory() / "session.sqlite3").exists())

    def test_mock_seat_order_and_evaluation(self):
        for command in ("library reserve --area demo-east --seat A01 --swap",
                        "library cancel --seat A01", "venues cancel demo-order"):
            cmd = ["--mock", *command.split()]
            result = self.invoke(cmd + self.preview(cmd))
            self.assertEqual(result["meta"]["action"]["status"], "verified")
        args = "demo-1 --percent 72 --comment example".split()
        result = self.invoke(["--mock", "evaluations", "preview", *args])
        confirm = ["--confirm", "--preview-id", result["meta"]["action"]["preview_id"]]
        done = self.invoke(["--mock", "evaluations", "submit", *args, *confirm])
        self.assertEqual(done["data"]["answers"], result["data"]["answers"])
        self.assertEqual(done["meta"]["action"]["status"], "verified")

    def test_homework_same_size_edit_and_snapshot(self):
        file = self.root / "report.txt"
        file.write_bytes(b"aaa")
        cmd = "--mock lms assignments submit 201 --file".split() + [str(file)]
        confirm = self.preview(cmd)
        file.write_bytes(b"bbb")
        self.assertEqual(self.invoke(cmd + confirm, 3)["error"]["code"], "PREVIEW_CHANGED")
        self.assertEqual(self.invoke("--mock lms assignments show 201".split())["data"]["status"], "pending")
        reviewed = SimpleNamespace(file=[str(file)], file_info=[actions.file_info(file)])
        with patch.object(submission, "_submit") as submit:
            file.write_bytes(b"ccc")
            with self.assertRaises(CampusError) as err:
                submission.submit_files(None, reviewed, "", "")
            self.assertEqual(err.exception.code, "PREVIEW_CHANGED")
            submit.assert_not_called()
        result = self.invoke(cmd + self.preview(cmd))
        self.assertEqual(result["meta"]["action"]["status"], "verified")
        self.assertIn("assignments show 201", result["meta"]["action"]["verify_command"])

    def test_handoff_and_limited_evidence(self):
        with patch("webbrowser.open", side_effect=AssertionError):
            for command in ("card recharge", "venues book --venue-id 1", "venues pay demo-pending",
                            "library manage", "lms assignments submit 201"):
                data = self.invoke(["--mock", *command.split(), "--open"])
                self.assertEqual(data["meta"]["action"]["status"], "requires_user_action")
                self.assertEqual(data["data"]["status"], "requires_user_action")
            for command, fact in (("card recharge --amount 20", "流水"), ("venues book --venue-id 1", "新订单"),
                                  ("venues pay demo-pending", "订单状态变化")):
                result = self.invoke(["--mock", *command.split(), "--wait", "1"])
                receipt = result["meta"]["action"]
                self.assertEqual(receipt["status"], "record_found")
                self.assertIn(fact, receipt["evidence"])
                self.assertFalse(receipt["retryable"])

    def test_empty_partial_and_unauthenticated(self):
        empty = self.invoke("--mock lms assignments list --term 2000-2001-1".split())
        self.assertEqual(empty["data"], [])
        self.assertTrue(empty["meta"]["complete"])
        with patch("xjtu_agent.mock.MockCampus.assignments", side_effect=CampusError("NETWORK_ERROR", "超时", 4)):
            self.assertFalse(self.invoke(["--mock", "todo"])["meta"]["complete"])
        error = self.invoke("library cancel --seat A01 --preview".split(), 3)["error"]
        self.assertEqual(error["code"], "AUTH_REQUIRED")
        self.assertEqual(error["action"]["status"], "requires_user_action")
        self.assertFalse(error["action"]["retryable"])

    def test_atomic_confirmation_consumption(self):
        store.save("undergrad", {"network": "direct"})
        args = ("default", "direct", "fake", {}, {"id": "sample"})
        nonce = store.preview_guard(*args, False, operation="reserve")

        def consume(_):
            try:
                store.preview_guard(*args, True, operation="reserve", preview_id=nonce)
                return "ok"
            except CampusError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertCountEqual(pool.map(consume, range(4)), ["ok"] + ["PREVIEW_CHANGED"] * 3)


@unittest.skipUnless(LIVE, "需要真实适配器依赖")
class ActionReplay(ExtensionCase):
    def setUp(self):
        super().setUp()
        store.save("undergrad", dict(network="direct", sites=["library"], identity="private-fixture",
                                     ua="fixture", cookies=[], scoped=True))
        self.enterContext(patch("xjtu_agent.auth.can_reach_campus_network", return_value=True))
        self.enterContext(patch("requests.adapters.HTTPAdapter.send", side_effect=self.respond))
        self.booking = "812345"
        self.outcome = "success"
        self.writes = 0
        self.cmd = "library cancel --seat A01".split()

    def respond(self, req, **kw):
        import requests
        url = urlsplit(req.url)
        self.assertEqual(url.path, "/my/")
        if url.query:
            self.writes += 1
            if self.outcome == "timeout":
                raise requests.Timeout()
            if self.outcome == "redirect":
                response = reply(req, "", status=307)
                response.headers["Location"] = req.url
                response._content_consumed = True
                return response
            self.booking = "987" if self.outcome == "mismatch" else None
            return reply(req, "OK")
        if not self.booking:
            return reply(req, "<center>暂无入馆申请</center>")
        return reply(req, f"""<div class="well"><hr>东区&nbsp;A01
                    <a onclick="showConfirmModal('确认', 'cancel', '{self.booking}')">取消</a></div>""")

    def preview(self):
        result = self.invoke(self.cmd + ["--preview"])
        self.assertNotIn(self.booking, str(result["data"]))
        self.assertNotIn("private-fixture", str(result))
        self.assertEqual(self.writes, 0)
        return self.cmd + ["--confirm", "--preview-id", result["meta"]["action"]["preview_id"]]

    def test_same_seat_replaced_booking_no_write(self):
        cmd = self.preview()
        self.booking = "123456"
        self.assertEqual(self.invoke(cmd, 3)["error"]["code"], "PREVIEW_CHANGED")
        self.assertEqual(self.writes, 0)

    def test_session_replaced_or_target_no_longer_cancellable(self):
        cmd = self.preview()
        store.save("undergrad", dict(network="direct", sites=["library"], identity="another-fixture",
                                     ua="fixture", cookies=[], scoped=True))
        self.assertEqual(self.invoke(cmd, 3)["error"]["code"], "PREVIEW_CHANGED")
        self.booking = None
        result = self.invoke(self.cmd + ["--preview"], 2)
        self.assertEqual(result["error"]["action"]["status"], "failed")
        self.assertEqual(self.writes, 0)

    def test_unverified_never_replays(self):
        for self.outcome in ("timeout", "mismatch", "redirect"):
            self.writes = 0
            cmd = self.preview()
            error = self.invoke(cmd, 4)["error"]
            self.assertEqual(error["code"], "ACTION_UNVERIFIED")
            self.assertEqual(error["action"]["status"], "unverified")
            self.assertFalse(error["action"]["retryable"])
            self.assertIn("library booking", error["action"]["verify_command"])
            self.assertEqual(self.invoke(cmd, 3)["error"]["code"], "PREVIEW_CHANGED")
            self.assertEqual(self.writes, 1)

    def test_confirmed_once(self):
        result = self.invoke(self.preview())
        self.assertEqual(result["data"]["status"], "cancelled")
        self.assertEqual(result["meta"]["action"]["status"], "verified")
        self.assertEqual(self.writes, 1)

    def test_homework_requires_matching_receipt_even_when_submitted(self):
        store.save("undergrad", dict(network="direct", sites=["lms"], identity="private-fixture",
                                     ua="fixture", cookies=[], scoped=True))
        task = dict(type="homework", id=201, title="报告", course_id=102, published=True,
                    submit_by_group=False, user_submit_count=0)
        source = self.root / "report.txt"
        source.write_bytes(b"test")
        cmd = ["lms", "assignments", "submit", "201", "--file", str(source)]
        with (patch("xjtu_agent.live.LMSUtil.get_homework_detail", return_value=task),
              patch("xjtu_agent.submission.submit_files") as submit):
            nonce = self.invoke(cmd + ["--preview"])["meta"]["action"]["preview_id"]
            submit.assert_not_called()
            submit.side_effect = lambda *args: task.update(id=202, user_submit_count=1)
            error = self.invoke(cmd + ["--confirm", "--preview-id", nonce], 4)["error"]
            self.assertEqual(error["code"], "ACTION_UNVERIFIED")
            self.assertIn("assignments show 201", error["action"]["verify_command"])
            submit.assert_called_once()
