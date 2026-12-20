from __future__ import annotations

import io
import json
import logging
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from web import admin_auth
from web.admin_auth import AdminAuth, hash_password, verify_password
from web.russound_server import RussoundHTTPServer
from web import russound_server

PASSWORD = "correct horse battery staple"
FAST = {"n": 2 ** 14, "r": 8, "p": 1}


class Fixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.password_file = self.root / "russound-admin.scrypt"
        self.password_file.write_text(hash_password(PASSWORD, **FAST) + "\n")
        self.lockout_file = self.root / "admin-lockout.json"
        self.audit_file = self.root / "admin-audit.log"
        self.clock = [1_800_000_000.0]

    def auth(self):
        return AdminAuth(self.password_file, self.lockout_file, clock=lambda: self.clock[0], audit_file=self.audit_file)


class HashTests(unittest.TestCase):
    def test_round_trip_and_malformed_hashes(self):
        encoded = hash_password(PASSWORD, **FAST)
        self.assertTrue(encoded.startswith("scrypt$16384$8$1$"))
        self.assertTrue(verify_password(PASSWORD, encoded))
        self.assertFalse(verify_password(PASSWORD + "x", encoded))
        for bad in ("", "plain", "scrypt$1$8$1$AA==$AA==", "bcrypt$16384$8$1$AA==$AA==", encoded.replace("$8$", "$99$")):
            self.assertFalse(verify_password(PASSWORD, bad), bad)
        self.assertNotEqual(hash_password(PASSWORD, **FAST), encoded, "every hash has its own salt")


class LockoutAndSessionTests(Fixture):
    def test_login_creates_a_session_with_csrf(self):
        auth = self.auth()
        result, session_id, _ = auth.login(PASSWORD, "192.0.2.5")
        self.assertEqual(result, "ok")
        described = auth.describe(session_id)
        self.assertTrue(described["authenticated"])
        self.assertEqual(auth.authorize(session_id, described["csrf_token"]), None)
        self.assertEqual(auth.authorize(session_id, None), "csrf")
        self.assertEqual(auth.authorize(session_id, "wrong"), "csrf")
        self.assertEqual(auth.authorize("forged", described["csrf_token"]), "unauthenticated")

    def test_five_failures_lock_for_fifteen_minutes_and_attempts_extend_it(self):
        auth = self.auth()
        for _ in range(4):
            self.assertEqual(auth.login("wrong", "a")[0], "invalid")
        self.assertEqual(auth.login("wrong", "b")[0], "locked", "the budget is global, not per client")
        self.assertEqual(auth.login(PASSWORD, "c")[0], "locked", "even the right password is refused while locked")
        self.clock[0] += admin_auth.LOCK_SECONDS - 1
        self.assertEqual(auth.login(PASSWORD, "c")[0], "locked", "the attempt during the lock extended it")
        self.clock[0] += admin_auth.LOCK_SECONDS + 1
        self.assertEqual(auth.login(PASSWORD, "c")[0], "ok")
        self.assertEqual(auth.locked_for(), 0)

    def test_lockout_survives_a_restart_and_clock_rollback(self):
        auth = self.auth()
        for _ in range(5):
            auth.login("wrong", "a")
        restarted = self.auth()
        self.assertGreater(restarted.locked_for(), 0)
        self.clock[0] -= 3600  # clock went backwards
        self.assertEqual(restarted.login(PASSWORD, "a")[0], "locked")

    def test_a_local_password_reset_revokes_sessions_and_clears_the_lockout(self):
        auth = self.auth()
        _, session_id, _ = auth.login(PASSWORD, "a")
        for _ in range(5):
            auth.login("wrong", "b")
        self.password_file.write_text(hash_password("a brand new passphrase", **FAST) + "\n")
        os.utime(self.password_file, ns=(1, 1))
        self.assertIsNone(auth.session(session_id))
        self.assertEqual(auth.login("a brand new passphrase", "c")[0], "ok")

    def test_idle_and_absolute_expiry(self):
        auth = self.auth()
        _, session_id, _ = auth.login(PASSWORD, "a")
        self.clock[0] += admin_auth.IDLE_SECONDS + 1
        self.assertIsNone(auth.session(session_id))
        _, session_id, _ = auth.login(PASSWORD, "a")
        for _ in range(int(admin_auth.ABSOLUTE_SECONDS / (admin_auth.IDLE_SECONDS - 60)) + 2):
            self.clock[0] += admin_auth.IDLE_SECONDS - 60
            if auth.session(session_id) is None:
                break
        self.assertIsNone(auth.session(session_id), "activity cannot extend a session beyond eight hours")

    def test_disruptive_actions_need_a_recent_password(self):
        auth = self.auth()
        _, session_id, _ = auth.login(PASSWORD, "a")
        csrf = auth.describe(session_id)["csrf_token"]
        self.assertIsNone(auth.authorize(session_id, csrf, recent=True))
        self.clock[0] += admin_auth.REAUTH_SECONDS + 1
        self.assertEqual(auth.authorize(session_id, csrf, recent=True), "reauthenticate")
        self.assertEqual(auth.reauthenticate(session_id, "wrong", "a")[0], "invalid")
        self.assertEqual(auth.reauthenticate(session_id, PASSWORD, "a")[0], "ok")
        self.assertIsNone(auth.authorize(session_id, csrf, recent=True))
        self.assertEqual(auth.describe(session_id)["csrf_token"], csrf, "reauthentication keeps the session")

    def test_per_client_throttle(self):
        auth = self.auth()
        for _ in range(admin_auth.CLIENT_MAX_ATTEMPTS):
            self.assertEqual(auth.login(PASSWORD, "a")[0], "ok")
        result, _, retry = auth.login(PASSWORD, "a")
        self.assertEqual(result, "throttled")
        self.assertGreater(retry, 0)
        self.assertEqual(auth.login(PASSWORD, "b")[0], "ok")

    def test_unconfigured_and_audit_without_secrets(self):
        missing = AdminAuth(self.root / "absent", None)
        self.assertEqual(missing.login(PASSWORD, "a")[0], "not_configured")
        self.assertFalse(missing.describe(None)["configured"])
        auth = self.auth()
        _, session_id, _ = auth.login(PASSWORD, "a")
        auth.login("wrong", "a")
        auth.logout(session_id, "a")
        events = [json.loads(line)["event"] for line in self.audit_file.read_text().splitlines()]
        self.assertEqual(events, ["login", "login_failed", "logout"])
        self.assertNotIn(PASSWORD, self.audit_file.read_text())
        self.assertNotIn(session_id, self.audit_file.read_text())


class CommandTests(Fixture):
    def test_set_writes_a_private_hash_file(self):
        target = self.root / "new.scrypt"
        with patch("getpass.getpass", side_effect=[PASSWORD, PASSWORD]), patch.object(admin_auth, "SCRYPT_N", 2 ** 14), \
                patch("sys.stderr", io.StringIO()):
            self.assertEqual(admin_auth.main(["set", "--file", str(target)]), 0)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertTrue(verify_password(PASSWORD, target.read_text()))
        # The deployment's runtime check (tool/deployment_compose.validate_runtime_files) needs read
        # and write access for every file under data/, where the documented reset writes this file.
        from tool.deployment_preflight import mode_access
        self.assertTrue(mode_access(target.stat(), os.getuid(), {os.getgid()}, 6))

    def test_a_pin_needs_the_explicit_opt_in_and_warns(self):
        target = self.root / "pin.scrypt"
        with patch("getpass.getpass", side_effect=["4711", "4711"]), self.assertRaises(SystemExit):
            admin_auth.main(["set", "--file", str(target)])
        self.assertFalse(target.exists())
        warning = io.StringIO()
        with patch("getpass.getpass", side_effect=["4711", "4711"]), patch.object(admin_auth, "SCRYPT_N", 2 ** 14), \
                patch("sys.stderr", warning):
            self.assertEqual(admin_auth.main(["set", "--allow-short", "--file", str(target)]), 0)
        self.assertTrue(verify_password("4711", target.read_text()))
        self.assertIn("Warning", warning.getvalue())
        with patch("getpass.getpass", side_effect=["471", "471"]), self.assertRaises(SystemExit):
            admin_auth.main(["hash", "--allow-short"])

    def test_short_or_mismatching_passwords_change_nothing(self):
        target = self.root / "none.scrypt"
        for answers in (["short", "short"], [PASSWORD, PASSWORD + "!"]):
            with patch("getpass.getpass", side_effect=answers), self.assertRaises(SystemExit):
                admin_auth.main(["set", "--file", str(target)])
        self.assertFalse(target.exists())


class EndpointTests(Fixture):
    def setUp(self):
        super().setUp()
        self.server = RussoundHTTPServer(None, None, admin=self.auth())
        self.addCleanup(self.server.server_close)
        self.client = self.server.app.test_client()

    def login(self, password=PASSWORD):
        return self.client.post("/api/admin/login", json={"password": password})

    def test_login_sets_a_strict_cookie_and_logout_needs_the_csrf_token(self):
        self.assertFalse(self.client.get("/api/admin/session").json["authenticated"])
        response = self.login()
        self.assertEqual(response.status_code, 200)
        cookie = response.headers["Set-Cookie"]
        for attribute in ("HttpOnly", "SameSite=Strict", "Path=/api/"):
            self.assertIn(attribute, cookie)
        self.assertNotIn("Secure", cookie, "plain HTTP for now (plan decision 6)")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        csrf = self.client.get("/api/admin/session").json["csrf_token"]
        self.assertEqual(self.client.post("/api/admin/logout", json={}).status_code, 403)
        out = self.client.post("/api/admin/logout", json={}, headers={admin_auth.CSRF_HEADER: csrf})
        self.assertEqual(out.status_code, 200)
        self.assertFalse(self.client.get("/api/admin/session").json["authenticated"])

    def test_extend_restarts_the_idle_time_and_needs_the_token(self):
        self.login()
        csrf = self.client.get("/api/admin/session").json["csrf_token"]
        self.clock[0] += 600
        self.assertEqual(self.client.get("/api/admin/session").json["idle_expires_in_seconds"], 300,
                         "reading the session does not extend it")
        self.assertEqual(self.client.post("/api/admin/extend", json={}).status_code, 403, "token required")
        extended = self.client.post("/api/admin/extend", json={}, headers={admin_auth.CSRF_HEADER: csrf})
        self.assertEqual(extended.status_code, 200)
        self.assertEqual(extended.json["idle_expires_in_seconds"], admin_auth.IDLE_SECONDS)
        self.assertEqual(extended.headers["Cache-Control"], "no-store")
        self.client.post("/api/admin/logout", json={}, headers={admin_auth.CSRF_HEADER: csrf})
        self.assertEqual(self.client.post("/api/admin/extend", json={}, headers={admin_auth.CSRF_HEADER: csrf})
                         .status_code, 401, "nothing to extend after logout")

    def test_failures_are_generic_then_locked(self):
        first = self.login("wrong")
        self.assertEqual((first.status_code, first.json["error"]["message"]), (401, "Login failed."))
        for _ in range(4):
            last = self.login("wrong")
        self.assertEqual(last.status_code, 429)
        self.assertIn("Retry-After", last.headers)

    def test_cross_site_login_is_rejected(self):
        response = self.client.post("/api/admin/login", json={"password": PASSWORD}, headers={"Origin": "https://evil.example"})
        self.assertEqual(response.status_code, 403)

    def test_privileged_routes_use_admin_required(self):
        @self.server.app.post("/api/test/privileged")
        def privileged():
            denied = self.server.admin_required(recent=True)
            return denied if denied is not None else {"done": True}

        self.assertEqual(self.client.post("/api/test/privileged", json={}).status_code, 401)
        self.login()
        csrf = self.client.get("/api/admin/session").json["csrf_token"]
        self.assertEqual(self.client.post("/api/test/privileged", json={}).status_code, 403)
        self.assertEqual(self.client.post("/api/test/privileged", json={}, headers={admin_auth.CSRF_HEADER: csrf}).json,
                         {"done": True})
        self.clock[0] += admin_auth.REAUTH_SECONDS + 1
        stale = self.client.post("/api/test/privileged", json={}, headers={admin_auth.CSRF_HEADER: csrf})
        self.assertEqual((stale.status_code, stale.json["error"]["code"]), (403, "reauthenticate"))
        again = self.client.post("/api/admin/reauthenticate", json={"password": PASSWORD}, headers={admin_auth.CSRF_HEADER: csrf})
        self.assertEqual(again.status_code, 200)
        self.assertEqual(self.client.post("/api/test/privileged", json={}, headers={admin_auth.CSRF_HEADER: csrf}).status_code, 200)

    def test_password_never_reaches_logs_or_frontend_events(self):
        logger = logging.getLogger()
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        logger.addHandler(handler)
        previous = logger.level
        logger.setLevel(logging.DEBUG)
        try:
            self.login()
            self.login("wrong-" + PASSWORD)
        finally:
            logger.removeHandler(handler)
            logger.setLevel(previous)
        self.assertNotIn(PASSWORD, stream.getvalue())
        self.assertEqual(self.client.get("/api/status/history").json["recent_events"], [])

    def test_unconfigured_installation(self):
        server = RussoundHTTPServer(None, None, admin=AdminAuth(self.root / "absent", None))
        try:
            response = server.app.test_client().post("/api/admin/login", json={"password": PASSWORD})
            self.assertEqual(response.status_code, 503)
        finally:
            server.server_close()


class HttpsOnlyLoginTests(Fixture):
    """Behind the HTTPS proxy (RUSSOUND_REQUIRE_HTTPS_LOGIN with one trusted proxy)."""

    HTTPS = {"X-Forwarded-Proto": "https", "X-Forwarded-For": "192.168.1.20"}

    def setUp(self):
        super().setUp()
        self.server = RussoundHTTPServer(None, None, admin=self.auth(), trusted_proxy_count=1,
                                         require_https_login=True)
        self.addCleanup(self.server.server_close)
        self.client = self.server.app.test_client()

    def test_plain_http_login_is_refused_before_the_password_is_checked(self):
        for _ in range(admin_auth.MAX_FAILURES + 1):
            response = self.client.post("/api/admin/login", json={"password": "wrong"})
            self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json["error"]["code"], "https_required")
        self.assertEqual(response.json["error"]["https_url"], "https://localhost/")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertFalse(any(cookie.startswith(admin_auth.COOKIE_NAME + "=")
                             for cookie in response.headers.getlist("Set-Cookie")))
        self.assertEqual(self.auth().locked_for(), 0, "refused requests are not failed attempts")
        right = self.client.post("/api/admin/login", json={"password": PASSWORD})
        self.assertEqual(right.status_code, 403, "not even the right password over plain HTTP")
        self.assertFalse(self.audit_file.exists() and "login_failed" in self.audit_file.read_text())

    def test_the_first_password_follows_the_same_rule(self):
        self.password_file.unlink()  # a new installation
        override = self.root / admin_auth.OVERRIDE_FILE_NAME
        server = RussoundHTTPServer(None, None, trusted_proxy_count=1, require_https_login=True,
                                    admin=AdminAuth(self.password_file, override_file=override))
        self.addCleanup(server.server_close)
        client = server.app.test_client()
        plain = client.post("/api/admin/initial-password", json={"password": "a brand new passphrase"})
        self.assertEqual((plain.status_code, plain.json["error"]["code"]), (403, "https_required"))
        self.assertFalse(override.exists())
        secure = client.post("/api/admin/initial-password", json={"password": "a brand new passphrase"},
                             headers=self.HTTPS)
        self.assertEqual(secure.status_code, 200)
        self.assertIn("Secure", secure.headers["Set-Cookie"])

    def test_https_login_sets_a_secure_cookie(self):
        response = self.client.post("/api/admin/login", json={"password": PASSWORD}, headers=self.HTTPS)
        self.assertEqual(response.status_code, 200)
        cookies = response.headers.getlist("Set-Cookie")
        admin = [cookie for cookie in cookies if cookie.startswith(admin_auth.COOKIE_NAME + "=")]
        self.assertEqual(len(admin), 1)
        for attribute in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/api/"):
            self.assertIn(attribute, admin[0])
        self.assertTrue(response.json["authenticated"])

    def test_reauthentication_follows_the_same_rule(self):
        self.client.post("/api/admin/login", json={"password": PASSWORD}, headers=self.HTTPS)
        csrf = self.client.get("/api/admin/session", headers=self.HTTPS).json["csrf_token"]
        plain = self.client.post("/api/admin/reauthenticate", json={"password": PASSWORD},
                                 headers={admin_auth.CSRF_HEADER: csrf})
        self.assertEqual((plain.status_code, plain.json["error"]["code"]), (403, "https_required"))
        secure = self.client.post("/api/admin/reauthenticate", json={"password": PASSWORD},
                                  headers={**self.HTTPS, admin_auth.CSRF_HEADER: csrf})
        self.assertEqual(secure.status_code, 200)

    def test_session_reports_the_transport(self):
        plain = self.client.get("/api/admin/session").json
        self.assertEqual((plain["secure"], plain["https_required"], plain["https_url"]),
                         (False, True, "https://localhost/"))
        self.assertTrue(self.client.get("/api/admin/session", headers=self.HTTPS).json["secure"])

    def test_without_the_setting_plain_http_login_still_works(self):
        server = RussoundHTTPServer(None, None, admin=self.auth())
        self.addCleanup(server.server_close)
        client = server.app.test_client()
        session = client.get("/api/admin/session").json
        self.assertEqual((session["secure"], session["https_required"], session["https_url"]), (False, False, None))
        self.assertEqual(client.post("/api/admin/login", json={"password": PASSWORD}).status_code, 200)


class PasswordChangeTests(Fixture):
    """Changing the password on the page writes the override file next to the state."""

    NEW = "a brand new passphrase"

    def setUp(self):
        super().setUp()
        self.override = self.root / "data" / admin_auth.OVERRIDE_FILE_NAME
        self.override.parent.mkdir()
        self.password_file.chmod(0o400)  # the deployment's file stays read-only

    def auth(self):
        return AdminAuth(self.password_file, self.lockout_file, clock=lambda: self.clock[0],
                         audit_file=self.audit_file, override_file=self.override)

    def test_the_change_keeps_this_session_ends_the_others_and_wins_over_the_secrets_file(self):
        auth = self.auth()
        _, mine, _ = auth.login(PASSWORD, "a")
        _, other, _ = auth.login(PASSWORD, "b")
        self.assertEqual(auth.change_password(mine, PASSWORD, self.NEW, "a"), ("ok", 0))
        self.assertTrue(verify_password(self.NEW, self.override.read_text().strip()))
        self.assertEqual(self.override.stat().st_mode & 0o777, 0o600)
        self.assertTrue(verify_password(PASSWORD, self.password_file.read_text().strip()), "secrets file untouched")
        self.assertIsNotNone(auth.session(mine), "this session continues with the new password")
        self.assertIsNone(auth.session(other), "every other session ends")
        self.assertEqual(auth.login(PASSWORD, "c")[0], "invalid", "the old password no longer works")
        self.assertEqual(auth.login(self.NEW, "c")[0], "ok")
        self.assertIn("password_changed", self.audit_file.read_text())
        self.assertNotIn(self.NEW, self.audit_file.read_text())

    def test_wrong_current_password_counts_towards_the_lockout_and_rules_apply(self):
        auth = self.auth()
        _, mine, _ = auth.login(PASSWORD, "a")
        self.assertEqual(auth.change_password(mine, PASSWORD, "short", "a"), ("weak", 0))
        self.assertEqual(auth.change_password(mine, PASSWORD, "x" * 257, "a"), ("weak", 0))
        for _ in range(admin_auth.MAX_FAILURES - 1):
            self.assertEqual(auth.change_password(mine, "wrong", self.NEW, "a")[0], "invalid")
        self.assertEqual(auth.change_password(mine, "wrong", self.NEW, "a")[0], "locked")
        self.assertFalse(self.override.exists(), "nothing written on any failure")
        self.assertEqual(auth.change_password(None, PASSWORD, self.NEW, "a")[0], "unauthenticated")
        self.assertEqual(AdminAuth(self.password_file).change_password(mine, PASSWORD, self.NEW, "a")[0],
                         "unauthenticated")

    def test_a_short_password_needs_the_accepted_risk(self):
        auth = self.auth()
        _, mine, _ = auth.login(PASSWORD, "a")
        self.assertEqual(auth.change_password(mine, PASSWORD, "4711", "a"), ("weak", 0), "not without accepting the risk")
        self.assertEqual(auth.change_password(mine, PASSWORD, "471", "a", allow_short=True), ("weak", 0),
                         "never below four characters")
        self.assertFalse(self.override.exists())
        self.assertEqual(auth.change_password(mine, PASSWORD, "4711", "a", allow_short=True), ("ok", 0))
        self.assertEqual(auth.login("4711", "b")[0], "ok")
        self.assertIn("password_changed_short", self.audit_file.read_text(), "a short password is audited as such")

    def test_without_a_writable_location_the_page_cannot_change_it(self):
        auth = AdminAuth(self.password_file, self.lockout_file, clock=lambda: self.clock[0])
        _, mine, _ = auth.login(PASSWORD, "a")
        self.assertFalse(auth.changeable())
        self.assertEqual(auth.change_password(mine, PASSWORD, self.NEW, "a"), ("not_changeable", 0))

    def test_a_reset_on_the_host_writes_the_same_file_and_wins(self):
        auth = self.auth()
        _, mine, _ = auth.login(PASSWORD, "a")
        with patch("getpass.getpass", side_effect=[self.NEW, self.NEW]), patch("sys.stderr", io.StringIO()):
            admin_auth.main(["set", "--file", str(self.override)])
        self.assertIsNone(auth.session(mine), "a reset ends every session")
        self.assertEqual(auth.login(self.NEW, "a")[0], "ok")

    def test_endpoint(self):
        server = RussoundHTTPServer(None, None, admin=self.auth())
        self.addCleanup(server.server_close)
        client = server.app.test_client()
        self.assertEqual(client.post("/api/admin/password", json={}).status_code, 401)
        client.post("/api/admin/login", json={"password": PASSWORD})
        session = client.get("/api/admin/session").json
        self.assertTrue(session["password_changeable"])
        headers = {admin_auth.CSRF_HEADER: session["csrf_token"]}
        self.assertEqual(client.post("/api/admin/password", json={"current_password": PASSWORD,
                                                                   "new_password": self.NEW}).status_code, 403)
        wrong = client.post("/api/admin/password", json={"current_password": "nope", "new_password": self.NEW},
                            headers=headers)
        self.assertEqual((wrong.status_code, wrong.json["error"]["code"]), (403, "invalid"))
        weak = client.post("/api/admin/password", json={"current_password": PASSWORD, "new_password": "short"},
                           headers=headers)
        self.assertEqual((weak.status_code, weak.json["error"]["code"]), (400, "weak"))
        short = client.post("/api/admin/password", json={"current_password": PASSWORD, "new_password": "4711"},
                            headers=headers)
        self.assertEqual((short.status_code, short.json["error"]["code"]), (400, "weak"))
        self.assertIn("accepting the risk", short.json["error"]["message"])
        accepted = client.post("/api/admin/password", headers=headers, json={
            "current_password": PASSWORD, "new_password": "4711", "allow_short": "yes"})
        self.assertEqual(accepted.status_code, 400, "only a literal true accepts the risk")
        done = client.post("/api/admin/password", json={"current_password": PASSWORD, "new_password": self.NEW},
                           headers=headers)
        self.assertEqual(done.status_code, 200)
        self.assertTrue(done.json["authenticated"], "still signed in afterwards")
        self.assertEqual(done.headers["Cache-Control"], "no-store")


class InitialPasswordTests(Fixture):
    """The guided setup sets the first password: once, only while none exists (decided 2026-11-29)."""

    NEW = "a brand new passphrase"

    def setUp(self):
        super().setUp()
        self.password_file.unlink()  # a new installation: no password anywhere
        self.override = self.root / "data" / admin_auth.OVERRIDE_FILE_NAME
        self.override.parent.mkdir()

    def auth(self):
        return AdminAuth(self.password_file, self.lockout_file, clock=lambda: self.clock[0],
                         audit_file=self.audit_file, override_file=self.override)

    def test_sets_once_signs_in_and_never_replaces_a_password(self):
        auth = self.auth()
        self.assertFalse(auth.configured())
        self.assertEqual(auth.set_initial_password("short", "a"), ("weak", None))
        self.assertEqual(auth.set_initial_password("4711", "a"), ("weak", None))
        result, session = auth.set_initial_password(self.NEW, "a")
        self.assertEqual(result, "ok")
        self.assertTrue(auth.configured())
        self.assertEqual(oct(self.override.stat().st_mode & 0o777), "0o600")
        self.assertTrue(auth.describe(session)["authenticated"], "signed in as after a login")
        self.assertEqual(auth.set_initial_password("another passphrase", "b"), ("configured", None))
        self.assertEqual(auth.login(self.NEW, "a")[0], "ok")
        self.assertIn("initial_password_set", self.audit_file.read_text())
        self.assertNotIn(self.NEW, self.audit_file.read_text())

    def test_a_deployment_password_or_a_missing_override_location_refuses(self):
        self.password_file.write_text(hash_password(PASSWORD, **FAST) + "\n")
        self.assertEqual(self.auth().set_initial_password(self.NEW, "a"), ("configured", None))
        self.password_file.unlink()
        self.assertEqual(AdminAuth(self.password_file).set_initial_password(self.NEW, "a"), ("not_changeable", None))
        self.assertEqual(self.auth().set_initial_password("4711", "a", allow_short=True)[0], "ok")

    def test_endpoint_sets_the_cookie_and_refuses_afterwards(self):
        server = RussoundHTTPServer(None, None, admin=self.auth())
        self.addCleanup(server.server_close)
        client = server.app.test_client()
        weak = client.post("/api/admin/initial-password", json={"password": "short"})
        self.assertEqual((weak.status_code, weak.json["error"]["code"]), (400, "weak"))
        done = client.post("/api/admin/initial-password", json={"password": self.NEW})
        self.assertEqual(done.status_code, 200)
        self.assertTrue(done.json["authenticated"])
        self.assertIn("HttpOnly", done.headers["Set-Cookie"])
        self.assertTrue(client.get("/api/admin/session").json["authenticated"])
        again = client.post("/api/admin/initial-password", json={"password": "another passphrase"})
        self.assertEqual((again.status_code, again.json["error"]["code"]), (409, "configured"))
        self.assertEqual(client.get("/setup").status_code, 200)


class ProtectedConfigTests(Fixture):
    """Saving the configuration needs the administrator, once a password exists."""

    def test_config_saves_need_the_session_and_its_token(self):
        server = RussoundHTTPServer(None, None, admin=self.auth())
        self.addCleanup(server.server_close)
        client = server.app.test_client()
        guest = client.post("/api/config", json={}, headers={"X-Config-Revision": "x"})
        self.assertEqual((guest.status_code, guest.json["error"]["code"]), (401, "unauthenticated"))
        client.post("/api/admin/login", json={"password": PASSWORD})
        no_token = client.post("/api/config", json={}, headers={"X-Config-Revision": "x"})
        self.assertEqual((no_token.status_code, no_token.json["error"]["code"]), (403, "csrf"))
        csrf = client.get("/api/admin/session").json["csrf_token"]
        passed = client.post("/api/config", json={}, headers={admin_auth.CSRF_HEADER: csrf})
        self.assertEqual(passed.status_code, 428, "past the administrator check, at the revision check")
        self.assertTrue(client.get("/api/config").status_code == 200, "reading stays open")

    def test_without_an_administrator_password_the_first_setup_stays_possible(self):
        server = RussoundHTTPServer(None, None, admin=AdminAuth(self.root / "missing.scrypt"))
        self.addCleanup(server.server_close)
        response = server.app.test_client().post("/api/config", json={})
        self.assertEqual(response.status_code, 428, "no login exists, so the save reaches the revision check")


class WaitressProxyHeaderTests(Fixture):
    """Through a real Waitress server, which the Flask test client skips."""

    def session_over_waitress(self, server, headers):
        import http.client
        import threading
        from waitress import create_server

        wsgi = create_server(server.app, host="127.0.0.1", port=0, threads=2, **server._waitress_proxy_options())
        def serve():
            try:
                wsgi.run()
            except OSError:
                pass  # the socket closes under the event loop when the test stops the server

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", wsgi.effective_port, timeout=5)
            connection.request("GET", "/api/admin/session", headers={"Host": "musicpi.local", **headers})
            return json.loads(connection.getresponse().read())
        finally:
            wsgi.close()
            thread.join(1)

    def test_the_trusted_proxy_headers_reach_the_app(self):
        server = RussoundHTTPServer(None, None, admin=self.auth(), trusted_proxy_count=1, require_https_login=True)
        self.addCleanup(server.server_close)
        session = self.session_over_waitress(server, {"X-Forwarded-Proto": "https", "X-Forwarded-For": "192.168.1.20"})
        self.assertTrue(session["secure"], "Waitress must not strip X-Forwarded-Proto behind the trusted proxy")
        self.assertFalse(self.session_over_waitress(server, {})["secure"])

    def test_without_a_trusted_proxy_forwarded_headers_are_ignored(self):
        server = RussoundHTTPServer(None, None, admin=self.auth())
        self.addCleanup(server.server_close)
        self.assertFalse(self.session_over_waitress(server, {"X-Forwarded-Proto": "https"})["secure"])


class WebTlsStatusTests(Fixture):
    def server(self, path):
        server = RussoundHTTPServer(None, None, admin=self.auth(), web_tls_status_file=path)
        self.addCleanup(server.server_close)
        return server

    def test_certificate_facts_from_the_published_status_file(self):
        self.assertIsNone(self.server(None)._web_tls_status())
        self.assertIsNone(self.server(self.root / "missing.json")._web_tls_status(), "no HTTPS, no row")
        status = self.root / "status.json"
        status.write_text(json.dumps({"server_not_after": "2099-01-01T00:00:00Z"}))
        facts = self.server(status)._web_tls_status()
        self.assertEqual((facts["status"], facts["expires_at"]), ("ok", "2099-01-01T00:00:00Z"))
        self.assertGreater(facts["days_left"], 365)
        for broken in ("not json", json.dumps({"server_not_after": "soon"}), json.dumps([])):
            status.write_text(broken)
            self.assertEqual(self.server(status)._web_tls_status(), {"status": "unavailable"})

    def test_https_only_login_needs_a_trusted_proxy(self):
        environment = {"RUSSOUND_REQUIRE_HTTPS_LOGIN": "true", "RUSSOUND_TRUSTED_PROXY_COUNT": "0"}
        with patch.dict(os.environ, environment), patch("sys.argv", ["russound_server"]), \
                patch("sys.stderr", io.StringIO()) as stderr, self.assertRaises(SystemExit):
            russound_server.main()
        self.assertIn("RUSSOUND_TRUSTED_PROXY_COUNT", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
