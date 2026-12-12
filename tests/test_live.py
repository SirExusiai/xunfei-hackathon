"""通过真实服务类与合成 HTTP 响应验证字段、网络路径及命令语义。"""
from contextlib import redirect_stdout
from datetime import date
from importlib.util import find_spec
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

LIVE = all(find_spec(name) for name in ("requests", "lxml", "fake_useragent", "Crypto"))
if LIVE:
    import requests
    from Crypto.PublicKey import RSA
    from xjtu_agent import auth, live, store
    from xjtu_agent.cli import main
    from xjtu_agent.core import CampusError
    from xjtu_agent.mock import MockCampus


def reply(request, body, url=None, status=200):
    r = requests.Response()
    r.status_code = status
    r.url = url or request.url
    r.request = request
    r.encoding = "utf-8"
    r._content = (body if isinstance(body, str) else json.dumps(body)).encode()
    return r


@unittest.skipUnless(LIVE, "请安装 .[live] 以运行真实适配器回放")
class CampusTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.dict(os.environ, XJTU_STATE_DIR=str(Path(temp.name) / "state"), XJTU_MOCK="0"))
        self.s = auth.Session("undergrad", {"ua": "demo", "sites": ["academic", "attendance", "lms"]})
        self.addCleanup(self.s.close)
        self.api = live.LiveCampus(self.s)
        self.mock = MockCampus(date(2026, 12, 11))
        self.args = SimpleNamespace(start=date(2026, 12, 14), end=date(2026, 12, 20), source="attendance",
                                    page=1, page_size=20, campus="兴庆校区", building="主楼A",
                                    date=date(2026, 12, 14), section=3, end_section=4, course_id=None)

    def transport(self, answers):
        def send(request, **options):
            self.assertIsNotNone(options.get("timeout"))
            key = (request.method, urlsplit(request.url).path)
            if key not in answers:
                self.fail(f"未预期的请求 {key}")
            return reply(request, answers[key])
        self.enterContext(patch.object(requests.adapters.HTTPAdapter, "send", side_effect=send))

    def schema(self, operation):
        actual = getattr(self.api, operation)(self.args)
        sample = getattr(self.mock, operation)(self.args)
        self.assertEqual(set(actual[0]), set(sample[0]))
        return actual

    def test_attendance_schedule_and_flow(self):
        term = dict(semesterId=1, academicYear="2026-2027", semesterName="第一学期", startDate="2026-12-07", endDate="2027-01-31")
        course = dict(courseName="数学", teacherName="甲", classroomName="A", dayOfWeek=1,
                      startSection=1, endSection=2, weekRanges="2,4")
        self.transport({("GET", "/sa/student/service/timetable/semesters"): {"code": 0, "data": [term]},
                        ("GET", "/sa/student/service/timetable/weekly"): {"code": 0, "data": {"courses": [course]}},
                        ("POST", "/sa/student/pc/attendance-streams/page"): {"code": 0, "data": {"total": 1, "rows": [
                            dict(id="private", classroomName="A", collectTime="2026-12-14 07:58:00", effective=True)]}}})
        lessons = self.schema("schedule")
        self.assertEqual([(r["date"], r["end"]) for r in lessons], [("2026-12-14", "09:50")])
        self.assertEqual(self.schema("attendance")[0]["status"], "valid")
        self.s.role = "graduate"
        self.assertEqual(live.LiveCampus(self.s).schedule(self.args), lessons)

    def test_jwxt_rows_grades_exams_schedule(self):
        def table(key, rows):
            return {"datas": {key: {"rows": rows}}}
        base = "/jwapp/sys/"
        self.transport({("POST", base + "wdkb/modules/jshkcb/dqxnxq.do"): table("dqxnxq", [{"DM": "2026-2027-1"}]),
                        ("POST", base + "wdkb/modules/jshkcb/cxjcs.do"): table("cxjcs", [{"XQKSRQ": "2026-12-07 00:00:00"}]),
                        ("POST", base + "wdkb/modules/xskcb/xskcb.do"): table("xskcb", [dict(KCM="数学", SKZC="01", SKXQ="1", KSJC="1", JSJC="2")]),
                        ("POST", base + "studentWdksapApp/modules/wdksap/wdksap.do"): table("wdksap", [dict(KCM="数学", KSSJMS="2026-12-17 9：00—11：00（周四）")]),
                        ("POST", base + "cjcx/modules/cjcx/xscjcx.do"): table("xscjcx", [dict(KCM="物理", XF="3", ZCJ="良好", XFJD=None)])})
        self.assertEqual(self.schema("exams")[0]["start"], "09:00")
        self.assertEqual(self.schema("grades")[0]["score"], "良好")
        self.args.source = "jwxt"
        self.assertEqual(self.schema("schedule")[0]["date"], "2026-12-14")

    def test_graduate_grades_and_no_exam_endpoint(self):
        self.transport({("GET", "/pyxx/pygl/xscjcx/index"): '<table id="sample-table-1"><tr></tr><tr><td>数学</td><td>2</td><td>秋</td><td>87</td><td>2026-10-09</td></tr></table>'})
        self.s.role = "graduate"
        graduate = live.LiveCampus(self.s)
        self.assertEqual(graduate.grades(self.args)[0]["score"], "87.0")
        with self.assertRaises(CampusError) as ex:
            live.fetch("exams", self.args, ("v", "graduate", {}))
        self.assertEqual(ex.exception.code, "UNSUPPORTED")

    def test_room_role_lookup_and_fields(self):
        prefix = "/jwapp/"
        self.transport({("GET", prefix + "sys/homeapp/api/home/currentUser.do"): {"code": "0", "datas": {"userGroups": [
            dict(roleName="学生", currentRole=True, roleId="student")]}},
            ("POST", prefix + "code/83a986fc-e677-400e-99a4-c7bb39c2ca35.do"): {"datas": {"code": {"rows": [dict(name="兴庆校区", id="c")]}}},
            ("POST", prefix + "code/551fbcc3-cf07-4566-af1e-fc7ce272ddc1.do"): {"datas": {"code": {"rows": [dict(name="主楼A", id="b")]}}},
            ("POST", prefix + "sys/kxjas/modules/kxjscx/cxkxjs.do"): {"datas": {"cxkxjs": {"rows": [
                dict(JASLXDM=1, JASMC="主楼A-101", JXLDM_DISPLAY="主楼A", JASLXDM_DISPLAY="教室",
                     SKZWS=42, KSZWS=20, XXXQDM_DISPLAY="兴庆校区")]}}}})
        self.assertEqual(self.schema("classrooms")[0]["capacity"], 42)

    def test_lms_submission_status_and_timezone(self):
        course = dict(id=1, name="数学", course_code="M", course_type=1, academic_year=dict(id=1, name="学年", code="1"),
                      semester=dict(id=1, name="秋", code="1", real_name="秋"), course_attributes=dict(published=True, student_count=1))
        activity = dict(id=2, type="homework", published=True, title="练习", course_id=1)
        answers = {("POST", "/api/my-courses"): {"courses": [course]},
                   ("GET", "/api/courses/1/activities"): {"activities": [activity, dict(type="lesson")]},
                   ("GET", "/api/activities/2"): {**activity, "submit_by_group": False, "user_submit_count": 0, "end_time": "2026-12-15T12:00:00Z"}}
        self.transport(answers)
        self.assertEqual(self.schema("courses"), [dict(id=1, course="数学", term=None, start_date=None, end_date=None)])
        task = self.schema("assignments")[0]
        self.assertEqual((task["status"], task["due_at"]), ("pending", "2026-12-15T20:00:00+08:00"))
        answers[("GET", "/api/activities/2")].update(submit_by_group=True, group_id=8)
        answers[("GET", "/api/activities/2/groups/8/submission_list")] = {"list": [dict(submitted_at="2026-12-01")]}
        self.assertEqual(self.api.assignments(self.args)[0]["status"], "submitted")
        del answers[("GET", "/api/activities/2")]["group_id"]
        self.assertEqual(self.api.assignments(self.args)[0]["status"], "unknown")

    def test_login_expiry_cannot_leak_response(self):
        store.save("undergrad", self.s.snapshot())
        def respond(req, **kwargs):
            return reply(req, "<html>private-test-value</html>", "https://login.xjtu.edu.cn/cas/login?ticket=private-test-value")
        self.enterContext(patch.object(requests.adapters.HTTPAdapter, "send", side_effect=respond))
        with redirect_stdout(io.StringIO()) as out:
            code = main(["exams", "list", "--json"])
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out.getvalue())["error"]["code"], "AUTH_EXPIRED")
        self.assertNotIn("private-test-value", out.getvalue())

    def test_store_roundtrip_refresh_logout_race(self):
        self.s.cookies.set("sample", "dummy-cookie", domain="login.xjtu.edu.cn", path="/cas", secure=True)
        self.s.headers["X-Business-Token"] = "demo-token"
        store.save("undergrad", self.s.snapshot())
        version, role, saved = store.read()
        with auth.Session(role, saved) as restored:
            self.assertEqual(restored.snapshot(), self.s.snapshot())
            self.assertEqual(next(iter(restored.cookies)).path, "/cas")
        if os.name == "nt":
            self.assertNotIn(b"dummy-cookie", (store.directory() / "session.sqlite3").read_bytes())
        store.logout()
        store.save(role, saved, previous=version)
        self.assertIsNone(store.read())

    def test_attendance_token_scoped_to_its_host(self):
        self.s.headers["X-Business-Token"] = "fake"
        headers = []
        def send(request, **kwargs):
            headers.append(request.headers.get("X-Business-Token"))
            return reply(request, {})
        self.enterContext(patch.object(requests.adapters.HTTPAdapter, "send", side_effect=send))
        for host in ["bk-kq.xjtu.edu.cn", "lms.xjtu.edu.cn", "login.xjtu.edu.cn.example.org"]:
            self.s.get(f"https://{host}/")
        self.assertEqual(headers, ["fake", None, None])

    def test_stale_site_ticket_renews_once_with_sso(self):
        token_key = "X-Business-Token"
        self.s.headers[token_key] = "synthetic-old"
        store.save(self.s.role, self.s.snapshot())
        requests_seen = []
        def send(req, **kwargs):
            path = urlsplit(req.url).path
            requests_seen.append(path)
            if path.endswith("/student-pc"):
                self.assertNotIn(token_key, req.headers)
                return reply(req, "<html>回调</html>", "https://bk-kq.xjtu.edu.cn/?ticket=fake&loginRequestId=1")
            if path.endswith("/exchange"):
                self.assertEqual(json.loads(req.body)["ticket"], "fake")
                return reply(req, {"code": 0, "data": {"tokenValue": "synthetic-new"}})
            if path.endswith("/page") and req.headers[token_key] == "synthetic-old":
                return reply(req, {}, status=401)
            self.assertEqual(req.headers[token_key], "synthetic-new")
            return reply(req, {"code": 0, "data": {"rows": [], "total": 0}})
        self.enterContext(patch.object(requests.adapters.HTTPAdapter, "send", side_effect=send))
        rows = live.run("attendance", self.args, store.read())
        self.assertEqual(rows, [])
        self.assertEqual(len(requests_seen), 4)
        self.assertEqual(store.read()[2]["attendance_token"], "synthetic-new")

    def test_status_and_logout_in_separate_processes(self):
        self.s.cookies.set("fake", "only-in-test", domain="login.xjtu.edu.cn")
        store.save("undergrad", self.s.snapshot())
        for cmd, expected in [("status", "saved"), ("logout", "absent")]:
            raw = subprocess.check_output([sys.executable, "-m", "xjtu_agent", "auth", cmd, "--json"], encoding="utf-8")
            self.assertEqual(json.loads(raw)["data"]["session"], expected)
            self.assertNotIn("only-in-test", raw)
        self.assertIsNone(store.read())

    def test_cas_mfa_captcha_and_identity(self):
        public_key = RSA.generate(1024).public_key().export_key().decode()
        cas = "https://login.xjtu.edu.cn/cas/login"
        calls = []
        def send(req, **kwargs):
            path = urlsplit(req.url).path
            calls.append(path)
            if path.endswith("/index.do"):
                return reply(req, '<input name="execution" value="e1">', cas)
            if path.endswith("/publicKey"):
                return reply(req, public_key)
            if path.endswith("/detect"):
                return reply(req, {"data": {"state": "synthetic", "need": True}})
            if path.endswith("/securephone"):
                return reply(req, {"code": 0, "data": {"gid": "demo", "securePhone": "***"}})
            if path.endswith("/send") or path.endswith("/valid"):
                return reply(req, {"code": 0, "data": {"status": 2}})
            if path.endswith("captcha.jpg"):
                return reply(req, "image-fixture")
            if path == "/cas/login":
                form = parse_qs(req.body)
                if "password" in form:
                    self.assertTrue(form["password"][0].startswith("__RSA__"))
                    self.assertEqual(form["captcha"], ["abcd"])
                    return reply(req, '<input name="execution" value="e2"><div class="account-wrap"><div class="name">本科生</div><el-radio class="checkbox-radio" label="synthetic-label"></el-radio></div>')
                self.assertEqual(form["username"], ["synthetic-label"])
                self.assertEqual(form["trustAgent"], ["false"])
                return reply(req, "<html>欢迎</html>")
            self.fail(path)
        self.enterContext(patch.object(requests.adapters.HTTPAdapter, "send", side_effect=send))
        self.enterContext(patch.object(auth, "require_terminal"))
        self.enterContext(patch.object(auth, "prompt", side_effect=["example", "abcd", "y"]))
        self.enterContext(patch.object(auth, "getpass", side_effect=["example-password", "123456"]))
        auth.authorize(self.s, "academic", interactive=True, captcha=True)
        self.assertIn("/attest/api/guard/securephone/valid", calls)
        self.assertNotIn("example-password", json.dumps(self.s.snapshot()))

    def test_query_does_not_send_sms_or_prompt(self):
        def send(req, **kwargs):
            return reply(req, '<input name="execution" value="e">', "https://login.xjtu.edu.cn/cas/login")
        network = self.enterContext(patch.object(requests.adapters.HTTPAdapter, "send", side_effect=send))
        with self.assertRaises(CampusError) as ex:
            auth.authorize(self.s, "lms")
        self.assertEqual(ex.exception.code, "AUTH_EXPIRED")
        self.assertEqual(network.call_count, 1)
