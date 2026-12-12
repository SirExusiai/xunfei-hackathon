"""本科事务的 CLI 合同、状态复查及公开通知。所有写入使用隔离数据。"""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

from test_extensions import ExtensionCase
from test_live import LIVE, reply
from xjtu_agent import notices, store
from xjtu_agent.cli import main
from xjtu_agent.core import CampusError

if LIVE:
    import requests
    from xjtu_agent import auth
    from xjtu_agent.upstream.card.campus_card import CampusCard


class DemoActions(ExtensionCase):
    def demo(self, cmd, *extra, code=0):
        return self.invoke(["--mock", *cmd.split(), *extra], code)

    def test_seats_and_campus_persist_by_profile(self):
        self.assertEqual(self.demo("library reserve --area demo-east --seat A01", code=2)["error"]["code"], "CONFIRMATION_REQUIRED")
        self.demo("library reserve --area demo-east --seat A01 --swap --confirm")
        self.assertEqual(self.demo("library booking")["data"]["seat_id"], "A01")
        self.assertEqual(self.demo("--profile B library booking")["data"]["seat_id"], "A02")
        self.assertFalse(self.demo("library layout --area demo-east")["data"][0]["available"])
        self.demo("library cancel --seat A01 --confirm")
        self.assertIsNone(self.demo("library booking")["data"])
        self.demo("library set-campus west --confirm")
        self.assertEqual(self.demo("library campus")["data"]["campus"], "west")

    def test_questionnaire_preview_and_submit(self):
        args = ["demo-1", "--percent", "82", "--comment", "希望增加课堂练习"]
        preview = self.demo("evaluations preview", *args)["data"]
        self.assertEqual(self.demo("evaluations list")["data"][0]["status"], "draft")
        self.assertEqual(self.demo("evaluations submit", *args, "--confirm")["data"]["answers"], preview["answers"])
        self.assertEqual(self.demo("evaluations list")["data"][0]["status"], "submitted")
        self.demo("evaluations submit", *args, "--confirm", code=2)

    def test_homework_file_status_across_calls(self):
        source = self.root / "report.txt"
        source.write_text("演示", encoding="utf-8")
        self.assertEqual(self.demo("lms assignments submit 201")["data"]["status"], "requires_user_action")
        args = ["--file", str(source)]
        self.demo("lms assignments submit 201", *args, code=2)
        self.demo("lms assignments submit 201", *args, "--confirm", code=2)
        receipt = self.demo("lms assignments submit 201", *args, "--preview")["meta"]["action"]
        args += ["--confirm", "--preview-id", receipt["preview_id"]]
        self.demo("lms assignments submit 201", *args)
        self.assertEqual(self.demo("lms assignments show 201")["data"]["status"], "submitted")
        self.assertNotIn(201, [r["id"] for r in self.demo("lms assignments list --pending")["data"]])
        self.demo("lms assignments submit 201", *args, code=2)

    def test_archive_contents_and_no_partial_output(self):
        out = self.root / "course.zip"
        args = ["--output", str(out)]
        self.assertEqual(self.demo("lms archive --all", *args)["data"]["courses"], 3)
        with ZipFile(out) as archive:
            records = json.loads(archive.read("manifest.json"))
            self.assertIsNone(archive.testzip())
            files = [f for course in records for a in course["activities"] for f in a["files"]]
            self.assertEqual(len(files), 2)
            for f in files:
                self.assertEqual(len(archive.read(f["path"])), f["bytes"])
        self.demo("lms archive --all", *args, code=6)
        with patch("xjtu_agent.mock.MockCampus.recording", side_effect=OSError()):
            self.demo("lms archive --all", "--output", str(self.root / "interrupted.zip"), code=6)
        self.assertEqual(list(self.root.iterdir()), [out])

    def test_schedule_adjustments(self):
        original = self.demo("schedule week --next")["data"][0]
        path = self.root / "adjust.json"
        changes = [dict(action="cancel", **original), dict(action="add", **{**original, "date": "2026-12-19"})]
        path.write_text(json.dumps(changes), encoding="utf-8")
        result = self.demo("schedule week --next", "--changes-file", str(path))
        self.assertTrue(result["meta"]["user_adjustments"])
        self.assertNotIn(original, result["data"])
        self.assertEqual(result["data"][-1]["date"], "2026-12-19")
        changes[0]["course"] = "不存在"
        path.write_text(json.dumps(changes), encoding="utf-8")
        self.demo("schedule week --next", "--changes-file", str(path), code=2)
        self.assertEqual(self.demo("schedule week --next")["data"][0], original)

    def test_notification_catalog_and_poll(self):
        rows = self.demo("notices sources --keyword 数学")["data"]
        self.assertIn("math/bkspy", [r["id"] for r in rows])
        source = "math/bkspy"
        self.demo("notices list --source bogus", code=2)
        rule = self.demo("notices subscribe --keyword 调课 --source", source)["data"]
        self.assertEqual(rule, self.demo("notices subscribe --keyword 调课 --source", source)["data"])
        self.assertEqual(self.demo("notices poll")["data"][0]["source"], source)
        self.assertEqual(self.demo("notices watch --count 1")["data"], dict(checks=1, delivered=0))
        self.demo("notices unsubscribe", str(rule[0]["id"]))
        self.assertEqual(self.demo("notices subscriptions")["data"], [])

    def test_booking_payment_handoff(self):
        for cmd in ("card recharge", "venues book --venue-id 1", "library manage"):
            with patch("webbrowser.open", side_effect=AssertionError):
                self.assertEqual(self.demo(cmd, "--open")["data"]["status"], "requires_user_action")
        self.demo("card recharge --wait 10", code=2)
        self.demo("card recharge --wait 10 --amount -1.00", code=2)
        self.assertEqual(self.demo("card recharge --wait 10 --amount 25.25")["data"]["transaction"]["amount_cents"], 2525)
        self.assertEqual(self.demo("card balance")["data"]["balance_cents"], 7025)
        self.assertEqual(self.demo("card transactions")["data"]["records"][0]["amount_cents"], 2525)
        booking = self.demo("venues book --venue-id 1 --wait 10")["data"]
        self.assertEqual(booking["status"], "order_found")
        self.assertIn(booking["order"]["id"], [r["id"] for r in self.demo("venues orders")["data"]])
        self.assertEqual(self.demo("venues pay demo-pending --wait 10")["data"]["status"], "order_updated")
        self.demo("venues cancel demo-order --confirm")
        self.assertEqual(self.demo("venues orders")["data"][0]["status"], "预订取消")


@unittest.skipUnless(LIVE, "需要真实适配器依赖")
class LiveActions(ExtensionCase):
    def login(self, site):
        if site == "library":
            # 业务回放只模拟站点协议，校内外路由由 test_library_access 单独覆盖。
            self.enterContext(patch.object(auth, "can_reach_campus_network", return_value=True))
        with auth.Session("undergrad", {"sites": [site], "ua": "fixture"}) as session:
            store.save("undergrad", session.snapshot())

    def area_lookup(self, name):
        from xjtu_agent.upstream.library.seats import Library
        self.enterContext(patch.object(Library, "campus", return_value={"campus":"east"}))
        self.enterContext(patch.object(Library, "get_area_names", side_effect=lambda floor:
                          {"east1":name} if floor=="xingqing2floor" else {}))

    def transport(self, fn):
        return self.enterContext(patch.object(requests.adapters.HTTPAdapter, "send", side_effect=fn))

    def test_library_reserve_cancel_and_invalid_confirmation(self):
        self.area_lookup("阅览区")
        self.login("library")
        seat = {"current": None, "bad_page": False}
        def respond(req, **opts):
            url = urlsplit(req.url)
            if url.path == "/qseat":
                return reply(req, {"seat": {"A01": 0}})
            if url.path == "/seat/":
                self.assertEqual(parse_qs(url.query), {"kid": ["A01"], "sp": ["east1"]})
                seat["current"] = "A01"
            if url.path == "/my/" and url.query:
                self.assertEqual(parse_qs(url.query), {"cancel": ["1"], "ri": ["77"]})
                seat["current"] = None
            if seat["current"]:
                return reply(req, """<div class="row well"><hr>阅览区&nbsp;A01
                    <a onclick="showConfirmModal('确认', 'cancel', '77')">取消</a></div>""")
            return reply(req, "<div>维护</div>" if seat["bad_page"] else "<center><p>暂无入馆申请</p></center>")
        self.transport(respond)
        self.assertEqual(self.invoke("library reserve --area east1 --seat A01 --confirm".split())["data"]["area"], "阅览区")
        self.assertEqual(self.invoke("library cancel --seat A01 --confirm".split())["data"]["status"], "cancelled")
        seat["bad_page"] = True
        self.assertEqual(self.invoke("library booking".split(), 4)["error"]["code"], "UPSTREAM_FORMAT")

    def test_webvpn_booking_no_entry_application(self):
        with auth.Session("undergrad", {"network": "webvpn", "sites": ["gateway", "library"], "ua": "fixture"}) as session:
            store.save("undergrad", session.snapshot())
        # 图书馆 /my/ 无当前或历史预约时使用“入馆申请”措辞。
        page = """<html><head><title>图书馆预约系统</title></head>
            <body><center><p>暂无入馆申请</p></center></body></html>"""
        def respond(req, **opts):
            self.assertEqual(req.method, "GET")
            if req.url == auth.WEBVPN_LOGIN_URL:
                return reply(req, "西安交通大学WebVPN - 资源站点")
            self.assertEqual(req.url, auth.vpn_url("http://rg.lib.xjtu.edu.cn:8086/my/"))
            return reply(req, page)
        transport = self.transport(respond)
        result = self.invoke(["library", "booking"])
        self.assertTrue(result["ok"])
        self.assertIsNone(result["data"])
        self.assertEqual(transport.call_count, 2)
        self.assertEqual(transport.call_args_list[0].args[0].url, auth.WEBVPN_LOGIN_URL)

    def test_library_direct_timeout_suggests_webvpn_without_retrying_writes(self):
        self.login("library")
        transport = self.transport(requests.ConnectTimeout())
        error = self.invoke(["library", "booking"], 4)["error"]
        self.assertEqual(error["code"], "NETWORK_ERROR")
        self.assertIn("--network webvpn", error["message"])
        self.assertEqual(error["retry_network"], "webvpn")
        transport.assert_called_once()
        transport.reset_mock()
        error = self.invoke("library cancel --seat A01 --confirm".split(), 4)["error"]
        self.assertEqual(error["code"], "ACTION_UNVERIFIED")
        self.assertNotIn("retry_network", error)
        transport.assert_called_once()

    def test_booking_keeps_current_card_separate_from_history(self):
        self.login("library")
        history = '<div class="notwell"><hr>历史区域&nbsp;X111</div>'
        current = """<div class="row well">
              <hr>阅览区&nbsp;098
              <div class="col-md-3 cta-button"><h3>使用中</h3></div>
            </div>"""
        pages = iter([history, history + current, history + '<div class="well">缺少座位信息</div>'])
        self.transport(lambda req, **kw: reply(req, next(pages)))
        self.assertIsNone(self.invoke(["library", "booking"])["data"])
        self.assertEqual(self.invoke(["library", "booking"])["data"],
                         dict(seat_id="098", area="阅览区", status="使用中"))
        self.assertEqual(self.invoke(["library", "booking"], 4)["error"]["code"], "UPSTREAM_FORMAT")

    def test_booking_does_not_treat_script_or_blank_response_as_empty(self):
        self.login("library")
        pages = ["", "<script>var empty='暂无预约'</script><p>系统维护中</p>",
                 "<template><div class='notwell'>暂无入馆申请</div></template><p>维护中</p>",
                 "<p hidden>暂无入馆申请</p><p>维护中</p>",
                 "<div class='well'><hr>东区&nbsp;A01</div>" * 2]
        responses = iter(pages)
        self.transport(lambda req, **kw: reply(req, next(responses)))
        for page in pages:
            with self.subTest(page=page):
                self.assertEqual(self.invoke(["library", "booking"], 4)["error"]["code"], "UPSTREAM_FORMAT")

    def test_library_cancel_ignores_historical_actions(self):
        self.login("library")
        history = """<div class="notwell"><hr>旧区&nbsp;A01
            <a onclick="showConfirmModal('确认', 'cancel', '11')">旧操作</a></div>"""
        current = '<div class="well row"><hr>东区&nbsp;A02</div>'
        button = """<a onclick="showConfirmModal(&#39;确认&#39;, &#39;cancel&#39;, &#39;22&#39;)">取消</a>"""
        pages = iter([history + current, history + current + button, "OK", "<p>暂无预约</p>"])
        transport = self.transport(lambda req, **kw: reply(req, next(pages)))
        cmd = "library cancel --seat A02 --confirm".split()
        self.assertEqual(self.invoke(cmd, 5)["error"]["code"], "ACCESS_DENIED")
        transport.assert_called_once()
        self.assertEqual(self.invoke(cmd)["data"]["status"], "cancelled")
        self.assertEqual(urlsplit(transport.call_args_list[2].args[0].url).query, "cancel=1&ri=22")

    def test_webvpn_reserve_check_cancel_and_history(self):
        self.area_lookup('北楼二层')
        with auth.Session("undergrad", {"network": "webvpn", "sites": ["gateway", "library"], "ua": "fixture"}) as session:
            store.save("undergrad", session.snapshot())
        base = "http://rg.lib.xjtu.edu.cn:8086"
        empty = "<center><p>暂无入馆申请</p></center>"
        card = """<div class="well"><hr>北楼二层&nbsp;D004
            <div class="cta-button"><h3>待入馆</h3>
            <a onclick="eval(vpn_rewrite_js((function () {
              showConfirmModal(&#39;确认取消申请?&#39;, &#39;cancel&#39;, &#39;42&#39;);
            }).toString().slice(14, -2), 2))">取消预约</a></div></div>"""
        history = card.replace('class="well"', 'class="notwell"')
        steps = [
            ("/my/", empty), ("/qseat?sp=east1", {"seat": {"D004": 0}}),
            ("/seat/?kid=D004&sp=east1", card), ("/my/", card), ("/my/", card),
            ("/my/", card), ("/my/?cancel=1&ri=42", history), ("/my/", history), ("/my/", history),
        ]
        def respond(req, **kw):
            if req.url == auth.WEBVPN_LOGIN_URL:
                return reply(req, "西安交通大学WebVPN - 资源站点")
            path, body = steps.pop(0)
            self.assertEqual(req.url, auth.vpn_url(base + path))
            return reply(req, body)
        self.transport(respond)
        reserved = self.invoke("library reserve --area east1 --seat D004 --confirm".split())["data"]
        self.assertEqual(reserved, dict(area="北楼二层", seat_id="D004", status="待入馆"))
        self.assertEqual(self.invoke(["library", "booking"])["data"], reserved)
        self.assertEqual(self.invoke("library cancel --seat D004 --confirm".split())["data"]["status"], "cancelled")
        self.assertIsNone(self.invoke(["library", "booking"])["data"])
        self.assertFalse(steps)

    def test_library_submission_not_repeated_after_failure(self):
        self.area_lookup("东区")
        self.login("library")
        calls = []
        pages = iter(["暂无入馆申请", {"seat": {"A01": 0}}, "<p>该座位已被预约</p>", "暂无入馆申请",
                      "暂无入馆申请", {"seat": {"A01": 0}}, "OK", "<p>系统维护</p>",
                      """<div class="well"><hr>东区&nbsp;A01
                         <a onclick="showConfirmModal('确认', 'cancel', '72')">取消</a></div>""",
                      "OK", '<input name="execution"><input name="password">'])
        def respond(req, **kw):
            calls.append(urlsplit(req.url))
            return reply(req, next(pages))
        self.transport(respond)
        reserve = "library reserve --area east1 --seat A01 --confirm".split()
        self.assertEqual(self.invoke(reserve, 5)["error"]["code"], "ACCESS_DENIED")
        self.assertEqual(self.invoke(reserve, 4)["error"]["code"], "ACTION_UNVERIFIED")
        cancel = "library cancel --seat A01 --confirm".split()
        self.assertEqual(self.invoke(cancel, 4)["error"]["code"], "ACTION_UNVERIFIED")
        self.assertEqual(sum(c.path == "/seat/" for c in calls), 2)
        self.assertEqual(sum("cancel=" in c.query for c in calls), 1)
        self.assertEqual(len(calls), 11)

    def test_campus_update_preserves_form_fields(self):
        self.login("library")
        selected = ["east"]
        def respond(req, **opts):
            self.assertEqual(urlsplit(req.url).path, "/modify")
            if req.method == "POST":
                data = parse_qs(req.body)
                self.assertEqual([data[k][0] for k in ("csrf_token", "email", "tel")], ["fixture", "a", "b"])
                selected[0] = data["rplace"][0]
            return reply(req, f"""<select id="rplace"><option selected value="{selected[0]}">校区</option></select>
            <input id="email" value="a"><input id="tel" value="b"><input name="csrf_token" value="fixture">""")
        self.transport(respond)
        self.assertEqual(self.invoke("library set-campus inno --confirm".split())["data"], {"campus": "inno"})

    def test_qms_confirms_only_visible_completed_response(self):
        self.login("qms")
        saved = []
        def respond(req, **opts):
            url = urlsplit(req.url)
            if url.path.endswith("/my/tasks"):
                return reply(req, {"data": [{"id": 3, "plan": {"business_code": "student-evaluation"}}]})
            if url.path.endswith("/grouped-courses"):
                status = "ENABLED" if saved else "DRAFT"
                q = {"id": "r", "status": status, "target": {"attributes": {"course": {"lecturers": [{"name": "张老师"}]}}}}
                return reply(req, {"data": [dict(course_id=1, course_name="数学", surveys=[dict(response=q)])]
                                    if parse_qs(url.query)["status"] == [status] else []})
            if req.method == "PUT":
                self.assertTrue(url.path.endswith("/more-survey/responses/r"))
                saved.append(json.loads(req.body))
                return reply(req, {})
            self.assertTrue(url.path.endswith("/responses/r"))
            choices = [dict(id=name, text={"zh_cn": text}, options=dict(score=rank))
                       for name, text, rank in [("c", "差", 3), ("b", "一般", 2), ("a", "优秀", 1)]]
            return reply(req, {"data": {"response": {"id": "r", "status": "DRAFT"}, "labelSurvey": [{"survey": {
                "id": "s", "questions": [dict(id="1", type="SCORING"), dict(id="2", type="SHORT_ANSWER"),
                                         dict(id="3", type="SINGLE_SELECTION", choices=choices)]}}]}})
        self.transport(respond)
        args = ["r", "--percent", "79", "--comment", "课堂建议"]
        preview = self.invoke(["evaluations", "preview", *args])["data"]
        self.assertEqual((preview["teacher"], saved), ("张老师", []))
        self.assertEqual(preview["review"][2]["choice"], "优秀")
        self.assertEqual(preview["review"][2]["score"], 1)
        self.invoke(["evaluations", "submit", *args, "--confirm"])
        self.assertEqual(saved[0]["more_survey_answers"], preview["answers"])
        self.assertEqual(saved[0]["more_survey_answers"][0]["answers"][2]["answer"], "a")
        self.assertEqual(saved[0]["status"], "ENABLED")
        self.assertEqual(preview["answers"][0]["answers"][1]["answer"], "课堂建议")

    def test_recharge_requires_new_matching_credit(self):
        self.login("card")
        old = SimpleNamespace(time="08:00", amount_cents=2000, balance_cents=15000, type_name="充值")
        new = SimpleNamespace(time="08:20", amount_cents=2000, balance_cents=17000, type_name="充值")
        args = "card recharge --amount 20 --wait 1".split()
        with patch.object(CampusCard, "get_transactions", side_effect=[(1,[old]), (2,[new,old])]):
            self.assertEqual(self.invoke(args)["data"]["transaction"]["time"], "08:20")
        with patch.object(CampusCard, "get_transactions", return_value=(1,[old])), patch("xjtu_agent.service_actions.time.monotonic", side_effect=[0, 2]):
            self.assertEqual(self.invoke(args, 4)["error"]["code"], "ACTION_UNVERIFIED")

    def test_homework_form_success_requires_campus_record(self):
        self.login("lms")
        count = [0]
        def respond(req, **opts):
            self.assertEqual((req.method, urlsplit(req.url).path), ("GET", "/api/activities/201"))
            return reply(req, dict(type="homework", id=201, title="实验报告", course_id=102,
                                   published=True, submit_by_group=False, user_submit_count=count[0]))
        self.transport(respond)
        args = "lms assignments submit 201".split()
        page = self.invoke(args)["data"]
        self.assertIn("/course/102/learning-activity#/201", page["url"])
        path = self.root / "report.txt"
        path.write_text("fixture", encoding="utf-8")
        args.extend(["--file", str(path)])

        def confirm():
            preview = self.invoke([*args, "--preview"])["meta"]["action"]
            return [*args, "--confirm", "--preview-id", preview["preview_id"]]

        with patch("xjtu_agent.submission.submit_files") as form:
            self.assertEqual(self.invoke([*args, "--confirm"], 2)["error"]["code"], "CONFIRMATION_REQUIRED")
            form.assert_not_called()
            self.assertEqual(self.invoke(confirm(), 4)["error"]["code"], "ACTION_UNVERIFIED")
            form.assert_called_once()
            form.side_effect = lambda *unused: count.__setitem__(0, 1)
            command = confirm()
            self.assertEqual(self.invoke(command)["data"]["status"], "submitted")
            self.invoke(command, 2)
            self.assertEqual(form.call_count, 2)

    def test_venue_booking_notice_in_title_does_not_trigger_login(self):
        self.login("venue")
        before = store.read()
        page = "<html><title>未到可预订时间</title><body>账号 fixture-user</body></html>"
        sent = self.transport(lambda req, **kw: reply(req, page))
        with patch.object(auth, "authorize", side_effect=AssertionError("时间限制不应触发重新登录")):
            result = self.invoke(["venues", "list"], 4)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"]["code"], "VENUE_BOOKING_TIME")
            self.assertIn("未到可预订时间", result["error"]["message"])
            self.assertNotIn("fixture-user", result["error"]["message"])
            self.assertNotIn("00:00", result["error"]["message"])
            with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main(["venues", "list"]), 4)
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(err.getvalue().strip(), result["error"]["message"])
        self.assertEqual(sent.call_count, 2)
        self.assertEqual(store.read(), before)

    def test_venue_booking_hours_in_gbk_body_survive_generic_title(self):
        self.login("venue")
        def respond(req, **kw):
            page = """<title>系统提示</title><script>预订时间 00:00-01:00</script>
                <body>用户 fixture-user <div>当前不在可预<b>订时间</b>内</div>
                <p>预订时间为&nbsp;07：30 至 22：00</p>
                <input value="fixture-cookie">token=fixture-private</body>"""
            response = reply(req, "")
            response._content = page.encode("gbk")
            response.encoding = "ISO-8859-1"
            response.headers["Content-Type"] = "text/html"
            return response
        self.transport(respond)
        for cmd in ("venues list", "venues slots --venue-id 1", "venues orders",
                    "venues book --venue-id 1", "auth status --service venue --check"):
            with self.subTest(cmd=cmd):
                error = self.invoke(cmd.split(), 4)["error"]
                self.assertEqual(error["code"], "VENUE_BOOKING_TIME")
                self.assertIn("07:30", error["message"])
                self.assertIn("22:00", error["message"])
                for unsafe in ("fixture", "token", "<", "00:00"):
                    self.assertNotIn(unsafe, error["message"])

    def test_venue_unknown_page_does_not_echo_or_invent_restrictions(self):
        self.login("venue")
        page = """<title>fixture-private</title><style>/* 非预订时间 */</style>
                  <body>维护中<table><tr><th>预订时间</th></tr></table></body>"""
        self.transport(lambda req, **kw: reply(req, page))
        error = self.invoke(["venues", "list"], 4)["error"]
        self.assertEqual(error["code"], "UPSTREAM_ERROR")
        self.assertIn("场馆", error["message"])
        for unexpected in ("fixture", "预订时间", "问卷"):
            self.assertNotIn(unexpected, error["message"])

    def test_venue_content_and_login_take_precedence_over_labels(self):
        self.login("venue")
        def respond(req, **kw):
            response = reply(req, page)
            response.headers["Content-Type"] = content_type
            return response
        self.transport(respond)
        content_type = "application/json"
        page = "\ufeff<p>当前时间不在场馆预订时间内。</p>"
        self.assertEqual(self.invoke(["venues", "list"], 4)["error"]["code"], "VENUE_BOOKING_TIME")
        content_type = "text/html"
        page = [{"id": "1", "name": "体育馆"}]
        self.assertEqual(self.invoke(["venues", "list"])["data"][0]["name"], "体育馆")
        page = '<input name="userno" value="fixture"><p>预订时间为08:00-19:00</p>'
        self.assertTrue(self.invoke("auth status --service venue --check".split())["data"]["verified"])
        page = '<form><input name="execution"><input name="password"></form><p>非预订时间</p>'
        with patch.object(auth, "authorize", side_effect=CampusError("AUTH_EXPIRED", "过期", 3)):
            self.assertEqual(self.invoke(["venues", "list"], 3)["error"]["code"], "AUTH_EXPIRED")

    def test_venue_open_pages_and_restriction_mid_pagination(self):
        self.login("venue")
        last = []
        def respond(req, **kw):
            self.assertTrue(urlsplit(req.url).path.endswith("/productData.html"))
            page = parse_qs(urlsplit(req.url).query)["page"][0]
            self.assertIn(page, ("1", "2"))
            response = reply(req, [dict(id=str(i), name="场馆" + str(i), address="校内")
                                   for i in range(1, 9)] if page == "1" else last)
            response.headers["Content-Type"] = "text/plain;charset=UTF-8"
            return response
        self.transport(respond)
        data = self.invoke(["venues", "list"])["data"]
        self.assertEqual(len(data), 8)
        self.assertEqual(data[-1], dict(id=8, name="场馆8", address="校内"))
        last = "<p>今日预订时间已结束</p>"
        result = self.invoke(["venues", "list"], 4)
        self.assertNotIn("data", result)
        self.assertEqual(result["error"]["code"], "VENUE_BOOKING_TIME")
        self.assertIn("已结束", result["error"]["message"])

    def test_venue_cancel_notice_never_replays_submission(self):
        self.login("venue")
        def respond(req, **kw):
            if req.method == "GET":
                return reply(req, [dict(orderid="o", status=1, price=10)])
            return reply(req, "<title>不在预订时间内</title>")
        sent = self.transport(respond)
        error = self.invoke("venues cancel o --confirm".split(), 4)["error"]
        self.assertEqual(error["code"], "ACTION_UNVERIFIED")
        self.assertIn("venues orders", error["message"])
        self.assertEqual([c.args[0].method for c in sent.call_args_list], ["GET", "POST"])

    def test_venue_write_is_scoped_and_verified(self):
        self.login("venue")
        status = [1]
        def respond(req, **opts):
            path = urlsplit(req.url).path
            if path.endswith("productData.html"):
                return reply(req, [{"id": 1, "name": "羽毛球馆"}])
            if path.endswith("findOkArea.html"):
                return reply(req, {"object": [dict(id=2, stockid=3, status=1, stock={"time_no":"09:00-10:00"})]})
            if path.endswith("delorder.html"):
                self.assertEqual(parse_qs(req.body)["orderid"], ["o"])
                status[0] = 2
                return reply(req, {"result": 1})
            self.assertTrue(path.endswith("searchorder.html"))
            return reply(req, [dict(orderid="o", status=status[0], price=10)])
        self.transport(respond)
        self.assertEqual(self.invoke("venues book --venue-id 1".split())["data"]["status"], "requires_user_action")
        self.assertTrue(self.invoke("venues slots --venue-id 1".split())["data"][0]["available"])
        self.invoke("venues cancel missing --confirm".split(), 2)
        self.assertEqual(self.invoke("venues cancel o --confirm".split())["data"], dict(id="o", status="cancelled"))

    def test_actual_notice_parser_and_webhook_failure_rolls_back(self):
        page = """<div id="ny-main"><li><a href="/one">数学课程调整通知</a><span>2026-12-12</span></li></div>"""
        self.transport(lambda req, **opts: reply(req, page))
        self.assertEqual(self.invoke("notices list --source math/bkspy".split())["data"][0]["title"], "数学课程调整通知")
        self.invoke("notices subscribe --keyword 数学 --webhook-env TEST_URL".split())
        with patch.object(notices, "send_hook", side_effect=CampusError("DELIVERY_FAILED", "fixture", 4)):
            self.assertEqual(self.invoke(["notices", "poll"], 4)["error"]["code"], "DELIVERY_FAILED")
        with patch.object(notices, "send_hook") as send:
            self.assertEqual(len(self.invoke(["notices","poll"])["data"]), 1)
            self.assertEqual(self.invoke(["notices","poll"])["data"], [])
            send.assert_called_once()

