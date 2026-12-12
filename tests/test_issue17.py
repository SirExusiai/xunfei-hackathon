"""站点状态、按需读取和可恢复归档的离线合同。"""

from contextlib import closing
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from test_extensions import ExtensionCase
from test_live import LIVE
from xjtu_agent import store
from xjtu_agent.core import CampusError
from xjtu_agent.exports import save_file
from xjtu_agent.mock import MockCampus


class Diagnostics(ExtensionCase):
    def test_webvpn_gateway_survives_site_logout_offline(self):
        cmd = "auth status --all".split()

        def snapshot():
            rows = self.invoke(cmd)["data"]
            webvpn = [r for r in rows if r["network"] == "webvpn"]
            self.assertEqual(webvpn, self.invoke(cmd + ["--network", "webvpn"])["data"])
            self.assertEqual(sum(r["service"] == "gateway" for r in rows), 1)
            self.assertTrue(all(r["verified"] is None for r in rows))
            self.assertNotIn("private", str(rows))
            return {r["service"]: r for r in webvpn}

        with patch("socket.socket.connect", side_effect=AssertionError):
            self.assertEqual(snapshot()["gateway"]["session"], "absent")
            self.assertFalse(store.directory().exists())
            store.save("undergrad", dict(network="webvpn", sites=["gateway", "library"],
                                         identity="private-id", cookies=[dict(scope="library", value="private")],
                                         checked={"library": "2026-12-12"}))
            rows = snapshot()
            self.assertEqual(rows["gateway"]["session"], "saved")
            self.assertIsNone(rows["gateway"]["checked"])
            self.assertEqual(rows["library"]["session"], "saved")
            self.invoke("auth logout --network webvpn --service library".split())
            rows = snapshot()
            self.assertEqual(rows["gateway"]["session"], "saved")
            self.assertEqual(rows["library"]["session"], "blocked")
            self.assertIsNone(rows["library"]["checked"])
            self.assertNotIn("gateway", str(self.invoke(cmd + ["--network", "direct"])["data"]))

    def test_sites_offline_and_scope(self):
        cmd = "auth status --all".split()
        with patch("socket.socket.connect", side_effect=AssertionError):
            rows = self.invoke(cmd)["data"]
            self.assertTrue(all(r["session"] == "absent" for r in rows))
            self.assertFalse(store.directory().exists())
            store.save(
                "undergrad",
                dict(
                    network="direct",
                    sites=["academic"],
                    blocked=["lms"],
                    checked={"academic": "2026-12-12"},
                    cookies=["private-cookie"],
                ),
                profile="sample",
            )
            store.save("undergrad", dict(network="webvpn", sites=["library"]), profile="sample")
            rows = self.invoke(cmd)["data"]
            self.assertNotIn("private-cookie", str(rows))
            by_site = {(r["network"], r["service"]): r for r in rows}
            self.assertEqual(by_site["direct", "academic"]["checked"], "2026-12-12")
            self.assertEqual(by_site["direct", "lms"]["session"], "blocked")
            self.assertEqual(by_site["webvpn", "library"]["session"], "saved")
            self.assertNotIn(("webvpn", "card"), by_site)
            self.assertTrue(all(r["verified"] is None for r in rows))
            self.invoke(cmd + ["--check"], 2)
            self.invoke(cmd + ["--service", "lms"], 2)
            with patch("xjtu_agent.qr_popup.diagnose", return_value="terminal"):
                self.assertNotIn("sample", str(self.invoke(["doctor"])))

    def test_date_filters(self):
        cmd = "--mock lms assignments list".split()
        result = self.invoke(cmd + ["--due-from", "2026-12-15", "--due-to", "2026-12-15"])
        self.assertEqual([r["id"] for r in result["data"]], [201])
        self.assertTrue(result["meta"]["complete"])
        with patch.object(
            MockCampus, "assignments", return_value=[dict(id=1, due_at=None, status="unknown")]
        ):
            self.assertEqual(len(self.invoke(cmd + ["--undated", "--unknown"])["data"]), 1)
            self.assertEqual(self.invoke(cmd + ["--pending"])["data"], [])
        self.invoke(cmd + ["--undated", "--overdue"], 2)
        self.invoke(cmd + ["--unknown", "--pending"], 2)
        self.invoke(cmd + ["--due-from", "2026-12-17", "--due-to", "2026-12-16"], 2)

    @unittest.skipUnless(LIVE, "需要真实适配器依赖")
    def test_course_filter_cache_and_clear(self):
        from xjtu_agent import learning

        store.save("undergrad", {"network": "direct"})
        version = store.read()[0]
        session = SimpleNamespace(cache_context=("default", "direct", version))
        api = Mock()
        api.get_my_courses.return_value = [
            dict(id=i, name=str(i), semester={"code": "2026-1" if i < 5 else "2025-1"}) for i in range(45)
        ]

        def detail(course):
            i = course["id"]
            return [i, 45 + i] if i < 25 else [i]

        fetch = Mock(side_effect=detail)
        args = SimpleNamespace(term="2026-2027-1", course_id=None)
        selected = learning.assignments(session, args, api, fetch)
        self.assertEqual(fetch.call_count, 5)
        self.assertEqual(len(selected), 10)
        self.assertEqual(selected, learning.assignments(session, args, api, fetch))
        self.assertEqual(fetch.call_count, 5)
        args.term = None
        self.assertEqual(len(learning.assignments(session, args, api, fetch)), 70)
        self.assertEqual(fetch.call_count, 45)
        api.get_my_courses.assert_called_once()
        store.preview_guard("default", "direct", "sample", {}, {"id": "r"}, False)
        self.assertEqual(self.invoke(["lms", "clear-cache"])["data"]["cleared"], 46)
        store.preview_guard("default", "direct", "sample", {}, {"id": "r"}, True)
        with closing(store.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM cache").fetchone()[0], 0)


class Archive(ExtensionCase):
    cmd = "--mock lms archive --all".split()

    def test_preflight_and_budget(self):
        with (
            patch.object(MockCampus, "archive_download", side_effect=AssertionError),
            patch.object(MockCampus, "recording", side_effect=AssertionError),
        ):
            plan = self.invoke(self.cmd + ["--dry-run"])["data"]
            self.assertEqual(plan["files"], 2)
            self.assertFalse(list(self.root.iterdir()))
            self.assertEqual(self.invoke(self.cmd + ["--dry-run", "--max-bytes", "1"])["data"]["files"], 0)
            self.assertEqual(self.invoke(self.cmd + ["--dry-run", "--materials-only"])["data"]["files"], 0)
            self.assertEqual(self.invoke(self.cmd + ["--dry-run", "--skip-video"])["data"]["files"], 1)
            resources = [dict(id=i, size=None, name="file", allow_download=bool(i)) for i in range(2)]
            with patch.object(MockCampus, "archive_uploads", return_value=resources):
                plan = self.invoke(self.cmd + ["--dry-run", "--skip-video", "--max-bytes", "10"])["data"]
                files = plan["manifest"][0]["activities"][0]["files"]
                self.assertEqual([r["status"] for r in files], ["restricted", "unknown_size"])
        with self.assertRaises(CampusError):
            save_file(self.root / "limited", [b"ok", b"more"], max_bytes=2)
        self.assertFalse(list(self.root.iterdir()))

    def interrupted(self):
        dest = self.root / "course.zip"
        cmd = self.cmd + ["--resume", "--output", str(dest)]
        with patch.object(MockCampus, "recording", side_effect=OSError):
            self.invoke(cmd, 6)
        self.assertFalse(dest.exists())
        return dest, cmd

    def test_resume_validated_and_no_overwrite(self):
        dest, cmd = self.interrupted()
        with patch.object(MockCampus, "archive_download", side_effect=AssertionError):
            self.assertEqual(self.invoke(cmd)["data"]["reused_files"], 1)
        with ZipFile(dest) as z:
            self.assertIsNone(z.testzip())
        self.assertEqual(list(self.root.iterdir()), [dest])
        self.assertEqual(self.invoke(cmd, 6)["error"]["code"], "FILE_EXISTS")

    def test_resume_corrupt_file(self):
        _, cmd = self.interrupted()
        part = next(self.root.glob(".xjtu-parts-*/*"))
        part.write_bytes(b"x" * part.stat().st_size)
        self.assertEqual(self.invoke(cmd)["data"]["reused_files"], 0)

    def test_resume_different_account(self):
        _, cmd = self.interrupted()
        self.assertEqual(self.invoke(cmd + ["--profile", "other"])["data"]["reused_files"], 0)
