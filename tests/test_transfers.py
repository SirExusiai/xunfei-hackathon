"""Local download receipts, process ownership and simulated LMS network conditions."""
from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from zipfile import ZipFile

from test_extensions import ExtensionCase
from test_live import LIVE, reply
from xjtu_agent import cli, store, transfers


class TransferProgress(ExtensionCase):
    def setUp(self):
        super().setUp()
        self.path = self.root / "private-name.zip"
        self.args = SimpleNamespace(output=str(self.path), read_timeout=60)
        self.cmd = ["lms", "progress", "--output", str(self.path)]

    def test_progress_never_needs_a_session_or_opens_a_url(self):
        with (patch.object(store, "database", side_effect=AssertionError),
              patch("socket.socket.connect", side_effect=AssertionError)):
            self.assertEqual(self.invoke(self.cmd)["data"]["state"], "unknown")
            self.assertFalse(store.directory().exists())
            with transfers.monitor(self.args) as progress:
                progress.update("scanning", activities_checked=4)
                progress.publish(progress.snapshot())
                info = self.invoke(self.cmd)["data"]
                self.assertEqual((info["stage"], info["activities_checked"]), ("scanning", 4))
                progress.begin_file(24)
                progress.received(12)
                progress.changed -= 11
                progress.publish(progress.snapshot())
                data = self.invoke(self.cmd)["data"]
                self.assertEqual((data["state"], data["bytes_done"], data["bytes_total"]), ("waiting", 12, 24))
                self.assertEqual(data["speed_bps"], 0)
                self.assertNotIn("private-name", json.dumps(data))
                self.path.write_bytes(b"x" * 24)
                progress.complete_file(24)
            self.assertEqual(self.invoke(self.cmd)["data"]["state"], "completed")
            self.path.unlink()
            self.assertEqual(self.invoke(self.cmd)["data"]["state"], "missing")
            self.assertFalse((store.directory() / "session.sqlite3").exists())
            self.assertNotIn(b"private-name", (store.directory() / transfers.DATABASE).read_bytes())

    def test_duplicate_rejected_and_dead_worker_recoverable(self):
        with transfers.monitor(self.args):
            error = self.invoke(["lms", "archive", "--course-id", "1", "--output", str(self.path)], 6)["error"]
            self.assertEqual(error["code"], "DOWNLOAD_IN_PROGRESS")
            with closing(store._connect(transfers.DATABASE)) as db, db:
                db.execute("UPDATE downloads SET stamp=?", (time.time() - 40,))
            self.assertEqual(self.invoke(self.cmd)["data"]["state"], "unresponsive")
            with patch.object(store, "_process_alive", return_value=False):
                self.assertEqual(self.invoke(self.cmd)["data"]["state"], "interrupted")
                with transfers.monitor(self.args) as replacement:
                    replacement.begin_file(8)
                    replacement.complete_file(8)
                    self.path.write_bytes(b"12345678")
        data = self.invoke(self.cmd)["data"]
        self.assertEqual((data["state"], data["bytes_done"]), ("completed", 8))

    def test_timeout_bounds_and_cancel(self):
        for cmd in (["archive", "--all"], ["attachments", "download", "--assignment-id", "1", "--upload-id", "2"],
                    ["replays", "download", "--lesson-id", "1", "--track-id", "2"]):
            for timeout in ("0", "601"):
                self.invoke(["lms", *cmd, "--read-timeout", timeout, "--output", str(self.path)], 2)
        with self.assertRaises(KeyboardInterrupt), transfers.monitor(self.args):
            raise KeyboardInterrupt
        self.assertEqual(self.invoke(self.cmd)["data"]["state"], "cancelled")


@unittest.skipUnless(LIVE, "需要 requests")
class LMSDownload(ExtensionCase):
    def setUp(self):
        super().setUp()
        store.save("undergrad", dict(network="direct", sites=["lms"], ua="test", identity="fixture-user"))
        self.path = self.root / "private-course.zip"
        self.cmd = ["lms", "archive", "--course-id", "1", "--materials-only", "--resume", "--output", str(self.path)]
        self.progress = ["lms", "progress", "--output", str(self.path)]
        self.requests = []
        self.enterContext(patch("requests.adapters.HTTPAdapter.send", side_effect=self.respond))
        self.enterContext(patch("xjtu_agent.transfers.time.sleep", return_value=None))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))

    def respond(self, req, **kw):
        path = urlsplit(req.url).path
        self.requests.append((path, kw["timeout"]))
        if path == "/api/my-courses":
            return reply(req, dict(courses=[dict(id=1, name="private", semester=dict(code="2026-1"))]))
        if path == "/api/courses/1/activities":
            return reply(req, dict(activities=[dict(id=20, type="material", title="private", published=True,
                                                    updated_at="2026-12-01T00:00:00Z")]))
        if path == "/api/activities/20":
            return reply(req, dict(published=True, uploads=[
                dict(id=3, name="private.pdf", deleted=False, size=6, allow_download=True)]))
        self.assertEqual(path, "/api/uploads/3/blob")
        result = next(self.files)
        if isinstance(result, Exception):
            raise result
        response = reply(req, "abc123")
        response._content_consumed = True
        if result:
            response.iter_content = result
        return response

    def test_midstream_timeout_retries_only_current_file(self):
        import requests
        from urllib3.exceptions import ReadTimeoutError

        def interrupted(chunk_size):
            yield b"old"
            raise requests.ConnectionError(ReadTimeoutError(None, "private", "timed out"))

        self.files = iter([interrupted, None])
        result = self.invoke(self.cmd + ["--read-timeout", "45"])
        self.assertEqual(result["data"]["files"], 1)
        self.assertEqual(self.requests[-2:], [("/api/uploads/3/blob", (8, 45))] * 2)
        self.assertTrue(all(timeout == (8, 45) for _, timeout in self.requests))
        self.assertEqual(len(self.requests), 5)
        with ZipFile(self.path) as z:
            self.assertEqual(z.read("courses/1/20/3-private.pdf"), b"abc123")
        status = self.invoke(self.progress)["data"]
        self.assertEqual((status["state"], status["retries"], status["bytes_done"]), ("completed", 1, 6))

    def test_permanent_timeout_preserves_reason_and_never_publishes_partial_zip(self):
        import requests
        self.files = iter([requests.ReadTimeout("secret-url")] * 2)
        error = self.invoke(self.cmd, 4)["error"]
        self.assertEqual((error["code"], error["reason"], error["attempts"]), ("NETWORK_ERROR", "READ_TIMEOUT", 2))
        self.assertTrue(error["resume_enabled"])
        self.assertNotIn("secret", str(error))
        self.assertFalse(self.path.exists())
        data = self.invoke(self.progress)["data"]
        self.assertEqual((data["state"], data["reason"], data["files_done"]), ("failed", "READ_TIMEOUT", 0))

    def test_metadata_timeout_and_tls_error_do_not_trigger_file_retries(self):
        import requests
        with patch("requests.adapters.HTTPAdapter.send", side_effect=requests.ReadTimeout("private-url")):
            error = self.invoke(self.cmd, 4)["error"]
            self.assertEqual(error["reason"], "METADATA_TIMEOUT")
            self.assertEqual(error["progress"]["stage"], "scanning")
        self.files = iter([requests.exceptions.SSLError("secret-url")])
        self.assertEqual(self.invoke(self.cmd, 4)["error"]["code"], "NETWORK_ERROR")
        self.assertEqual(self.requests[-1], ("/api/uploads/3/blob", (8, 60)))
        self.assertFalse(self.path.exists())

    def test_heartbeat_while_reading_stdout_stays_one_json(self):
        import threading
        emitted = threading.Event()
        original = transfers.Transfer.publish

        def publish(tracker, data, **kw):
            original(tracker, data, **kw)
            if data["bytes_done"] == 3:
                emitted.set()

        def slow(chunk_size):
            yield b"abc"
            self.assertTrue(emitted.wait(4))
            progress = transfers.status(self.path)
            self.assertEqual((progress["bytes_done"], progress["files_total"], progress["stage"]), (3, 1, "downloading"))
            yield b"123"

        self.files = iter([slow])
        with (patch.object(transfers, "HEARTBEAT", .025), patch.object(transfers.Transfer, "publish", publish),
              redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err):
            self.assertEqual(cli.main([*self.cmd, "--json"]), 0, out.getvalue())
        self.assertTrue(json.loads(out.getvalue())["ok"])
        self.assertIn("正在下载", err.getvalue())
        self.assertNotIn("private", err.getvalue())
        self.assertNotIn("fixture-user", err.getvalue())
