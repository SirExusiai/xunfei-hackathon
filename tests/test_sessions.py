"""会话升级、复用与多进程互斥。子进程继承临时状态目录，不访问学校。"""
from contextlib import closing
import sqlite3
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from test_extensions import ExtensionCase
from test_live import LIVE, reply
from xjtu_agent import store
from xjtu_agent.core import CampusError, expired

if LIVE:
    import requests
    from xjtu_agent import auth, live


@unittest.skipUnless(LIVE, "需要真实适配器依赖")
class Sessions(ExtensionCase):
    def save(self, network, sites=(), profile="A"):
        with auth.Session("undergrad", dict(network=network, sites=sites, ua="fixture-" + network)) as s:
            s.cookies.set("demo", network, domain="example.invalid")
            store.save(s.role, s.snapshot(), profile=profile)

    def old_database(self, blob):
        store.directory().mkdir(mode=0o700)
        with closing(sqlite3.connect(store.directory() / "session.sqlite3")) as db, db:
            db.execute("CREATE TABLE profiles (name TEXT PRIMARY KEY, version TEXT UNIQUE, role TEXT, payload BLOB, active INTEGER NOT NULL)")
            db.execute("CREATE UNIQUE INDEX single_active ON profiles(active) WHERE active=1")
            db.execute("INSERT INTO profiles VALUES ('A','a','undergrad',?,1)", (blob,))
            db.execute("INSERT INTO profiles VALUES ('B','b','graduate',?,0)", (store.protect({"ua": "other"}),))
            db.execute("PRAGMA user_version=2")

    def test_upgrade_keeps_original_blobs_profiles_and_modes(self):
        blob = store.protect({"ua": "old", "network": "webvpn"})
        self.old_database(blob)
        self.assertEqual(store.read()[0], "a")
        self.assertIsNone(store.read(network="direct"))
        self.assertEqual(store.read(profile="B", network="direct")[0], "b")
        with closing(store.database()) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)
            self.assertEqual(db.execute("SELECT payload FROM sessions WHERE version='a'").fetchone()[0], blob)
        self.save("direct")
        self.assertEqual(store.read(network="webvpn")[0], "a")
        self.assertEqual(store.read()[2]["network"], "direct")

    def test_upgrade_is_atomic_if_payload_cannot_be_decoded(self):
        self.old_database(b"invalid")
        with self.assertRaises(CampusError):
            store.accounts()
        with closing(sqlite3.connect(store.directory() / "session.sqlite3")) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT payload FROM profiles WHERE name='A'").fetchone()[0], b"invalid")

    def test_v3_upgrade_isolates_mismatched_and_unreadable_sessions(self):
        store.directory().mkdir(mode=0o700)
        records = [
            ("A", "direct", "a", store.protect(dict(network="direct", sites=["attendance"]))),
            ("A", "webvpn", "b", store.protect(dict(network="direct", sites=["gateway"]))),
            ("B", "direct", "c", b"corrupt"),
        ]
        with closing(sqlite3.connect(store.directory() / "session.sqlite3")) as db, db:
            store._migrate(db)
            db.execute("INSERT INTO profiles VALUES ('A','undergrad',1,'direct'), ('B','undergrad',0,'direct')")
            db.executemany("INSERT INTO sessions VALUES (?,?,?,?)", records)

        with patch.object(store, "_decode", side_effect=AssertionError("migration decoded a session")):
            with closing(store.database()) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)
                self.assertEqual(db.execute("SELECT * FROM sessions ORDER BY version").fetchall(), records)
        self.assertEqual(self.invoke(["status"])["data"]["network"], "direct")
        summary = self.invoke("auth status --all".split())
        self.assertFalse(summary["meta"]["complete"])
        self.assertEqual(summary["meta"]["failed_sources"], [dict(source="webvpn", code="STATE_ERROR")])
        rows = {(row["network"], row["service"]): row for row in summary["data"]}
        self.assertEqual(rows["direct", "attendance"]["session"], "saved")
        self.assertEqual(rows["webvpn", "gateway"]["session"], "invalid")
        self.assertIsNone(rows["webvpn", "gateway"]["verified"])
        self.assertTrue(self.invoke("auth status --all --network direct".split())["meta"]["complete"])
        for cmd in ("auth use A --network webvpn", "auth use B"):
            self.assertEqual(self.invoke(cmd.split(), 6)["error"]["code"], "STATE_ERROR")
            self.assertEqual(store.account()["profile"], "A")
            self.assertEqual(store.account()["network"], "direct")
        with patch.object(auth, "authorize", side_effect=AssertionError), patch("socket.socket.connect", side_effect=AssertionError):
            failed = self.invoke("auth login --profile A --force --network direct --qr".split(), 6)
            self.assertEqual(failed["error"]["code"], "STATE_ERROR")
        with patch.object(live.LiveCampus, "schedule", return_value=[]) as query:
            self.assertEqual(self.invoke(["schedule", "week"])["data"], [])
            for flags in (["--network", "webvpn"], ["--profile", "B"]):
                self.assertEqual(self.invoke([*flags, "auth", "status", "--all"], 6)["error"]["code"], "STATE_ERROR")
                reply = self.invoke([*flags, "schedule", "week"], 6)
                self.assertEqual(reply["error"]["code"], "STATE_ERROR")
            query.assert_called_once()
        with self.assertRaises(CampusError):
            store.touch("b", "gateway", 42)
        with closing(store.database()) as db:
            # 正常查询可能刷新直连版本，另两份记录应保持原样。
            rows = db.execute("SELECT * FROM sessions WHERE name='B' OR network='webvpn' ORDER BY version")
            self.assertEqual(rows.fetchall(), records[1:])

    def test_incomplete_v3_schema_is_not_promoted(self):
        store.directory().mkdir(mode=0o700)
        path = store.directory() / "session.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            store._migrate(db)
            db.execute("ALTER TABLE sessions RENAME COLUMN payload TO unknown")
        self.assertEqual(self.invoke(["status"], 6)["error"]["code"], "STATE_ERROR")
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='leases'").fetchone())

    def test_one_lookup_pins_the_selected_account(self):
        self.save("direct", ["attendance"], profile="B")
        self.save("direct", ["attendance"], profile="A")
        with patch.object(store, "accounts", side_effect=AssertionError), \
                patch.object(store, "database", wraps=store.database) as opened, \
                patch.object(live, "run", return_value=[]) as run:
            self.invoke("schedule week".split())
            self.assertEqual(opened.call_count, 1)
            self.assertEqual(run.call_args.args[1].profile, "A")
            self.assertEqual(run.call_args.args[2][0], store.read(profile="A")[0])
        self.invoke("auth logout --profile A".split())
        self.assertEqual(self.invoke("schedule week".split(), 3)["error"]["code"], "AUTH_REQUIRED")
        self.assertIsNotNone(store.read(profile="B"))

    def test_selective_use_logout_and_stale_refresh(self):
        self.save("direct")
        direct = store.read()
        self.save("webvpn")
        vpn = store.read()
        status = self.invoke("auth status --profile A".split())["data"]
        self.assertEqual(status["network"], "webvpn")
        self.assertEqual(status["networks"], ["direct", "webvpn"])
        self.assertEqual(len(store.accounts()), 1)
        self.invoke("auth use A --network direct".split())
        self.assertEqual(store.read(), direct)
        self.invoke("auth logout --profile A --network direct".split())
        store.save(direct[1], direct[2], previous=direct[0])
        self.assertEqual(store.read(), vpn)
        self.assertIsNone(store.read(network="direct"))
        self.assertEqual(self.invoke("auth status --network direct".split())["data"]["session"], "absent")
        self.invoke("auth use A --network direct".split(), 3)
        self.assertEqual(store.read(), vpn)
        self.save("direct")
        self.invoke("auth logout --profile A".split())
        self.assertEqual(store.accounts(), [])
        with closing(store.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)

    def test_valid_session_reused_before_prompt_and_without_crossing_networks(self):
        self.save("direct", ["academic"])
        self.save("webvpn", ["gateway", "academic"])
        self.save("direct", ["academic"], profile="B")
        verified = []
        def verify(session, site):
            self.assertEqual(session.cookies.get("demo"), session.network)
            verified.append((session.network, site, session.gateway_login))
        with patch.object(auth, "verify", side_effect=verify), patch.object(auth, "authorize") as authorize, \
                patch.object(auth, "scan") as scan, patch.object(auth, "require_terminal") as terminal:
            for network, flags in [("direct", []), ("webvpn", ["--qr"])]:
                result = self.invoke(["auth", "login", "--profile", "A", "--network", network, *flags])
                self.assertTrue(result["data"]["reused"])
                self.assertEqual(store.read()[2]["network"], network)
            authorize.assert_not_called()
            terminal.assert_not_called()
            scan.assert_not_called()
        self.assertEqual(verified, [("direct", "academic", False), ("webvpn", "gateway", True),
                                    ("webvpn", "academic", False)])
        self.assertEqual(store.account()["profile"], "A")

    def test_sso_renews_only_target_slot(self):
        self.save("direct", ["academic"])
        self.save("webvpn", ["gateway", "library"])
        vpn = store.read()
        def grant(session, site):
            session.sites.add(site)
        with patch.object(auth, "authorize", side_effect=grant) as authorize, \
                patch.object(auth, "verify", side_effect=[expired(), None, None]), \
                patch.object(auth, "_new_login") as fresh:
            for site in ("academic", "lms"):
                self.assertTrue(self.invoke(["auth", "login", "--qr", "--network", "direct",
                                             "--service", site])["data"]["reused"])
            self.assertEqual([c.args[1] for c in authorize.call_args_list], ["academic", "lms"])
            fresh.assert_not_called()
        self.assertIn("lms", store.read()[2]["sites"])
        self.assertEqual(store.read(network="webvpn"), vpn)

    def test_network_failure_does_not_prompt_or_overwrite(self):
        self.save("direct", ["academic"])
        saved = store.read()
        with patch.object(auth, "verify", side_effect=requests.Timeout()), patch.object(auth, "authorize") as grant:
            self.assertEqual(self.invoke(["auth", "login", "--qr"], 4)["error"]["code"], "NETWORK_ERROR")
            grant.assert_not_called()
        self.assertEqual(store.read(), saved)

    def test_valid_gateway_does_not_request_new_qr_for_site_failure(self):
        self.save("webvpn", ["gateway"])
        old = store.read()
        with patch.object(auth, "verify") as verify, patch.object(auth, "authorize", side_effect=expired()) as grant, \
                patch.object(auth, "_new_login") as fresh:
            error = self.invoke("auth login --service library --qr".split(), 3)["error"]
            self.assertEqual(error["code"], "INTERACTION_REQUIRED")
            self.assertEqual(verify.call_args.args[1], "gateway")
            grant.assert_called_once()
            self.assertEqual(grant.call_args.args[1], "library")
            fresh.assert_not_called()
        self.assertEqual(store.read(), old)

    def test_gateway_maintenance_is_not_expiry(self):
        self.save("webvpn", ["gateway", "library"])
        with patch.object(requests.adapters.HTTPAdapter, "send", side_effect=lambda req, **kw: reply(req, "<p>维护</p>")), \
                patch.object(auth, "authorize") as grant:
            error = self.invoke("auth login --service library --qr".split(), 4)["error"]
            self.assertEqual(error["code"], "UPSTREAM_FORMAT")
            grant.assert_not_called()

    def test_automatic_ticket_exchange_respects_the_same_lock(self):
        self.save("direct", ["academic"])
        with store.login_lock("A"), patch.object(auth, "authorize") as grant:
            self.assertEqual(self.invoke("lms courses".split(), 3)["error"]["code"], "LOGIN_IN_PROGRESS")
            self.assertEqual(self.invoke("auth logout --profile A".split(), 3)["error"]["code"], "LOGIN_IN_PROGRESS")
            with patch.object(auth, "verify"):
                self.assertTrue(self.invoke("auth status --check".split())["data"]["verified"])
            grant.assert_not_called()

    def test_missing_network_and_wrong_role_do_not_reuse_other_sessions(self):
        self.save("direct", ["academic"])
        with patch.object(auth, "authorize") as grant, patch.object(auth, "verify") as check:
            self.invoke("auth login --role graduate --profile A --qr".split(), 2)
            result = self.invoke("--network webvpn exams list".split(), 3)
            self.assertIn("--network webvpn", result["error"]["message"])
            grant.assert_not_called()
            check.assert_not_called()
        self.assertEqual(store.account()["networks"], ["direct"])

    def test_expiry_and_force_login_keep_previous_slot_until_verified(self):
        self.save("webvpn", ["gateway", "library"])
        vpn = store.read()
        self.save("direct", ["academic"])
        old = store.read()
        with patch.object(auth, "verify", side_effect=[expired(), None]), \
                patch.object(auth, "authorize", side_effect=[expired(), None]) as grant:
            self.assertFalse(self.invoke(["auth", "login", "--qr"])["data"]["reused"])
            self.assertEqual(grant.call_count, 2)
            self.assertTrue(grant.call_args.kwargs["interactive"])
        fresh = store.read()
        self.assertNotEqual(fresh[0], old[0])
        with patch.object(auth, "authorize", side_effect=CampusError("CANCELLED", "取消", 130)) as grant, \
                patch.object(auth, "verify") as verify:
            self.invoke("auth login --force --qr".split(), 130)
            self.assertTrue(grant.call_args.kwargs["interactive"])
            verify.assert_not_called()
        self.assertEqual(store.read(), fresh)
        self.assertEqual(store.read(network="webvpn"), vpn)

    def test_explicit_network_and_auto_service_routing(self):
        self.save("webvpn", ["gateway", "library"])
        self.save("direct", ["library", "fitness"])
        seen = []
        def respond(req, **kw):
            seen.append(req.url)
            if req.url == auth.WEBVPN_LOGIN_URL:
                return reply(req, "西安交通大学WebVPN - 资源站点")
            self.assertEqual(req.url, auth.vpn_url("http://rg.lib.xjtu.edu.cn:8086/my/"))
            return reply(req, "<p>暂无入馆申请</p>")
        with patch.object(auth, "can_reach_campus_network", return_value=False), \
                patch.object(requests.adapters.HTTPAdapter, "send", side_effect=respond):
            self.assertIsNone(self.invoke(["library", "booking"])["data"])
            self.invoke("--network direct library booking".split(), 3)
            self.assertEqual(len(seen), 2)
            self.assertEqual(store.account()["network"], "direct")
            self.invoke("--network webvpn library booking".split())
            self.assertEqual(len(seen), 4)
        self.invoke("auth use A --network webvpn".split())
        with patch.object(auth, "verify") as check:
            data = self.invoke("auth status --check --service fitness".split())["data"]
            self.assertEqual(data["network"], "direct")
            self.invoke("auth status --check --network webvpn --service fitness".split(), 5)
            check.assert_called_once()
        self.assertEqual(store.account()["network"], "webvpn")

    def test_process_lock_covers_login_and_is_released_on_crash(self):
        marker = self.root / "ready"
        child = """
import os,sys
from pathlib import Path
from xjtu_agent import auth, cli
def hold(args):
    Path(sys.argv[1]).touch()
    sys.stdin.readline()
    os._exit(0)
auth._new_login = hold
cli.main(["auth", "login", "--profile", "A", "--qr"])
"""
        with subprocess.Popen([sys.executable, "-c", child, str(marker)], stdin=subprocess.PIPE) as proc:
            try:
                deadline = time.monotonic() + 10
                while not marker.exists() and time.monotonic() < deadline and proc.poll() is None:
                    time.sleep(0.03)
                self.assertTrue(marker.exists())
                with patch.object(auth, "_new_login") as fresh:
                    error = self.invoke("auth login --profile A --qr --force".split(), 3)["error"]
                    self.assertEqual(error["code"], "LOGIN_IN_PROGRESS")
                    fresh.assert_not_called()
                with store.login_lock("B"):
                    self.save("direct", profile="B")
            finally:
                proc.communicate(input=b"done\n", timeout=5)
        self.assertEqual(proc.returncode, 0)
        with store.login_lock("A"):
            self.assertEqual(store.account()["profile"], "B")

    def test_overlapping_commands_wait_for_first_login(self):
        child = """
import sys
from xjtu_agent import auth, store
with store.login_lock("A") as owner:
    print("ready", flush=True)
    sys.stdin.readline()
    with auth.Session("undergrad", {"sites": ["academic"], "ua": "fixture"}) as s:
        store.save(s.role, s.snapshot(), profile="A", owner=owner)
"""
        for cmd in ("auth login --profile A --qr", "--profile A exams list"):
            with self.subTest(cmd=cmd), subprocess.Popen(
                [sys.executable, "-c", child], stdin=subprocess.PIPE, stdout=subprocess.PIPE
            ) as proc:
                try:
                    self.assertEqual(proc.stdout.readline().strip(), b"ready")
                    alive = store._process_alive

                    def release(pid, expires):
                        if not proc.stdin.closed:
                            proc.stdin.close()
                        return alive(pid, expires)

                    with patch.object(store, "_process_alive", side_effect=release) as waited, \
                            patch.object(auth, "verify"), patch.object(auth, "_new_login") as fresh, \
                            patch.object(live.LiveCampus, "exams", return_value=[]):
                        result = self.invoke(cmd.split())
                        self.assertTrue(waited.called)
                        if cmd.startswith("auth"):
                            self.assertTrue(result["data"]["reused"])
                        fresh.assert_not_called()
                finally:
                    proc.stdin.close()
                    proc.wait(timeout=10)
                self.assertEqual(proc.returncode, 0)
                store.logout("A")

    def test_verified_gateway_survives_site_challenge(self):
        store.save("undergrad", dict(network="webvpn", sites=["gateway"], ua="fixture", identity="sample"), profile="A")

        def verify(session, site):
            if site == "gateway":
                session.cookies.set("vpn", "renewed", domain="webvpn.xjtu.edu.cn")

        def grant(session, site, *, interactive=False, **kwargs):
            self.assertEqual(site, "lms")
            if not interactive:
                raise expired()
            self.assertFalse(session.gateway_login)
            self.assertEqual(session.cookies.get("vpn"), "renewed")
            session.scan_id = "sample"
            session.sites.add(site)

        with patch.object(auth, "verify", side_effect=verify), patch.object(auth, "authorize", side_effect=grant):
            self.invoke("auth login --profile A --service lms --qr".split())
        self.assertEqual(store.read()[2]["sites"], ["gateway", "lms"])
