"""Offline replay of reservation responses. No campus credentials or network."""
import unittest
from unittest.mock import patch

from test_extensions import ExtensionCase
from test_live import LIVE, reply

if LIVE:
    import requests
    from xjtu_agent import auth, store
    from xjtu_agent.upstream.library.feedback import notice
    from xjtu_agent.upstream.library.seats import BASE_URL, Library


@unittest.skipUnless(LIVE, "需要真实适配器依赖")
class Notices(unittest.TestCase):
    def test_upstream_cases_and_explicit_area_notices(self):
        for text, code in [
            ("30分钟内不能重复预约", "BOOKING_COOLDOWN"),
            ("该座位已被预约", "SEAT_TAKEN"),
            ("您已有预约", "EXISTING_BOOKING"),
            ("当前不在预约时间", "OUTSIDE_BOOKING_HOURS"),
            ("系统维护中", "LIBRARY_MAINTENANCE"),
            ("该区域暂时关闭", "AREA_CLOSED"),
            ("此时段无需预约", "BOOKING_NOT_REQUIRED"),
            ("预约尚未开放", "BOOKING_CLOSED"),
            ("未知错误", None),
        ]:
            with self.subTest(text=text):
                self.assertEqual(notice(f"<p>{text}</p>"), code)
        self.assertEqual(notice('{"msg":"请等待，３０ 分钟内不可再次线上预约"}'), "BOOKING_COOLDOWN")
        self.assertEqual(notice("<script>window.alert('座位已被占用');history.back();</script>"), "SEAT_TAKEN")

    def test_ignore_rules_history_unexecuted_code_and_ambiguous_text(self):
        for text in [
            "取消预约后30分钟内不能重复预约", "30分钟内请入馆", "换座",
            '<div class="notwell">系统维护中</div>', '<div hidden>该座位已被占用</div>',
            '<p style="display: none">已有预约</p>', "<template>该区域已关闭</template>",
            "<script>function warn(){alert('系统维护中')}</script>",
            '<p class="alert">该区域关闭</p><p role="alert">您已有预约</p>',
            "预约成功，请勿重复预约", "当前不在预约时间，该座位已被预约",
        ]:
            with self.subTest(text=text):
                self.assertIsNone(notice(text))
        self.assertIsNone(notice("暂无预约<p>该区域关闭</p>", booking_page=True))


EMPTY = "<center>暂无入馆申请</center>"
CARD = '<div class="well"><hr>东区&nbsp;A01<div class="cta-button"><h3>待入馆</h3></div></div>'
WRITE = "/seat/?kid=A01&sp=east1"


@unittest.skipUnless(LIVE, "需要真实适配器依赖")
class ReservationFeedback(ExtensionCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("禁止访问网络")))
        self.enterContext(patch.object(auth, "can_reach_campus_network", return_value=True))
        self.enterContext(patch.object(Library, "campus", return_value={"campus": "east"}))
        self.enterContext(patch.object(Library, "get_area_names", side_effect=lambda floor:
                                {"east1": "东区"} if floor == "xingqing2floor" else {}))
        self.enterContext(patch.object(requests.adapters.HTTPAdapter, "send", side_effect=self.respond))
        self.cmd = "library reserve --area east1 --seat A01".split()
        self.calls = []
        self.steps = []
        self.use_network("direct")

    def use_network(self, network):
        self.url = auth.vpn_url if network == "webvpn" else lambda u: u
        sites = ["gateway", "library"] if network == "webvpn" else ["library"]
        with auth.Session("undergrad", {"network": network, "sites": sites, "ua": "fixture"}) as session:
            store.save("undergrad", session.snapshot())

    def respond(self, req, **kw):
        if req.url == auth.WEBVPN_LOGIN_URL:
            return reply(req, "西安交通大学WebVPN - 资源站点")
        path, answer = self.steps.pop(0)
        self.calls.append(path)
        self.assertEqual(req.url, self.url(BASE_URL + path))
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, tuple):
            status, location = answer
            response = reply(req, "", status=status)
            response.headers["Location"] = location
            response._content_consumed = True
            return response
        return reply(req, answer)

    def before(self, current=EMPTY):
        self.steps.extend([("/my/", current), ("/qseat?sp=east1", {"seat": {"A01": 0}})])

    def reserve(self, submission, booking, exit_code=4, *, landing=None, original=None):
        self.before(original or EMPTY)
        self.steps.append((WRITE if not original else WRITE.replace("/seat/", "/updateseat/"), submission))
        if landing is not None:
            self.steps.append(("/seat/", landing))
        self.steps.append(("/my/", booking))
        args = self.cmd + (["--swap"] if original else []) + ["--confirm"]
        result = self.invoke(args, exit_code)
        self.assertFalse(self.steps)
        return result["error"] if exit_code else result["data"]

    def test_read_only_landing_direct_and_webvpn(self):
        for network in ("direct", "webvpn"):
            with self.subTest(network=network):
                self.use_network(network)
                target = self.url(BASE_URL + "/seat/") if network == "webvpn" else "/seat/"
                error = self.reserve((302, target), EMPTY, 5,
                                     landing='<p class="alert">private-fixture 当前不在预约时间</p>')
                self.assertEqual(error["code"], "ACCESS_DENIED")
                self.assertEqual(error["reason"], "OUTSIDE_BOOKING_HOURS")
                self.assertEqual(error["reason_source"], "result_page")
                self.assertEqual(error["booking_check"], "empty")
                self.assertIn("不在预约时间", error["message"])
                self.assertNotIn("private-fixture", str(error))

    def test_booking_flash_consumed_once(self):
        error = self.reserve((303, "/my/"), '<div role="alert">当前无需预约</div>' + EMPTY, 5)
        self.assertEqual(error["reason"], "BOOKING_NOT_REQUIRED")
        self.assertEqual(error["reason_source"], "booking_page")
        self.assertEqual(self.calls[-2:], [WRITE, "/my/"])

    def test_unrecognized_redirect_never_replayed(self):
        for redirect in [(302, WRITE), (302, "/my/?cancel=1"), (302, "https://invalid.example/seat/"),
                         (307, WRITE), (308, WRITE)]:
            with self.subTest(redirect=redirect):
                error = self.reserve(redirect, EMPTY)
                self.assertEqual(error["submit_issue"], "UNEXPECTED_REDIRECT")
                self.assertEqual(self.calls[-2:], [WRITE, "/my/"])
                self.assertNotIn("invalid.example", str(error))

    def test_ambiguous_empty_cannot_reuse_confirmation(self):
        self.before()
        preview = self.invoke(self.cmd + ["--preview"])["meta"]["action"]["preview_id"]
        self.before()
        self.steps.extend([(WRITE, "private-fixture"), ("/my/", EMPTY)])
        cmd = self.cmd + ["--confirm", "--preview-id", preview]
        error = self.invoke(cmd, 4)["error"]
        self.assertEqual(error["code"], "ACTION_UNVERIFIED")
        self.assertEqual(error["reason"], "NO_BOOKING_RECORD")
        self.assertEqual(error["booking_check"], "empty")
        self.assertNotIn("private-fixture", str(error))
        self.assertIn("未识别", error["message"])
        self.assertFalse(error["action"]["retryable"])
        self.assertIn("不得自动", error["action"]["next_step"])
        self.assertIn("library booking", error["action"]["verify_command"])
        self.before()
        self.assertEqual(self.invoke(cmd, 3)["error"]["code"], "PREVIEW_CHANGED")
        self.assertEqual(self.calls.count(WRITE), 1)

    def test_submission_and_verification_failures_are_distinct(self):
        success = self.reserve(requests.Timeout(), CARD, 0)
        self.assertEqual(success["seat_id"], "A01")
        self.assertEqual(self.reserve(requests.Timeout(), EMPTY)["reason"], "SUBMIT_TIMEOUT")
        error = self.reserve("OK", requests.Timeout())
        self.assertEqual(error["reason"], "VERIFICATION_TIMEOUT")
        self.assertEqual(error["booking_check"], "unavailable")
        error = self.reserve("OK", "<p>系统维护</p>")
        self.assertEqual(error["reason"], "LIBRARY_MAINTENANCE")
        self.assertEqual(error["verification_issue"], "UNRECOGNIZED_PAGE")
        self.assertEqual(error["code"], "ACTION_UNVERIFIED")
        error = self.reserve("OK", (302, WRITE))
        self.assertEqual(error["reason"], "VERIFICATION_BOOKING_REDIRECT")
        error = self.reserve("OK", '<input name="execution"><input name="password">')
        self.assertEqual(error["reason"], "VERIFICATION_AUTH_EXPIRED")
        self.assertEqual(self.calls.count(WRITE), 6)

    def test_other_area_unchanged_swap_and_no_implicit_swap(self):
        wrong_area = self.reserve("OK", CARD.replace("东区", "西区"))
        self.assertEqual(wrong_area["reason"], "BOOKING_MISMATCH")
        original = CARD.replace("A01", "B02")
        unchanged = self.reserve("OK", original, original=original)
        self.assertEqual(unchanged["reason"], "BOOKING_UNCHANGED")
        denied = self.reserve("已有预约，是否换座", EMPTY, 5)
        self.assertEqual(denied["reason"], "EXISTING_BOOKING")
        self.assertEqual(denied["reason_source"], "submission")
        self.assertEqual(sum("/updateseat/" in c for c in self.calls), 1)
