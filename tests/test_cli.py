import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class CommandTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name) / "state"
        self.env = dict(os.environ, XJTU_MOCK="0", XJTU_MOCK_DATE="2026-12-11", XJTU_STATE_DIR=str(self.state))

    def invoke(self, *args, code=0):
        result = subprocess.run([sys.executable, "-m", "xjtu_agent", *args], cwd=ROOT, env=self.env,
                                capture_output=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=15)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return result.stdout

    def test_all_mock_queries_and_no_session_file(self):
        for cmd in ["schedule today", "schedule tomorrow", "schedule week --next", "exams list", "grades list",
                    "attendance list", "lms courses", "lms assignments list", "classrooms search --campus 兴庆校区 --section 3"]:
            with self.subTest(cmd=cmd):
                obj = json.loads(self.invoke(*cmd.split(), "--mock", "--json"))
                self.assertIsInstance(obj["data"], list)
                self.assertEqual(obj["meta"]["source"], "mock")
                self.assertTrue(obj["ok"])
        self.assertFalse(self.state.exists())

    def test_date_range_and_filters(self):
        obj = json.loads(self.invoke("--mock", "schedule", "--json", "week", "--next"))
        self.assertEqual((obj["meta"]["start_date"], obj["meta"]["end_date"]), ("2026-12-14", "2026-12-20"))
        self.assertEqual(len(obj["data"]), 5)
        rows = json.loads(self.invoke("lms", "assignments", "list", "--mock", "--json", "--pending", "--course-id", "102"))["data"]
        self.assertEqual([(r["id"], r["status"]) for r in rows], [(201, "pending")])
        args = ["--mock", "classrooms", "search", "--campus", "兴庆校区", "--building", "主楼A", "--section", "3", "--json"]
        self.assertEqual(len(json.loads(self.invoke(*args, "--end-section", "4"))["data"]), 1)
        self.assertEqual(json.loads(self.invoke(*args, "--end-section", "5"))["data"], [])

    def test_pure_json_for_invalid_input(self):
        for cmd in ["schedule week --date 2026-02-30", "schedule week --date 2026-12-11 --next",
                    "classrooms search --campus 兴庆校区 --section 0", "attendance list --page-size 101",
                    "lms assignments list --course-id 0", "bogus", ""]:
            with self.subTest(cmd=cmd):
                error = json.loads(self.invoke("--json", "--mock", *cmd.split(), code=2))["error"]
                self.assertEqual(error["code"], "INVALID_ARGUMENT")

    def test_absent_session_and_mock_isolation(self):
        self.assertEqual(json.loads(self.invoke("auth", "status", "--json"))["data"]["session"], "absent")
        self.assertEqual(json.loads(self.invoke("exams", "list", "--json", code=3))["error"]["code"], "AUTH_REQUIRED")
        self.assertEqual(json.loads(self.invoke("--mock", "auth", "logout", "--json", code=5))["error"]["code"], "UNSUPPORTED")
        self.assertFalse(self.state.exists())

    def test_help_and_version(self):
        self.assertIn("节次", self.invoke("classrooms", "search", "--help"))
        from xjtu_agent import __version__
        self.assertIn(__version__, self.invoke("--version"))
        self.assertTrue(json.loads(self.invoke("--json", "lms", "assignments", "--help"))["ok"])

    def test_offline_demo(self):
        result = subprocess.run([sys.executable, "demo/run.py"], cwd=ROOT, env=self.env, capture_output=True,
                                encoding="utf-8", timeout=15, check=True)
        self.assertEqual(result.stdout.count("$ xjtu --mock"), 3)
        for day in range(14, 21):
            self.assertIn(f"2026-12-{day} 周", result.stdout)
        self.assertFalse(self.state.exists())
