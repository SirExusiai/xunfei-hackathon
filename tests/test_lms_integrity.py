"""从合成 LMS HTTP 响应验证课程完整性及归档恢复。"""
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from zipfile import ZipFile

from test_extensions import ExtensionCase
from test_live import LIVE, reply
from xjtu_agent import store


@unittest.skipUnless(LIVE, "需要真实适配器依赖")
class LmsIntegrity(ExtensionCase):
    def setUp(self):
        super().setUp()
        store.save("undergrad", dict(ua="offline", network="direct", sites=["lms"],
                                     identity="synthetic", cookies=[], scoped=True))
        self.course = dict(id=1, name="课程一", semester=dict(code="2026-1"))
        self.responses = {"/api/my-courses": {"courses": [self.course]}}
        self.paths = []
        self.enterContext(patch("requests.adapters.HTTPAdapter.send", side_effect=self.transport))

    def transport(self, req, **kwargs):
        path = urlsplit(req.url).path
        self.paths.append(path)
        body = self.responses[path]
        if isinstance(body, Exception):
            raise body
        res = reply(req, body)
        res._content_consumed = True
        return res

    def test_missing_term_and_legacy_cache(self):
        second = dict(id=2, name="课程二", semester=None, department=None, academic_year=None)
        self.responses["/api/my-courses"]["courses"].append(second)
        task = dict(id=20, type="homework", course_id=2, title="未交", published=True)
        self.responses.update({
            "/api/courses/1/activities": dict(activities=[]),
            "/api/courses/2/activities": dict(activities=[task]),
            "/api/activities/20": dict(task, submit_by_group=False, user_submit_count=0),
        })
        store.cached("default", "direct", store.read()[0], "courses:v2", 21600, list, SimpleNamespace())
        courses = self.invoke(["lms", "courses"])["data"]
        self.assertEqual([c["term"] for c in courses], ["2026-2027-1", None])
        cmd = "lms assignments list --pending".split()
        result = self.invoke(cmd)
        self.assertEqual([r["id"] for r in result["data"]], [20])
        self.assertTrue(result["meta"]["complete"])
        self.paths.clear()
        for query in (cmd, ["lms", "courses"], ["todo"]):
            result = self.invoke(query + ["--term", "2026-2027-1"])
            self.assertFalse(result["meta"]["complete"])
            self.assertEqual(result["meta"]["unmapped_courses"], 1)
            self.assertEqual(result["meta"]["unmapped_course_ids"], [2])
            self.assertIn("lms assignments list", result["meta"]["next_step"])
        self.assertEqual(self.paths, [])
        err = self.invoke(cmd + ["--term", "2026-2027-1", "--course-id", "2"], 2)["error"]
        self.assertIn("--term", err["message"])
        plan = self.invoke("lms archive --all --dry-run".split())["data"]
        self.assertEqual(plan["courses"], 2)
        self.assertIn("/api/courses/2/activities", self.paths)
        second["semester"] = self.course["semester"]
        result = self.invoke(cmd + ["--term", "2026-2027-1", "--refresh"])
        self.assertTrue(result["meta"]["complete"])
        self.assertEqual(len(result["data"]), 1)
        self.assertEqual(self.invoke(["lms", "clear-cache"])["data"]["cleared"], 4)

    def test_no_term_can_be_mapped(self):
        del self.course["semester"]
        err = self.invoke("lms courses --term current".split(), 4)["error"]
        self.assertEqual(err["code"], "UPSTREAM_FORMAT")
        self.assertIn("lms courses", err["message"])
        self.assertIsNone(self.invoke(["lms", "courses"])["data"][0]["term"])

    def test_resume_rechecks_remote_revision_size_and_permission(self):
        import requests

        old_time, new_time = "2026-12-11T12:00:00Z", "2026-12-12T12:00:00Z"
        for case, size, new_size, before, after, allowed, content, reused in (
            ("unchanged", 3, 3, old_time, old_time, True, "old", 1),
            ("same-size", 3, 3, old_time, new_time, True, "new", 0),
            ("changed-size", 3, 4, old_time, old_time, True, "long", 0),
            ("unknown-size", None, None, old_time, new_time, True, "long", 0),
            ("no-version", None, None, None, None, True, "long", 0),
            ("bad-version", None, None, "unavailable", "unavailable", True, "long", 0),
            ("lost-version", 3, 3, old_time, None, True, "new", 0),
            ("revoked", 3, 3, old_time, old_time, False, "new", 0),
        ):
            with self.subTest(case=case):
                dest = self.root / (case + ".zip")
                cmd = "lms archive --all --resume --output".split() + [str(dest)]
                activity = dict(id=80, title="资料", type="material", published=True, updated_at=before)
                first = dict(id=1, name="notes", size=size, allow_download=True, deleted=False)
                blob = "/api/uploads/1/blob"
                last = "/api/uploads/2/blob"
                self.responses.update({
                    "/api/courses/1/activities": dict(activities=[activity]),
                    "/api/activities/80": dict(published=True, uploads=[first, dict(first, id=2, size=2)]),
                    blob: "old", last: requests.Timeout(),
                })
                self.assertEqual(self.invoke(cmd, 4)["error"]["code"], "NETWORK_ERROR")
                self.assertFalse(dest.exists())
                self.paths.clear()
                activity.update(updated_at=after)
                first.update(size=new_size, allow_download=allowed)
                self.responses.update({blob: content, last: "ok"})
                result = self.invoke(cmd)["data"]
                self.assertEqual(result["reused_files"], reused)
                self.assertEqual(self.paths.count(blob), int(allowed) - reused)
                with ZipFile(dest) as archive:
                    member = "courses/1/80/1-notes"
                    if allowed:
                        self.assertEqual(archive.read(member), content.encode())
                    else:
                        self.assertNotIn(member, archive.namelist())
                        self.assertIn(b"restricted", archive.read("manifest.json"))
