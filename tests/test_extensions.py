"""0.2 的账号、认证路由、只读接口和离线合同回归。"""
from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from test_live import LIVE, reply
from xjtu_agent import store
from xjtu_agent.cli import main
from xjtu_agent.core import CampusError
from xjtu_agent.exports import save_file

if LIVE:
    import requests
    from xjtu_agent import auth, live


class ExtensionCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.dict(os.environ, XJTU_STATE_DIR=str(self.root / "state"), XJTU_MOCK="0",
                                     XJTU_MOCK_DATE="2026-12-11"))

    def invoke(self, cmd, code=0):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            got = main([*cmd, "--json"])
        self.assertEqual(got, code, out.getvalue())
        return json.loads(out.getvalue())


class MockExtensions(ExtensionCase):
    def test_discovery_and_filters(self):
        def data(command):
            return self.invoke(["--mock", *command.split()])["data"]
        self.assertEqual(data("auth accounts")[0]["profile"], "demo")
        term = data("schedule terms")[0]
        result = self.invoke(["--mock", "schedule", "term", "--term", term["term"]])
        self.assertEqual(result["meta"]["end_date"], term["end"])
        self.assertGreater(len(result["data"]), 50)
        self.assertEqual(data("grades summary --course 线性代数（示例）")["weighted_average"], 88)
        self.assertEqual(data("exams list --term 2010-2011-1"), [])
        self.assertEqual(data("attendance records --from 2026-12-10")[0]["status"], "normal")
        self.assertEqual(data("attendance records --page 2"), [])
        self.assertEqual(data("lms replays list --course-id 102")[0]["id"], 401)
        self.assertEqual(data("lms replays tracks --lesson-id 401")[0]["id"], 501)
        self.assertIn("year", data("calendar list")[0])
        floor = data("library floors")[0]["floor"]
        area = data("library areas --floor " + floor)[0]["area"]
        self.assertEqual(data("library seats --available --area " + area), [dict(seat_id="A01", available=True)])
        self.assertIn("seat_id", data("library booking"))
        year = data("fitness years")[0]["year_num"]
        self.assertTrue(data("fitness scores --year " + year)["items"])
        self.assertEqual(data("card balance")["balance_cents"], 4500)
        self.assertEqual(data("card transactions --page 2"), dict(total=1, records=[]))
        self.assertFalse(store.directory().exists())

    def test_files_and_no_overwrite(self):
        svg = self.root / "rooms.svg"
        cmd = ["--mock", "classrooms", "search", "--campus", "兴庆校区", "--section", "3", "--source", "public",
               "--export-svg", str(svg)]
        self.assertEqual(self.invoke(cmd)["meta"]["export"]["bytes"], svg.stat().st_size)
        self.assertIn("主楼A", svg.read_text("utf-8"))
        self.assertEqual(self.invoke(cmd, 6)["error"]["code"], "FILE_EXISTS")
        attachment = self.root / "sample.txt"
        cmd = ["--mock", "lms", "attachments", "download", "--assignment-id", "201", "--upload-id", "301", "--output", str(attachment)]
        data = self.invoke(["--mock", "lms", "assignments", "show", "201"])["data"]["attachments"][0]
        self.assertEqual(self.invoke(cmd)["data"]["bytes"], data["size"])
        self.assertEqual(self.invoke(cmd, 6)["error"]["code"], "FILE_EXISTS")
        replay = self.root / "sample.y4m"
        self.invoke(["--mock", "lms", "replays", "download", "--lesson-id", "401", "--track-id", "501", "--output", str(replay)])
        self.assertTrue(replay.read_bytes().startswith(b"YUV4MPEG2"))
        def interrupted():
            yield b"first"
            raise OSError("network stream stopped")
        with self.assertRaises(OSError):
            save_file(self.root / "partial", interrupted())
        self.assertEqual(set(self.root.iterdir()), {attachment, svg, replay})

    def test_invalid_options(self):
        for cmd in ["grades summary --course 不存在", "card transactions --from 2026-12-12 --to 2026-01-01",
                    "schedule term --term xyz", "library areas --floor nope", "fitness scores --year y",
                    "lms replays download --lesson-id -1 --track-id 1 --output a"]:
            self.assertEqual(self.invoke(["--mock", *cmd.split()], 2)["error"]["code"], "INVALID_ARGUMENT")


@unittest.skipUnless(LIVE, "需要真实模式依赖")
class LiveExtensions(ExtensionCase):
    def transport(self, responder):
        return self.enterContext(patch.object(requests.adapters.HTTPAdapter, "send", side_effect=responder))

    def session(self, **data):
        session = auth.Session("undergrad", {"ua": "fixture", **data})
        self.addCleanup(session.close)
        return session

    def test_migration_switch_logout_and_stale_write(self):
        store.directory().mkdir(mode=0o700)
        with closing(sqlite3.connect(store.directory() / "session.sqlite3")) as db, db:
            db.execute("CREATE TABLE session (id INTEGER, version TEXT, role TEXT, payload BLOB)")
            db.execute("INSERT INTO session VALUES(1, 'legacy', 'undergrad', ?)", (store.protect({"ua": "A"}),))
        self.assertEqual(store.read(), ("legacy", "undergrad", {"ua": "A"}))
        store.save("graduate", {"ua": "B"}, profile="研")
        self.assertEqual(self.invoke(["auth", "status"])["data"]["profile"], "研")
        self.invoke(["auth", "use", "absent"], 3)
        self.assertEqual(store.read()[2]["ua"], "B")
        store.save("undergrad", {"ua": "A2"}, previous="legacy")
        self.assertEqual(store.read(profile="default")[2]["ua"], "A2")
        self.assertEqual(self.invoke(["--profile", "default", "auth", "status"])["data"]["role"], "undergrad")
        self.invoke(["auth", "use", "default"])
        version = store.read()[0]
        self.invoke(["auth", "logout", "--profile", "default"])
        store.save("undergrad", {}, previous=version)
        self.assertIsNone(store.read())
        self.assertEqual(self.invoke(["auth", "accounts"])["data"],
                         [dict(profile="研", role="graduate", active=False, network="direct", networks=["direct"])])
        self.assertEqual(store.read(profile="研")[2]["ua"], "B")

    def test_qr_authorization_and_cleanup(self):
        self.enterContext(patch.object(auth.qr_popup, "open_window", return_value=None))
        self.enterContext(patch.object(auth, "require_terminal"))
        cas = "https://login.xjtu.edu.cn/cas/login"
        statuses = iter(("1", "2", "3"))
        def respond(req, **kw):
            path = urlsplit(req.url).path
            if path.endswith("index.do"):
                return reply(req, '<input name="execution" value="e">', cas)
            if path.endswith("qrcode"):
                return reply(req, "qr-image")
            if path.endswith("comet"):
                return reply(req, {"code": 0, "data": {"stateKey": "fixture-state", "qrCode": {"status": next(statuses), "userId": "fixture-user"}}})
            self.assertEqual(req.url, cas)
            self.assertEqual(parse_qs(req.body)["_eventId"], ["submitQrCodeKey"])
            return reply(req, "<html>成功</html>")
        self.transport(respond)
        session = self.session()
        with redirect_stderr(io.StringIO()) as log:
            auth.authorize(session, "academic", interactive=True, qr=True)
        self.assertIn("academic", session.sites)
        qr_file = log.getvalue().split("请打开 ")[1].split("，")[0]
        self.assertFalse(Path(qr_file).exists())
        self.assertNotIn("fixture-state", log.getvalue() + json.dumps(session.snapshot()))
        driver = SimpleNamespace(get_qrcode_image=lambda: b"qr", poll_qrcode_status=lambda: SimpleNamespace(status=auth.QRCodeLoginStatus.CANCELLED))
        with self.assertRaises(CampusError) as error, redirect_stderr(io.StringIO()):
            auth.scan(driver, {})
        self.assertEqual(error.exception.exit_code, 130)

    def test_gateway_routes_and_credentials(self):
        session = self.session(network="webvpn", sites=["gateway"])
        session.headers.update({"X-Business-Token": "test-only", "Synjones-Auth": "test-only"})
        seen = []
        def respond(req, **options):
            seen.append((req.url, dict(req.headers)))
            return reply(req, {})
        self.transport(respond)
        working = "https://bk-kq.xjtu.edu.cn/sa/data"
        school = "https://lms.xjtu.edu.cn/api/my-courses"
        session.get(working, headers={"Referer": school})
        session.get(school)
        self.assertEqual(seen[0][0], auth.getVPNUrl(working))
        self.assertEqual(seen[0][1]["Referer"], auth.getVPNUrl(school))
        self.assertIn("X-Business-Token", seen[0][1])
        self.assertNotIn("X-Business-Token", seen[1][1])
        self.assertNotIn("Synjones-Auth", seen[0][1])
        session.gateway_login = True
        session.get(auth.WEBVPN_LOGIN_URL)
        self.assertEqual(seen[-1][0], auth.WEBVPN_LOGIN_URL)
        with self.assertRaises(CampusError) as ex:
            live.fetch("balance", SimpleNamespace(), ("v", "undergrad", session.snapshot()))
        self.assertEqual(ex.exception.code, "UNSUPPORTED")

    def test_public_rooms_and_calendar_without_session(self):
        state = {"status": 200, "rows": {"兴庆校区": {"A": {"101": {"size": 30, "status": [0, 1] + [0] * 9}}}}}
        def respond(req, **options):
            self.assertNotIn("Cookie", req.headers)
            if "dean.xjtu" in req.url:
                return reply(req, '<a href="/2026-2027.jpg"><img src="thumb"></a>')
            return reply(req, state["rows"], status=state["status"])
        self.transport(respond)
        cmd = "classrooms search --source public --campus 兴庆校区 --section 1".split()
        self.assertEqual(self.invoke(cmd)["data"][0]["room"], "101")
        empty = self.invoke(cmd + ["--end-section", "2"])
        self.assertEqual(empty["data"], [])
        self.assertIn("--source jwxt", empty["meta"]["next_step"])
        state["status"] = 404
        missing = self.invoke(["--network", "webvpn", *cmd], 4)["error"]
        self.assertEqual(missing["code"], "DATA_UNAVAILABLE")
        self.assertEqual(missing["alternative_source"], "jwxt")
        self.assertNotIn("auth_login_args", missing)
        self.assertEqual(self.invoke(["calendar", "list"])["data"][0]["year"], "2026-2027")
        self.assertFalse(store.directory().exists())

    def test_library_fitness_and_card_fields(self):
        data = {
            urlsplit(auth.ATTENDANCE_WEBVPN_URL).path: "校园网",
            "/qspace": {"sp": {"eastA": "东区"}},
            "/qseat": {"seat": {"A01": 0, "A02": 1}},
            "/my/": '<div class="well"><hr/>东区&nbsp;A01<div class="cta-button"><h3>已入馆</h3></div></div>',
            "/fitness/fitnessYear": {"status": 1, "data": {"list": [{"year_num": "2024", "name": "示例学年", "checked": 1}]}},
            "/Report/getStudentScore": {"status": 1, "data": {"student_name": "private", "total_score": "84", "jump_score": "75"}},
            "/tsm/queryCard": {"code": 200, "data": {"card": [{"elec_accamt": 5000, "unsettle_amount": 0}]}},
            "/personal/turnover": {"code": 200, "data": {"total": 1, "records": [{"tranamt": 230, "typeFrom": "2",
                "turnoverType": "消费", "cardBalance": 4770, "toMerchant": "食堂", "fromAccount": 12345}]}},
        }
        def respond(req, **options):
            path = urlsplit(req.url).path
            return reply(req, next(v for k, v in data.items() if path.endswith(k)))
        self.transport(respond)
        store.save("undergrad", self.session(sites=["fitness", "card", "library"]).snapshot())
        for cmd, expected in [
            ("library areas --floor xingqing2floor", [{"area": "eastA", "name": "东区"}]),
            ("library seats --area eastA --available", [{"seat_id": "A01", "available": True}]),
            ("library booking", {"seat_id": "A01", "area": "东区", "status": "已入馆"}),
        ]:
            self.assertEqual(self.invoke(cmd.split())["data"], expected)
        self.assertEqual(self.invoke("fitness years".split())["data"][0]["year_num"], "2024")
        scores = self.invoke("fitness scores --year 2024".split())["data"]
        self.assertNotIn("private", str(scores))
        self.assertEqual(scores["items"][2]["score"], "75")
        self.assertEqual(self.invoke("card balance".split())["data"]["balance_cents"], 5000)
        rows = self.invoke("card transactions".split())["data"]["records"]
        self.assertEqual(rows[0]["amount_cents"], -230)
        self.assertNotIn("12345", str(rows))

    def test_fitness_score_distinguishes_empty_from_outage_and_zero(self):
        store.save("undergrad", self.session(sites=["fitness"]).snapshot())
        cmd = "fitness scores --year 2024".split()
        body = dict(status=1, info="未查询到该学年体测成绩", data=[])
        self.transport(lambda req, **kw: reply(req, body))
        result = self.invoke(cmd)
        self.assertIsNone(result["data"])
        self.assertIn("无记录", result["meta"]["message"])
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(cmd), 0)
        self.assertIn("2024 学年体测成绩无记录", out.getvalue())
        body.update(info="服务异常", status=0)
        self.assertEqual(self.invoke(cmd, 4)["error"]["code"], "UPSTREAM_ERROR")
        body.update(status=1, info="未知格式", data=[1])
        self.assertFalse(self.invoke(cmd, 4)["ok"])
        body.update(data={"total_score": "0"})
        self.assertEqual(self.invoke(cmd)["data"]["total_score"], "0")

    def test_fitness_years_recovers_from_gateway_error_once(self):
        store.save("undergrad", self.session(sites=["fitness"]).snapshot())
        rows = [dict(year_num="2024", name="示例学年", checked=True)]
        def respond(req, **options):
            self.assertTrue(req.url.endswith("/fitness/fitnessYear"))
            self.assertEqual((req.method, req.body), ("POST", "from=1"))
            if sent.call_count == 1:
                return reply(req, "<title>Bad Gateway</title>", status=502)
            return reply(req, {"status": 1, "data": {"list": rows}})

        sent = self.transport(respond)
        with patch("xjtu_agent.upstream.fitness.score.time.sleep") as wait, patch.object(auth, "authorize") as login:
            self.assertEqual(self.invoke(["fitness", "years"])["data"], rows)
        wait.assert_called_once_with(1)
        login.assert_not_called()
        self.assertEqual(sent.call_count, 2)

    def test_fitness_outage_preserves_session_and_never_prompts(self):
        store.save("undergrad", self.session(sites=["fitness"]).snapshot())
        before = store.read()
        def respond(req, **options):
            body = '<input name="execution"><input name="password">private-fixture'
            return reply(req, body, status=502)

        sent = self.transport(respond)
        with patch("xjtu_agent.upstream.fitness.score.time.sleep"), patch.object(auth, "authorize") as login:
            for cmd in ("fitness years", "auth status --check --service fitness", "auth login --service fitness"):
                with self.subTest(cmd=cmd):
                    sent.reset_mock()
                    result = self.invoke(cmd.split(), 4)
                    self.assertFalse(result["ok"])
                    self.assertNotIn("data", result)
                    self.assertEqual(result["error"]["code"], "FITNESS_UNAVAILABLE")
                    self.assertIn("HTTP 502", result["error"]["message"])
                    self.assertIn("学年查询", result["error"]["message"])
                    self.assertNotIn("private-fixture", str(result))
                    self.assertEqual(sent.call_count, 2)
                    self.assertEqual(store.read(), before)
        login.assert_not_called()

    def test_fitness_does_not_retry_login_or_user_info(self):
        store.save("undergrad", self.session(sites=["academic"]).snapshot())
        before = store.read()
        callback = ("https://tyxylp.xjtu.edu.cn/view/#/home?uid=1&token=private-fixture"
                    "&school_id=1&term_id=1&student_num=hidden-student&card_id=1&user_type=1")
        def respond(req, **options):
            if req.url == auth.FITNESS_LOGIN_URL:
                if sent.call_count == fail_at:
                    return reply(req, "private-fixture", status=502)
                return reply(req, "", callback)
            self.assertEqual(req.url, auth.FitnessLaunch.USER_INFO_URL)
            return reply(req, {"info": "private-fixture"}, status=503)

        sent = self.transport(respond)
        for fail_at, expected in [(1, "HTTP 502"), (2, "HTTP 502"), (3, "HTTP 503")]:
            with self.subTest(fail_at=fail_at):
                sent.reset_mock()
                error = self.invoke(["fitness", "years"], 4)["error"]
                self.assertEqual(error["code"], "FITNESS_UNAVAILABLE")
                self.assertIn(expected, error["message"])
                self.assertIn("会话初始化" if fail_at == 3 else "登录入口", error["message"])
                self.assertNotIn("private-fixture", str(error))
                self.assertNotIn("hidden-student", str(error))
                self.assertEqual(sent.call_count, fail_at)
                self.assertEqual(store.read(), before)

    def test_fitness_limits_retry_to_eligible_year_lookup(self):
        store.save("undergrad", self.session(sites=["fitness"]).snapshot())
        def respond(req, **options):
            result = reply(req, "", url, status=status)
            if retry_after:
                result.headers["Retry-After"] = "300"
            return result

        sent = self.transport(respond)
        for cmd, status, url, retry_after, code in [
            ("fitness years", 503, None, True, "FITNESS_UNAVAILABLE"),
            ("fitness years", 500, None, False, "FITNESS_UNAVAILABLE"),
            ("fitness scores --year 2024", 502, None, False, "FITNESS_UNAVAILABLE"),
            ("fitness years", 502, "https://example.invalid/error", False, "UPSTREAM_ERROR"),
            ("fitness years", 502, "https://login.xjtu.edu.cn/cas/login", False, "UPSTREAM_ERROR"),
            ("fitness years", 403, None, False, "ACCESS_DENIED"),
        ]:
            with self.subTest(cmd=cmd, status=status, url=url), patch("xjtu_agent.upstream.fitness.score.time.sleep") as wait:
                sent.reset_mock()
                error = self.invoke(cmd.split(), 5 if status == 403 else 4)["error"]
                self.assertEqual(error["code"], code)
                self.assertEqual(sent.call_count, 1)
                wait.assert_not_called()

    def test_fitness_http_error_in_terminal_is_safe(self):
        store.save("undergrad", self.session(sites=["fitness"]).snapshot())
        def respond(req, **options):
            return reply(req, "private-body", req.url + "?ticket=private-query", status=504)
        sent = self.transport(respond)
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(["fitness", "years"]), 4)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("体测学年查询", err.getvalue())
        self.assertIn("HTTP 504", err.getvalue())
        self.assertNotIn("private", err.getvalue())
        self.assertEqual(sent.call_count, 1)

    def test_term_ranges_attendance_and_filtered_score(self):
        term = dict(semesterId=1, academicYear="2025-2026", semesterName="第二学期",
                    startDate="2026-03-02", endDate="2026-03-15")
        rows = [dict(KCM="A", XF=2, ZCJ=80, XFJD=3), dict(KCM="B", XF=1, ZCJ="通过", XFJD=4)]
        def respond(req, **options):
            path = urlsplit(req.url).path
            if path.endswith("semesters"):
                return reply(req, {"code": 0, "data": [term]})
            if path.endswith("weekly"):
                return reply(req, {"code": 0, "data": {"courses": [dict(courseName="A", teacherName="T", classroomName="R",
                    dayOfWeek=1, startSection=1, endSection=2, weekRanges="1-2")]}})
            if path.endswith("attendance-records/page"):
                self.assertEqual(json.loads(req.body)["data"]["startDate"], "2026-03-01")
                record = dict(resultId=5, semesterId=1, startSection=1, endSection=2, courseWeek=1,
                              classroomName="R", teacherName="T", attendanceStatus="ABSENT", attendanceDate="2026-03-02")
                return reply(req, {"code": 0, "data": {"rows": [record]}})
            self.assertIn("2025-2026-2", str(parse_qs(req.body)))
            return reply(req, {"datas": {"xscjcx": {"rows": rows}}})
        self.transport(respond)
        store.save("undergrad", self.session(sites=["academic", "attendance"]).snapshot())
        self.assertEqual(self.invoke("schedule terms".split())["data"][0]["term"], "2025-2026-2")
        self.assertEqual(len(self.invoke("schedule term --term 2025-2026-2".split())["data"]), 2)
        self.assertEqual(self.invoke("attendance records --from 2026-03-01".split())["data"][0]["status"], "absence")
        summary = self.invoke("grades summary --term 2025-2026-2".split())["data"]
        self.assertAlmostEqual(summary["weighted_gpa"], 10 / 3)
        self.assertEqual(summary["weighted_average"], 80)

    def test_lms_downloads_with_scoped_tokens(self):
        calls = []
        def respond(req, **options):
            path = urlsplit(req.url).path
            calls.append(path)
            if path.endswith("/activities/201"):
                return reply(req, dict(id=201, type="homework", title="附件示例", published=True, submit_by_group=False,
                    user_submit_count=0, uploads=[dict(id=301, name="example", size=5, deleted=False, allow_download=True)]))
            if path.endswith("/activities/401"):
                return reply(req, dict(id=401, type="lesson", published=True, replay_code="code"))
            if path.endswith("player-url"):
                return reply(req, {"url": "https://rms-v5.xjtu.edu.cn/player?token=fake-player"})
            if path.endswith("embed-token"):
                return reply(req, {"data": "fake-bearer"})
            if path.endswith("captures/code"):
                self.assertEqual(req.headers["Authorization"], "Bearer fake-bearer")
                return reply(req, {"lesson_videos": [dict(id=9, label="ENCODER", mute=False, is_best_audio=True,
                    play_type="video/mp4", download_url="https://media.example.test/demo", file_key="private",
                    play_url="private", size=5)]})
            self.assertIn(path, ("/api/uploads/301/blob", "/demo"))
            self.assertNotIn("Authorization", req.headers)
            response = reply(req, "hello")
            response._content_consumed = True
            return response
        self.transport(respond)
        store.save("undergrad", self.session(sites=["lms"]).snapshot())
        file = self.root / "sample"
        cmd = "lms attachments download --assignment-id 201 --upload-id".split()
        self.assertEqual(self.invoke([*cmd, "999", "--output", str(file)], 5)["error"]["code"], "ACCESS_DENIED")
        self.invoke([*cmd, "301", "--output", str(file)])
        self.assertEqual(file.read_bytes(), b"hello")
        tracks = self.invoke("lms replays tracks --lesson-id 401".split())["data"]
        self.assertNotIn("private", str(tracks))
        self.assertNotIn("https", str(tracks))
        file = self.root / "clip"
        self.invoke([*"lms replays download --lesson-id 401 --track-id 9 --output".split(), str(file)])
        self.assertEqual(file.stat().st_size, 5)


    def test_card_expense_without_type_from(self):
        from xjtu_agent.upstream.card.campus_card import _signed_amount_cents
        self.assertEqual(_signed_amount_cents(300, "消费", ""), -300)
        self.assertEqual(_signed_amount_cents(300, "消费退款", ""), 300)

    def test_webvpn_login_saves_verified_site_only(self):
        gateway = auth.WEBVPN_LOGIN_URL
        target = auth.vpn_url(auth.LMS_LOGIN_URL)
        seen = []
        def respond(req, **opts):
            seen.append(req.url)
            if req.url == gateway:
                return reply(req, "<html>西安交通大学WebVPN - 资源站点</html>")
            if req.url == target:
                return reply(req, "<html>思源学堂</html>")
            if req.url == auth.vpn_url(auth.LMS_LOGIN_URL + "/api/my-courses"):
                return reply(req, {"courses": []})
            self.fail("意外的网关路由")
        self.transport(respond)
        with patch.object(auth, "require_terminal"):
            self.invoke("auth login --profile 研 --role graduate --qr --network webvpn --service lms".split())
        self.assertEqual(seen[:3], [gateway, gateway, target])
        saved = store.read(profile="研")
        self.assertEqual(saved[2]["network"], "webvpn")
        self.assertEqual(saved[2]["sites"], ["gateway", "lms"])
        self.assertEqual(saved[1], "graduate")
        with patch.object(auth, "require_terminal"):
            self.invoke("auth login --service lms".split())
        saved = store.read(profile="研")
        self.assertEqual((saved[1], saved[2]["network"]), ("graduate", "webvpn"))
        with patch.object(auth, "require_terminal"), patch.object(auth, "verify", side_effect=CampusError("AUTH_FAILED", "未核验", 3)):
            self.invoke("auth login --profile 失败 --service lms --network webvpn".split(), 3)
        self.assertEqual(store.read(), saved)
        self.assertIsNone(store.read(profile="失败"))

    def test_library_webvpn_qr_uses_gateway_then_sso(self):
        gateway = auth.WEBVPN_LOGIN_URL
        target = auth.vpn_url(auth.LIBRARY_LOGIN_URL)
        booking = auth.vpn_url("http://rg.lib.xjtu.edu.cn:8086/my/")
        pages = {gateway: "<html>西安交通大学WebVPN - 资源站点</html>",
                 target: "<html>图书馆座位</html>", booking: "<p>暂无入馆申请</p>"}

        def respond(req, **opts):
            self.assertEqual(req.method, "GET")
            return reply(req, pages[req.url])

        transport = self.transport(respond)
        login = "auth login --profile 图书馆 --service library --qr".split()
        self.assertEqual(self.invoke([*login, "--network", "direct"], 5)["error"]["code"], "UNSUPPORTED")
        transport.assert_not_called()
        with patch.object(auth, "require_terminal"), patch.object(auth, "authorize", wraps=auth.authorize) as grant:
            self.invoke(login)
            self.assertEqual([c.args[1] for c in grant.call_args_list], ["gateway", "library"])
            self.assertTrue(grant.call_args_list[0].kwargs["qr"])
            self.assertEqual(grant.call_args_list[1].kwargs, {})
            self.assertEqual(store.read(profile="图书馆")[2]["sites"], ["gateway", "library"])
            self.assertIsNone(self.invoke("--profile 图书馆 library booking".split())["data"])
            # 重新登录时沿用别名的网络设置。站点未通过核验时保留此前的会话。
            saved = store.read(profile="图书馆")
            pages[target] = "<html>维护中</html>"
            self.assertEqual(self.invoke(login[:-1], 4)["error"]["code"], "UPSTREAM_FORMAT")
            self.assertEqual(grant.call_count, 2)
            self.assertEqual(store.read(profile="图书馆"), saved)

    def test_card_and_fitness_bootstrap(self):
        from xjtu_agent.upstream.fitness.launch import FitnessLaunch
        def respond(req, **options):
            path = urlsplit(req.url).path
            if req.url == auth.CAMPUS_CARD_LOGIN_URL:
                self.assertEqual(req.headers["User-Agent"], auth.MOBILE_BROWSER_UA)
                return reply(req, "ok", "https://ncard.xjtu.edu.cn/redirect?ticket=example-card-ticket")
            if req.url == auth.CardLaunch.TOKEN_URL:
                self.assertEqual(parse_qs(req.body)["username"], ["example-card-ticket"])
                return reply(req, {"access_token": "example-token"})
            if req.url == auth.CardLaunch.USER_URL:
                self.assertEqual(req.headers["Synjones-Auth"], "bearer example-token")
                return reply(req, {"code": 200, "data": {"name": "hidden-name", "sno": "hidden-student", "cardAccount": "hidden-id"}})
            self.assertNotIn("Synjones-Auth", req.headers)
            if req.url == auth.FITNESS_LOGIN_URL:
                url = "https://tyxylp.xjtu.edu.cn/view/#/home?uid=1&token=example-fitness&school_id=1&term_id=1&student_num=hidden-student&card_id=1&user_type=1"
                return reply(req, "", url)
            if req.url == FitnessLaunch.USER_INFO_URL:
                payload = FitnessLaunch._decrypt_payload(parse_qs(req.body)["data"][0])
                self.assertEqual(payload["token"], "example-fitness")
                return reply(req, {"status": 1, "data": FitnessLaunch._encrypt_payload({"ok": True})})
            self.fail(path)
        self.transport(respond)
        session = self.session()
        auth.authorize(session, "card")
        auth.authorize(session, "fitness")
        saved = session.snapshot()
        self.assertEqual(saved["sites"], ["card", "fitness"])
        self.assertNotIn("hidden-student", str(saved))
        self.assertNotIn("example-fitness", str(saved))
        self.assertEqual(saved["card_token"], "bearer example-token")
