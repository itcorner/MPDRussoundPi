"""Backup and restore through the web API (docs/plans/general_open_backup-and-restore.md)."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
import zipfile

from test_admin_auth import FAST, PASSWORD
from test_deployment_updater import FakeTransaction, SPEC, candidate, INSTALLED
from tool.deployment_updater import Updater, UpdaterServer
from web import admin_auth, installation_backup
from web.admin_auth import AdminAuth, hash_password
from web.russound_server import RussoundHTTPServer
from web.updater_client import UpdaterClient

CONFIG = {
    "notes": "kept with the backup",
    "backend": {"host": "gateway", "port": 6666},
    "controllers": [{"id": 1, "zone_count": 6}],
    "zones": [{"name": "Living Room", "controller": 1, "zone": 1, "keypad_id": 1, "visible": True},
              {"name": "Kitchen", "controller": 1, "zone": 2, "keypad_id": 1, "visible": True}],
    "inputs": [{"id": 1, "name": "Radio"}],
    "shortcuts": [],
}
OTHER_PI = "fedcba9876543210fedcba9876543210"


def save_payload(editor):
    """What the editor's save bar sends for the configuration it shows."""
    config = editor["config"]
    return {"backend": config["backend"], "controllers": config["controllers"], "zone_slots": editor["zone_slots"],
            "source_slots": editor["source_slots"], "shortcuts": config.get("shortcuts", [])}


class BackupRestoreWebTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        for name in ("evidence", "config", "data", "updater"):
            (self.root / name).mkdir(mode=0o700)
        self.config_path = self.root / "config/russound_config.json"
        self.config_path.write_text(json.dumps(CONFIG))
        password = self.root / "admin.scrypt"
        password.write_text(hash_password(PASSWORD, **FAST) + "\n")
        self.clock = [1_800_000_000.0]
        self.auth = AdminAuth(password, None, clock=lambda: self.clock[0])
        self.updater = Updater(SPEC, self.root / "evidence", self.root / "updater/state.json",
                               changelog=lambda *commits: {"entries": [], "more": 0},
                               resolve=lambda gateway, platform, channel="dev": candidate(),
                               committed=lambda: candidate(INSTALLED), transaction=FakeTransaction())
        short = tempfile.mkdtemp(prefix="bak", dir="/tmp")
        self.addCleanup(shutil.rmtree, short, True)
        socket_path = Path(short) / "u.sock"
        server = UpdaterServer(socket_path, self.updater, None)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.web = RussoundHTTPServer(self.config_path, self.root / "data/russound_state.json", admin=self.auth,
                                      updater=UpdaterClient(socket_path))
        self.addCleanup(self.web.server_close)
        self.client = self.web.app.test_client()

    def login(self, client=None):
        client = client or self.client
        self.assertEqual(client.post("/api/admin/login", json={"password": PASSWORD}).status_code, 200)
        return {admin_auth.CSRF_HEADER: client.get("/api/admin/session").json["csrf_token"]}

    def download(self, headers):
        response = self.client.get("/api/admin/backup", headers=headers)
        if response.status_code != 200:
            self.fail(response.get_data(as_text=True))
        return response

    def check(self, data, headers, client=None):
        return (client or self.client).post("/api/admin/backup/check", headers=headers,
                                            json={"file": base64.b64encode(data).decode()})

    def restore(self, checked, headers, identity=None, client=None):
        client = client or self.client
        revision = client.get("/api/config").json["configuration"]["revision"]
        extra = {"X-Config-Revision": revision, "X-Restore-Token": checked["token"]}
        if identity:
            extra["X-Restore-Identity"] = identity
        return client.post("/api/config", headers={**headers, **extra}, json=save_payload(checked["editor"]))

    def change_config(self):
        changed = json.loads(self.config_path.read_text())
        changed["zones"] = changed["zones"][:1]
        changed["zones"][0]["name"] = "Lounge"
        self.config_path.write_text(json.dumps(changed))

    def test_download_needs_the_administrator_and_holds_the_installation(self):
        self.assertEqual(self.client.get("/api/admin/backup").status_code, 401)
        headers = self.login()
        response = self.download(headers)
        self.assertIn('filename="musicpi-', response.headers["Content-Disposition"])
        self.assertIn(".musicpi-backup", response.headers["Content-Disposition"])
        backup = installation_backup.read(response.data)
        self.assertEqual([zone["name"] for zone in backup.config["zones"]], ["Living Room", "Kitchen"])
        self.assertEqual(backup.installation_id, self.updater.installation_id())
        self.assertEqual(backup.channel, self.updater.channel())
        with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
            self.assertNotIn("scrypt", b"".join(archive.read(name) for name in archive.namelist()).decode())

    def test_the_status_says_when_the_configuration_changed_since_the_last_download(self):
        headers = self.login()
        self.assertTrue(self.client.get("/api/admin/backup/status", headers=headers).json["changed_since_download"])
        self.download(headers)
        status = self.client.get("/api/admin/backup/status", headers=headers).json
        self.assertFalse(status["changed_since_download"])
        self.assertIsNotNone(status["last_download_at"])
        self.assertIsNone(status["safety_copy"])
        self.change_config()
        self.assertTrue(self.client.get("/api/admin/backup/status", headers=headers).json["changed_since_download"])

    def test_restore_on_an_installed_pi_keeps_a_safety_copy_that_undoes_it(self):
        headers = self.login()
        original = self.download(headers).data
        self.change_config()
        checked = self.check(original, headers)
        self.assertEqual(checked.status_code, 200, checked.get_data(as_text=True))
        body = checked.json
        self.assertEqual(body["summary"]["rooms"], ["Living Room", "Kitchen"])
        self.assertIn("2 rooms instead of 1", body["changes"])
        self.assertFalse(body["identity"]["differs"], "a backup of this Pi asks nothing")
        enabled = [slot["name"] for slot in body["editor"]["zone_slots"] if slot["enabled"]]
        self.assertEqual(enabled, ["Living Room", "Kitchen"], "the editor shows the backup")
        saved = self.restore(body, headers)
        self.assertEqual(saved.status_code, 200, saved.get_data(as_text=True))
        self.assertTrue(saved.json["restore"]["safety_copy"])
        restored = json.loads(self.config_path.read_text())
        self.assertEqual([zone["name"] for zone in restored["zones"]], ["Living Room", "Kitchen"])
        self.assertEqual(restored["notes"], "kept with the backup", "fields the editor does not show come back too")

        status = self.client.get("/api/admin/backup/status", headers=headers).json
        self.assertTrue(status["safety_copy"]["valid"])
        undo = self.client.post("/api/admin/backup/safety-copy/check", headers=headers, json={})
        self.assertEqual(undo.json["summary"]["rooms"], ["Lounge"])
        self.assertEqual(self.restore(undo.json, headers).status_code, 200)
        self.assertEqual([zone["name"] for zone in json.loads(self.config_path.read_text())["zones"]], ["Lounge"])
        # The undo kept its own safety copy: undoing it again brings the backup back.
        again = self.client.post("/api/admin/backup/safety-copy/check", headers=headers, json={}).json
        self.assertEqual(again["summary"]["rooms"], ["Living Room", "Kitchen"])

    def test_the_check_says_the_same_only_when_the_whole_configuration_is_the_same(self):
        headers = self.login()
        data = self.download(headers).data
        same = self.check(data, headers).json
        self.assertEqual((same["identical"], same["changes"]), (True, ["The same configuration as now"]))
        hidden = json.loads(self.config_path.read_text())
        hidden["zones"][1]["visible"] = False  # same rooms and names, but one hidden on the Rooms page
        self.config_path.write_text(json.dumps(hidden))
        other = self.check(data, headers).json
        self.assertFalse(other["identical"])
        self.assertIn("Other settings differ", other["changes"][0])

    def test_a_restore_on_an_installed_pi_asks_for_the_password_again(self):
        headers = self.login()
        original = self.download(headers).data
        self.change_config()
        before = self.config_path.read_text()
        checked = self.check(original, headers).json
        self.clock[0] += admin_auth.REAUTH_SECONDS + 1
        stale = self.restore(checked, headers)
        self.assertEqual((stale.status_code, stale.json["error"]["code"]), (403, "reauthenticate"))
        self.assertEqual(self.config_path.read_text(), before)
        self.assertIsNone(self.client.get("/api/admin/backup/status", headers=headers).json["safety_copy"])

    def test_the_identity_question_decides_whether_the_pi_takes_the_backups_id(self):
        headers = self.login()
        own = self.updater.installation_id()
        data = installation_backup.build(config=CONFIG, stations={"agents": []}, channel="stable",
                                         installation_id=OTHER_PI, name="oldpi", software_version=None)
        checked = self.check(data, headers).json
        self.assertEqual(checked["identity"], {"backup": OTHER_PI, "current": own, "differs": True})
        unanswered = self.restore(checked, headers)
        self.assertEqual(unanswered.status_code, 400)
        kept = self.restore(checked, headers, identity="keep")
        self.assertEqual(kept.status_code, 200, kept.get_data(as_text=True))
        self.assertEqual(self.updater.installation_id(), own)
        self.assertEqual(kept.json["restore"]["channel"], "stable")
        self.assertEqual(self.updater.channel(), "stable")

        checked = self.check(data, headers).json
        replaced = self.restore(checked, headers, identity="backup")
        self.assertEqual(replaced.json["restore"]["installation_id"], "replaced")
        self.assertEqual(self.updater.installation_id(), OTHER_PI)
        self.assertEqual(self.client.get("/api/rooms").json["installation_id"], OTHER_PI)

    def test_a_damaged_file_is_refused_and_nothing_is_kept(self):
        headers = self.login()
        data = bytearray(self.download(headers).data)
        data[len(data) // 2] ^= 0xFF
        refused = self.check(bytes(data), headers)
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json["error"]["code"], "invalid_backup")
        self.assertEqual(self.check(b"not a backup", headers).status_code, 400)
        bad = self.client.post("/api/admin/backup/check", headers=headers, json={"file": "%%%"})
        self.assertEqual(bad.status_code, 400)

    def test_a_checked_backup_belongs_to_the_session_that_checked_it(self):
        headers = self.login()
        checked = self.check(self.download(headers).data, headers).json
        other = self.web.app.test_client()
        other_headers = self.login(other)
        refused = self.restore(checked, other_headers, client=other)
        self.assertEqual(refused.status_code, 409)
        self.assertIn("Choose the file again", refused.json["error"]["message"])

    def test_restore_in_the_first_setup_writes_no_safety_copy(self):
        headers = self.login()
        data = self.download(headers).data
        self.config_path.unlink()
        self.assertIsNone(self.web.controller.load_config())
        checked = self.check(data, headers).json
        self.assertTrue(checked["editor"]["config_required"], "still the setup until saved")
        self.clock[0] += admin_auth.REAUTH_SECONDS + 1  # no configuration yet: no second password question
        saved = self.restore(checked, headers)
        self.assertEqual(saved.status_code, 200, saved.get_data(as_text=True))
        self.assertFalse(saved.json["restore"]["safety_copy"])
        self.assertEqual(json.loads(self.config_path.read_text())["notes"], "kept with the backup")
        self.assertFalse(self.web.controller.setup_required())


if __name__ == "__main__":
    unittest.main()
