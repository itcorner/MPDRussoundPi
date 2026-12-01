"""Installer A6d: the guided update's web endpoints, end to end against the real updater socket server."""

from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest

from test_admin_auth import FAST, PASSWORD
from test_deployment_updater import FakeTransaction, SPEC, candidate, INSTALLED
from tool import tooling_update
from tool.deployment_updater import Updater, UpdaterServer
from web import admin_auth
from web.admin_auth import AdminAuth, hash_password
from web.russound_server import RussoundHTTPServer
from web.updater_client import UpdaterClient, sanitize_capabilities, sanitize_status

A, B = "a" * 40, "b" * 40


class Source:
    target_commit = staticmethod(lambda channel, version: B)
    installed_tooling = staticmethod(lambda: A)
    installed_audio = staticmethod(lambda status: A)
    compare = staticmethod(lambda installed, target, **kwargs: {
        "tooling": {"state": "changed", "installed": A, "target": B, "changed": True, "changed_paths": ["tool"],
                    "installed_version": None, "target_version": None, "moves": True, "own_files_changed": True},
        "audio": {"state": "unchanged", "installed": A, "target": B, "changed": False, "changed_paths": [],
                  "installed_version": None, "target_version": None}})


class Tooling:
    TOOLS = Path("/opt/mpdrussoundpi-deploy")
    ToolingError = tooling_update.ToolingError
    plan = staticmethod(tooling_update.plan)
    revision = staticmethod(lambda path: A)
    retained = staticmethod(lambda active: None)

    class Steps:
        def __init__(self, workdir, report):
            pass

        def upgrade(self, installed, target):
            return {"from": installed, "to": target}


class GuidedWebTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        # Runs before the directory goes: a review a test started waits for approval in the
        # updater's thread and writes its record here (seen as a flaky "Directory not empty").
        self.addCleanup(self.settle)
        self.root = Path(directory.name).resolve()
        (self.root / "evidence").mkdir(mode=0o700)
        password = self.root / "admin.scrypt"
        password.write_text(hash_password(PASSWORD, **FAST) + "\n")
        self.clock = [1_800_000_000.0]
        self.auth = AdminAuth(password, None, clock=lambda: self.clock[0])
        self.restarts = []
        self.updater = Updater(SPEC, self.root / "evidence", self.root / "state.json",
                               changelog=lambda installed, target: {"entries": [{"number": 7, "title": f"{installed[:1]}..{target[:1]}"}], "more": 0},
                               resolve=lambda gateway, platform, channel="dev": candidate(),
                               committed=lambda: candidate(INSTALLED), transaction=FakeTransaction(),
                               parts_source=Source, tooling=Tooling, restart_self=self.restarts.append,
                               target=lambda: {"deployments": {}, "blocked": False, "reservation": None})
        short = tempfile.mkdtemp(prefix="upd", dir="/tmp")
        self.addCleanup(shutil.rmtree, short, True)
        socket_path = Path(short) / "u.sock"
        server = UpdaterServer(socket_path, self.updater, None)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.web = RussoundHTTPServer(None, None, admin=self.auth, updater=UpdaterClient(socket_path))
        self.addCleanup(self.web.server_close)
        self.client = self.web.app.test_client()

    def settle(self):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status = self.updater.status()
            if status.get("phase") in ("awaiting_approval", "restore_awaiting_approval"):
                self.updater.cancel(status.get("operation"))
            elif not status.get("busy"):
                return
            time.sleep(0.05)
        self.fail("the updater did not settle")

    def login(self):
        self.assertEqual(self.client.post("/api/admin/login", json={"password": PASSWORD}).status_code, 200)
        return {admin_auth.CSRF_HEADER: self.client.get("/api/admin/session").json["csrf_token"]}

    def admin_status(self, until=lambda body: True):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            body = self.client.get("/api/admin/update").json
            if until(body):
                return body
            time.sleep(0.02)
        self.fail("the expected state never came")

    def test_parts_check_tooling_review_approve_and_restart(self):
        headers = self.login()
        body = self.admin_status()
        self.assertEqual(body["capabilities"], {"steps": ["tooling", "images"], "parts": True})
        self.assertEqual(body["parts"], {"state": "unchecked"})
        self.assertEqual(self.client.post("/api/admin/update/parts-check", json={}, headers=headers).status_code, 202)
        body = self.admin_status(lambda value: value["parts"]["state"] == "checked")
        tooling = body["parts"]["parts"]["tooling"]
        self.assertEqual((tooling["moves"], tooling["changed_paths"], body["parts"]["target"]["commit"]),
                         (True, ["tool"], B))
        started = self.client.post("/api/admin/update/tooling-review", json={}, headers=headers)
        self.assertEqual(started.status_code, 202)
        body = self.admin_status(lambda value: value["phase"] == "awaiting_approval")
        review = body["review"]
        self.assertEqual((review["part"], review["from"], review["to"], review["own_files_changed"]),
                         ("tooling", A, B, True))
        self.assertIn("keep running", review["interruption"])
        self.assertEqual(body["kind"], "tooling")
        self.assertEqual(review["changes"], {"available": True, "entries": [{"number": 7, "title": "a..b"}], "more": 0},
                         "the pull requests between the installed and the new tooling")
        approved = self.client.post("/api/admin/update/approve", json={"operation": review["operation"],
                                                                     "digest": review["digest"]}, headers=headers)
        self.assertEqual(approved.status_code, 202)
        self.admin_status(lambda value: value["phase"] == "succeeded")
        self.assertEqual(self.restarts, [review["operation"]])

    def test_check_now_also_compares_the_parts_for_everyone(self):
        from unittest.mock import patch
        with patch.object(self.web._updates, "request_check", return_value=(True, 0)):
            response = self.client.post("/api/status/updates/check", json={})  # a guest: no session
        self.assertEqual(response.status_code, 202)
        body = self.admin_status_public(lambda value: value["parts"]["state"] == "checked")
        self.assertEqual(body["parts"]["parts"]["tooling"]["moves"], True)

    def admin_status_public(self, until):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            body = self.client.get("/api/status/update-operation").json
            if until(body):
                return body
            time.sleep(0.02)
        self.fail("the expected state never came")

    def test_restores_ask_for_the_password_again(self):
        headers = self.login()
        self.clock[0] += admin_auth.REAUTH_SECONDS + 1
        for path in ("/api/admin/update/tooling-restore", "/api/admin/update/audio-restore"):
            response = self.client.post(path, json={"operation": "x"}, headers=headers)
            self.assertEqual((response.status_code, response.json["error"]["code"]), (403, "reauthenticate"), path)
        review = self.client.post("/api/admin/update/tooling-review", json={}, headers=headers)
        self.assertEqual(review.status_code, 202, "starting a review does not ask again")
        self.assertEqual(self.client.post("/api/admin/update/audio-review", json={}, headers=headers).status_code, 409,
                         "no audio specification on this Pi")


class SanitizeTests(unittest.TestCase):
    def test_parts_and_part_reviews_keep_only_documented_fields(self):
        value = sanitize_status({
            "phase": "awaiting_approval", "kind": "audio", "parts": {
                "state": "checked", "channel": "stable", "target": {"commit": B, "version": "1.0.1"}, "secret": 1,
                "parts": {"tooling": {"state": "unchanged", "installed": A, "target": B, "changed_paths": ["x"] * 20,
                                      "moves": "yes"},
                          "images": {"state": "changed"}}},
            "tooling": {"installed": A, "restore_to": "not a commit"},
            "review": {"operation": "op", "digest": "sha256:d", "expires_in_seconds": 9, "summary": {
                "action": "update", "part": "audio", "components": ["mpd"] * 20, "outputs": ["o"], "kept": "k",
                "interruption": "i", "backup": "b", "evil": "<script>"}}}, include_review=True)
        self.assertEqual(value["kind"], "audio")
        self.assertEqual(set(value["parts"]["parts"]), {"tooling"}, "unknown parts are dropped")
        ahead = sanitize_status({"phase": "idle", "parts": {"state": "checked", "channel": "stable", "target": {"commit": B},
                                                           "parts": {"tooling": {"state": "ahead", "installed": A, "target": B}}}}, include_review=False)
        self.assertEqual(ahead["parts"]["parts"]["tooling"]["state"], "ahead", "an installed part newer than the target")
        newer = sanitize_status({"phase": "idle", "parts": {"state": "checked", "channel": "stable", "target": {"commit": B},
                                                           "parts": {"tooling": {"state": "sideways", "installed": A, "target": B,
                                                                                 "moves": True}}}}, include_review=False)
        tooling = newer["parts"]["parts"]["tooling"]
        self.assertEqual((tooling["state"], tooling["moves"]), ("unknown", False),
                         "a state from a newer updater is shown as unknown, never hidden and never offered")
        self.assertEqual(len(value["parts"]["parts"]["tooling"]["changed_paths"]), 10)
        self.assertIs(value["parts"]["parts"]["tooling"]["moves"], False, "only true counts")
        self.assertEqual(value["tooling"], {"installed": A, "restore_to": None})
        self.assertEqual((value["review"]["part"], len(value["review"]["components"]), value["review"]["kept"]),
                         ("audio", 12, "k"))
        self.assertNotIn("evil", value["review"])
        self.assertIsNone(value["review"]["changes"], "no list from an older updater")
        changes = sanitize_status({"phase": "awaiting_approval", "review": {"summary": {"changes": {
            "available": True, "more": 99999, "entries": [{"number": 5, "title": "x" * 300 + "\n"}, {"number": True},
                                                          {"number": -1}, {"title": "no number"}] + [{"number": 1}] * 40}}}},
            include_review=True)["review"]["changes"]
        self.assertEqual((len(changes["entries"]), changes["entries"][0], changes["more"]),
                         (27, {"number": 5, "title": "x" * 120}, 0), "bounded; bad numbers dropped")
        failed = sanitize_status({"phase": "awaiting_approval", "review": {"summary": {"changes": {
            "available": "yes", "entries": [{"number": 1}]}}}}, include_review=True)["review"]["changes"]
        self.assertEqual(failed, {"available": False, "entries": [], "more": 0})
        self.assertEqual(sanitize_status({"phase": "idle"}, include_review=False)["parts"], {"state": "unchecked"})

    def test_capabilities_fall_back_to_images(self):
        self.assertEqual(sanitize_capabilities(None), {"steps": ["images"], "parts": False})
        self.assertEqual(sanitize_capabilities({"steps": ["audio", "bogus", "tooling", "images"], "parts": True}),
                         {"steps": ["tooling", "audio", "images"], "parts": True})


if __name__ == "__main__":
    unittest.main()
