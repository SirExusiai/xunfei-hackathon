"""Only synthetic identities and replayed pages. Never reach a campus host."""

import os
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

from test_extensions import ExtensionCase
from test_live import LIVE
from xjtu_agent import credentials, discovery, store, notices
from xjtu_agent.core import CampusError, expired

if LIVE:
    import requests
    from xjtu_agent import auth, live, learning
    from xjtu_agent.upstream.library.seats import reserve_seat


class Commands(ExtensionCase):
    def demo(self, cmd):
        return self.invoke(["--mock", *cmd.split()])["data"]

    def test_mock_extensions(self):
        for cmd in (
            "jobs list --city 西安",
            "jobs fairs --next 3",
            "lectures list",
            "lectures show 1",
            "services search 校园网",
            "library availability",
            "doctor",
            "today",
            "auth refresh",
            "attendance summary",
            "todo",
            "auth forget",
            "lms courses --term current",
        ):
            with self.subTest(cmd=cmd):
                self.assertTrue(self.demo(cmd))
        self.assertEqual(self.demo("card summary")["spent_cents"], 1250)
        self.assertEqual(
            len(self.demo("study-space --campus 兴庆校区 --section 3 --end-section 4")["rooms"]), 2
        )
        self.assertFalse(self.demo("lms assignments list --overdue"))
        self.assertFalse(self.demo("lms courses --term 2000-2001-1"))
        self.assertEqual(self.demo("schedule today --profile A --network direct"), self.demo("schedule today"))
        self.assertFalse((store.directory() / "session.sqlite3").exists())

    def test_ics_and_conflict(self):
        path = self.root / "test.ics"
        cmd = [
            "--mock",
            "agenda",
            "--next",
            "10",
            "--include",
            "lectures",
            "--include",
            "fairs",
            "--export-ics",
            str(path),
        ]
        rows = self.invoke(cmd)["data"]["events"]
        self.assertTrue(any(r.get("conflict") for r in rows))
        lines = path.read_bytes().split(b"\r\n")
        self.assertEqual(lines.count(b"BEGIN:VEVENT"), len(rows))
        self.assertLessEqual(max(map(len, lines)), 75)
        self.assertEqual(self.invoke(cmd, 6)["error"]["code"], "FILE_EXISTS")

    def test_invalid_arguments(self):
        for cmd in (
            "agenda --next 0",
            "jobs fairs --next 0",
            "card summary --month 2026-13",
            "lectures show 0",
            "auth login --fix-permissions",
            "auth login --qr --remember",
            "auth forget --network webvpn",
        ):
            self.invoke(["--mock", *cmd.split()], 2)

    def test_aggregation_preserves_errors(self):
        result = self.invoke(["agenda"])
        self.assertEqual({e["source"] for e in result["data"]["errors"]}, {"schedule", "exams", "lms"})
        for err in result["data"]["errors"]:
            service = {"schedule": "attendance", "exams": "academic", "lms": "lms"}[err["source"]]
            self.assertEqual(err["auth_service"], service)
            self.assertEqual(err["auth_login_args"][:4], ["auth", "login", "--service", service])
            self.assertEqual(result["data"]["coverage"][err["source"]]["status"], "error")

    def test_next_week_includes_sunday_and_reports_exams_outside_window(self):
        exams = [dict(course="下周日考试", date="2026-12-20", start="14:00", end="16:00"),
                 dict(course="月底考试", date="2026-12-30", start="14:00", end="16:00"),
                 dict(course="待定", date=None, start=None, end=None)]
        with (patch.dict(os.environ, XJTU_MOCK_DATE="2026-12-13"),
              patch("xjtu_agent.mock.MockCampus.exams", return_value=exams)):
            rolling = self.demo("agenda --next 7")
            week = self.demo("agenda --next-week")
            self.assertEqual(self.demo("agenda"), rolling)
            self.invoke("--mock agenda --next-week --next 7".split(), 2)
            self.invoke("--mock agenda --next 7 --next-week".split(), 2)
            self.invoke("--mock agenda --next 0".split(), 2)
        self.assertEqual((rolling["start_date"], rolling["end_date"]), ("2026-12-13", "2026-12-19"))
        self.assertEqual(rolling["coverage"]["exams"]["outside_range"], 2)
        self.assertEqual((week["start_date"], week["end_date"]), ("2026-12-14", "2026-12-20"))
        self.assertEqual(week["coverage"]["exams"], dict(status="ok", in_range=1, outside_range=1, uncertain=1))
        self.assertEqual([r["course"] for r in week["events"] if r["source"] == "exams"], ["下周日考试"])
        self.assertEqual(week["coverage"]["schedule"]["in_range"], 5)
        self.assertTrue(week["coverage"]["lms"]["in_range"])

    def test_demo_preview(self):
        self.demo("evaluations preview demo-1 --percent 80 --comment ok")
        cmd = "--mock evaluations submit demo-1 --percent 90 --comment ok --confirm"
        self.assertEqual(self.invoke(cmd.split(), 3)["error"]["code"], "PREVIEW_CHANGED")

    def test_subscription_isolation(self):
        for source in ["jobs", "lectures"]:
            self.demo("notices subscribe --source " + source)
        with patch.object(
            notices,
            "fetch_feed",
            side_effect=[expired(), [dict(title="ok", url="https://example.invalid", date="2026-01-01")]],
        ):
            reply = self.invoke(["--mock", "notices", "poll"])
            self.assertEqual(len(reply["data"]), 1)
            self.assertEqual(reply["meta"]["failed_sources"][0]["source"], "jobs")

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_credentials_require_explicit_permission(self):
        path = self.root / "local"
        path.write_text("account sample\npassword = a=b!\n")
        path.chmod(0o644)
        with self.assertRaises(CampusError):
            credentials.read_file(path)
        self.assertEqual(credentials.read_file(path, True), ("sample", "a=b!"))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        ref = credentials.binding(("sample", "a=b!"), path)
        path.write_text("account=other\npassword example\n")
        with self.assertRaises(CampusError):
            credentials.load(ref)

    def test_vault(self):
        with patch.object(credentials, "vault") as vault:
            ref = credentials.binding(("demo", "fixture"), None)
            self.assertNotIn("fixture", str(ref))
            vault.return_value = '["demo","fixture"]'
            self.assertEqual(credentials.load(ref), ["demo", "fixture"])
            credentials.remove(ref)
            self.assertEqual(vault.call_args.args[0], "delete")


@unittest.skipUnless(LIVE, "requires live adapter dependencies")
class Recovery(ExtensionCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(requests.Session, "send", side_effect=AssertionError("no network")))
        self.enterContext(patch.object(auth, "require_terminal"))
        self.enterContext(patch.object(auth, "verify", side_effect=self.verify))
        self.enterContext(patch.object(auth, "authorize", side_effect=self.grant))
        for name in ("schedule", "exams", "courses", "balance"):
            self.enterContext(patch.object(live.LiveCampus, name, return_value=[]))
        self.pw = self.root / "config"
        self.pw.write_text("account sample\npassword synthetic-only\n")
        self.pw.chmod(0o600)
        self.identity = "sample"
        self.logins = []

    def verify(self, session, site):
        self.assertTrue(session.cookies.get("site", domain="webvpn.xjtu.edu.cn" if site == "gateway" else site + ".invalid"))

    def grant(self, session, site, interactive=False, **kwargs):
        if not interactive:
            raise expired()
        session.login_id = credentials.fingerprint(self.identity)
        self.logins.append(site)
        session.cookies.set("site", "ok", domain="webvpn.xjtu.edu.cn" if site == "gateway" else site + ".invalid")
        session.sites.add(site)

    def test_qr_password_and_ten_switches(self):
        self.invoke("auth login --qr".split())
        self.invoke(["auth", "login", "--service", "attendance", "--env-file", str(self.pw)])
        for _ in range(10):
            for cmd in ("schedule today", "exams list", "lms courses"):
                self.invoke(cmd.split())
        self.assertEqual(self.logins, ["academic", "attendance", "lms"])
        self.assertEqual(len(self.invoke("auth refresh".split())["data"]), 3)
        self.assertNotIn(b"synthetic-only", (store.directory() / "session.sqlite3").read_bytes())
        self.assertEqual(len(list(store.directory().glob("*.sqlite3"))), 1)
        self.invoke("auth logout --service attendance".split())
        self.invoke("schedule today".split(), 3)
        self.invoke("exams list".split())
        self.invoke("auth forget".split())
        self.assertIsNone(store.provider("default"))
        self.invoke("card balance".split(), 3)

    def test_wrong_identity_preserves_data(self):
        self.invoke("auth login --qr".split())
        saved = store.read()
        self.identity = "other"
        error = self.invoke("auth login --service attendance --qr".split(), 3)
        self.assertEqual(error["error"]["code"], "ACCOUNT_MISMATCH")
        self.assertEqual(store.read(), saved)

    def test_recovery_disabled_after_failure(self):
        self.invoke(["auth", "login", "--env-file", str(self.pw)])
        with patch.object(auth, "_new_login", side_effect=CampusError("AUTH_FAILED", "failure", 3)) as login:
            self.invoke("schedule today".split(), 3)
            self.invoke("schedule today".split(), 3)
            login.assert_called_once()
        self.assertTrue(store.provider("default")["paused"])

    def test_version_conflict_and_logout(self):
        self.invoke("auth login --qr".split())
        ver, role, data = store.read()
        self.invoke("auth logout".split())
        self.assertFalse(store.save(role, data, previous=ver))
        self.assertIsNone(store.read())

    def test_qms_changed_and_replay(self):
        self.invoke("auth login --qr".split())

        def guard(detail, submit):
            store.preview_guard("default", "direct", "demo", detail, {"id": "r"}, submit)

        guard([100, 0], False)
        with self.assertRaises(CampusError):
            guard([0, 100], True)
        with self.assertRaises(CampusError):
            guard([100, 0], True)
        guard([100, 0], False)
        guard([100, 0], True)
        with self.assertRaises(CampusError):
            guard([100, 0], True)

    def test_wrong_area(self):
        api = Mock()
        api.campus.return_value = {"campus": "east"}
        api.get_area_names.side_effect = [{"a": "甲"}, {}, {}]
        api.get_my_booking.side_effect = [None, dict(area="乙", seat_id="01")]
        api.get_seats.return_value = ([SimpleNamespace(available=True, seat_id="01")], {})
        with self.assertRaises(CampusError) as caught:
            reserve_seat(api, "a", "01", False)
        self.assertEqual(caught.exception.code, "ACTION_UNVERIFIED")
        api._get.assert_called_once()

    def test_lms_filter_before_details_and_partial(self):
        api = Mock()
        api.get_my_courses.return_value = [
            dict(id=i, name=str(i), semester=dict(code=code))
            for i, code in enumerate(["2025-1", "2026-1", "2026-1", "2026-1"])
        ]
        args = SimpleNamespace(course_id=None, term="2026-2027-1", partial=True, failed_courses=[])
        detail = Mock(side_effect=[[1], requests.Timeout(), [3]])
        self.assertEqual(learning.assignments(None, args, api, detail), [1, 3])
        self.assertEqual(args.failed_courses, [2])
        self.assertEqual(detail.call_count, 3)

    def test_public_replay(self):
        body = '<a href="/wxlecturecontent/1"><h4>讲座预告</h4><p><span>主讲</span><span>示例</span></p>2026-12-12 08:00</a>'
        with patch.object(requests.Session, "get", return_value=Mock(content=body.encode("gbk"))):
            self.assertEqual(discovery.query("lectures", date(2026, 12, 12))[0]["speaker"], "示例")
        response = Mock()
        response.json.return_value = dict(
            state=1, object=dict(list=[dict(title="招聘", url="/post", cityName="西安市")])
        )
        with patch.object(requests.Session, "post", return_value=response):
            self.assertEqual(
                discovery.query("jobs", date.today(), city="西安")[0]["url"], discovery.JOB + "/post"
            )

    def test_expired_read_renews_once_and_write_never_replays(self):
        self.invoke(["auth", "login", "--env-file", str(self.pw)])
        self.invoke("schedule today".split())
        with patch.object(live.LiveCampus, "schedule", side_effect=[expired(), []]) as query:
            self.invoke("schedule today".split())
            self.assertEqual(query.call_count, 2)
        self.assertEqual(self.logins, ["academic", "attendance", "attendance"])
        with patch.object(auth, "can_reach_campus_network", return_value=True):
            self.invoke("auth login --service library --network direct".split())
            with patch.object(live.LiveCampus, "reserve", side_effect=expired()) as submit:
                self.invoke("library reserve --area demo --seat A1 --confirm".split(), 3)
                submit.assert_called_once()
        self.assertEqual(self.logins.count("library"), 1)

    def test_v3_migration_preserves_both_networks(self):
        from contextlib import closing
        import sqlite3

        store.directory().mkdir(mode=0o700)
        with closing(sqlite3.connect(store.directory() / "session.sqlite3")) as db, db:
            store._migrate(db)
            db.execute("INSERT INTO profiles VALUES ('A','undergrad',1,'direct')")
            for net in ["direct", "webvpn"]:
                blob = store.protect(dict(network=net, sites=["academic"]))
                db.execute("INSERT INTO sessions VALUES ('A',?,?,?)", (net, net, blob))
        for net in ["direct", "webvpn"]:
            ver, role, data = store.read(network=net)
            self.assertEqual((ver, role, data["sites"]), (net, "undergrad", ["academic"]))
        with closing(store.database()) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)

    def test_site_isolation(self):
        from xjtu_agent.session_state import select

        self.invoke(["auth", "login", "--env-file", str(self.pw)])
        self.invoke("schedule today".split())
        self.invoke("card balance".split())
        data = store.read()[2]
        self.assertEqual({c["domain"] for c in select(data, "attendance")["cookies"]}, {"attendance.invalid"})
        self.assertEqual({c["domain"] for c in select(data, "card")["cookies"]}, {"card.invalid"})

    def test_live_cache_expiry_and_refresh(self):
        self.invoke("auth login --qr".split())
        version = store.read()[0]
        loader = Mock(side_effect=[[1], [2], [3]])

        def get(refresh=False):
            return store.cached("default", "direct", version, "k", 60, loader, SimpleNamespace(refresh=refresh))

        self.assertEqual(get(), [1])
        self.assertEqual(get(), [1])
        self.assertEqual(get(True), [2])
        with patch.object(store.time, "time", return_value=9_999_999_999):
            self.assertEqual(get(), [3])
        self.assertEqual(loader.call_count, 3)

    def test_renewal_reloads_completed_login_and_rejects_replaced_profile(self):
        self.invoke(["auth", "login", "--env-file", str(self.pw)])
        stale = store.read()
        self.invoke("lms courses".split())
        args = SimpleNamespace(profile="default", network="direct")
        with patch.object(auth, "authorize") as grant:
            self.assertEqual(live.fetch("courses", args, stale), [])
            grant.assert_not_called()
            self.invoke("auth logout --service lms".split())
            with self.assertRaises(CampusError) as blocked:
                live.fetch("courses", args, stale)
            self.assertEqual(blocked.exception.code, "SESSION_CHANGED")
            self.invoke("auth logout".split())
            store.save("undergrad", dict(network="direct", sites=["lms"], identity=stale[2]["identity"]))
            with self.assertRaises(CampusError) as replaced:
                live.fetch("courses", args, stale)
            self.assertEqual(replaced.exception.code, "SESSION_CHANGED")
            grant.assert_not_called()

    def test_reader_does_not_overwrite_login(self):
        self.invoke("auth login --qr".split())
        saved = store.read()

        def rotate(api, args):
            api.session.cookies.set("rotate", "old", domain="jwxt.xjtu.edu.cn")
            return []

        with store.login_lock("default"), patch.object(live.LiveCampus, "exams", rotate):
            self.invoke("exams list".split())
        self.assertEqual(store.read(), saved)

    def test_webvpn_recovery_only_authenticates_missing_site(self):
        self.invoke(["auth", "login", "--network", "webvpn", "--env-file", str(self.pw)])
        self.invoke("lms courses".split())
        self.invoke("auth login --service attendance".split())
        with patch.object(live.LiveCampus, "booking", return_value=None):
            self.invoke("library booking".split())
        self.assertEqual(self.logins, ["gateway", "academic", "lms", "attendance", "library"])
