import json
from pathlib import Path
import shutil
import stat
import tempfile
import threading
import time
import unittest

from tool import installation_identity as identity
from tool.deployment_updater import Updater, UpdaterError, UpdaterServer
from web.russound_server import RussoundHTTPServer
from web.updater_client import UpdaterClient

SERVICE = """<?xml version="1.0" standalone="no"?>
<!DOCTYPE service-group SYSTEM "avahi-service.dtd">
<service-group>
  <name replace-wildcards="yes">%h</name>
  <service>
    <type>_mpdrussoundpi._tcp</type>
    <port>443</port>
    <txt-record>txtvers=1</txt-record>
    <txt-record>url=https://musicpi.local</txt-record>
  </service>
</service-group>
"""
FIRST = "0123456789abcdef0123456789abcdef"
SECOND = "fedcba9876543210fedcba9876543210"
ACTOR = {"session": "abcd", "client": "192.0.2.10"}
SPEC = {"deployment": "musicpi", "gateway": "musicpi", "platform": "linux/arm64"}


class InstallationIdentityTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "installation.json"
        self.service = self.root / "mpdrussoundpi.service"

    def test_an_id_is_created_once_and_kept(self):
        self.assertIsNone(identity.read(self.path))
        created = identity.ensure(self.path)
        self.assertRegex(created, r"\A[0-9a-f]{32}\Z")
        self.assertEqual(identity.ensure(self.path), created)
        self.assertEqual(json.loads(self.path.read_text()), {"schema_version": 1, "installation_id": created})
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_two_installations_get_different_ids(self):
        self.assertNotEqual(identity.ensure(self.root / "a.json"), identity.ensure(self.root / "b.json"))

    def test_a_damaged_file_gets_a_new_id(self):
        for content in ("not json", '{"installation_id": "XYZ"}', "[]", '{"installation_id": "0123"}'):
            with self.subTest(content=content):
                self.path.write_text(content)
                self.assertIsNone(identity.read(self.path))
                self.assertRegex(identity.ensure(self.path), r"\A[0-9a-f]{32}\Z")

    def test_only_valid_ids_are_written(self):
        for bad in ("", "0123456789ABCDEF0123456789ABCDEF", FIRST + "0", None, 7, "g" * 32):
            with self.subTest(bad=bad), self.assertRaises(identity.IdentityError):
                identity.write(self.path, bad)
        self.assertFalse(self.path.exists())

    def test_the_announcement_gets_the_id_after_txtvers(self):
        self.service.write_text(SERVICE)
        self.service.chmod(0o600)
        self.assertTrue(identity.sync_announcement(FIRST, self.service))
        text = self.service.read_text()
        self.assertIn("<txt-record>txtvers=1</txt-record>\n    <txt-record>id=" + FIRST + "</txt-record>\n", text)
        self.assertEqual(text.replace(f"    <txt-record>id={FIRST}</txt-record>\n", ""), SERVICE)
        self.assertEqual(stat.S_IMODE(self.service.stat().st_mode), 0o644, "Avahi must read it")

    def test_a_changed_id_replaces_the_record_and_an_unchanged_one_writes_nothing(self):
        self.service.write_text(SERVICE)
        identity.sync_announcement(FIRST, self.service)
        before = self.service.stat().st_mtime_ns
        self.assertFalse(identity.sync_announcement(FIRST, self.service))
        self.assertEqual(self.service.stat().st_mtime_ns, before)
        self.assertTrue(identity.sync_announcement(SECOND, self.service))
        text = self.service.read_text()
        self.assertEqual(text.count("<txt-record>id="), 1)
        self.assertIn(SECOND, text)

    def test_a_missing_or_foreign_announcement_is_left_alone(self):
        self.assertFalse(identity.sync_announcement(FIRST, self.service))
        self.assertFalse(self.service.exists())
        self.service.write_text("<service-group></service-group>\n")
        self.assertFalse(identity.sync_announcement(FIRST, self.service))
        self.assertEqual(self.service.read_text(), "<service-group></service-group>\n")


class UpdaterIdentityTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        (self.root / "evidence").mkdir(mode=0o700)
        self.service = self.root / "mpdrussoundpi.service"
        self.service.write_text(SERVICE)

    def make(self):
        return Updater(SPEC, self.root / "evidence", self.root / "state.json", committed=lambda: None,
                       target=lambda: {}, changelog=lambda *commits: {"entries": [], "more": 0},
                       announcement=self.service)

    def test_the_status_carries_the_id_and_the_announcement_follows_it(self):
        updater = self.make()
        created = updater.status()["installation_id"]
        self.assertRegex(created, r"\A[0-9a-f]{32}\Z")
        self.assertIn(f"id={created}", self.service.read_text())
        self.assertEqual(self.make().status()["installation_id"], created, "kept across restarts")

    def test_a_restore_sets_the_id_of_the_replaced_installation(self):
        updater = self.make()
        updater.status()
        self.assertEqual(updater.handle({"op": "identity", "installation_id": SECOND, "actor": ACTOR}),
                         {"accepted": True, "installation_id": SECOND})
        self.assertEqual(updater.status()["installation_id"], SECOND)
        self.assertIn(f"id={SECOND}", self.service.read_text())
        self.assertEqual(identity.read(self.root / "installation.json"), SECOND)
        self.assertIn("identity", updater.capabilities()["operations"])

    def test_invalid_ids_and_missing_administrators_are_refused(self):
        updater = self.make()
        before = updater.status()["installation_id"]
        for bad in ("XYZ", None, FIRST.upper()):
            with self.subTest(bad=bad), self.assertRaisesRegex(UpdaterError, "hexadecimal"):
                updater.handle({"op": "identity", "installation_id": bad, "actor": ACTOR})
        with self.assertRaisesRegex(UpdaterError, "administrator"):
            updater.handle({"op": "identity", "installation_id": FIRST})
        self.assertEqual(updater.status()["installation_id"], before)


class RoomsIdentityTest(unittest.TestCase):
    def test_the_rooms_snapshot_carries_the_updaters_id(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / "evidence").mkdir(mode=0o700)
        updater = Updater(SPEC, root / "evidence", root / "state.json", committed=lambda: None, target=lambda: {},
                          changelog=lambda *commits: {"entries": [], "more": 0})
        short = tempfile.mkdtemp(prefix="id", dir="/tmp")
        self.addCleanup(shutil.rmtree, short, True)
        server = UpdaterServer(Path(short) / "u.sock", updater, None)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        web = RussoundHTTPServer(None, None, updater=UpdaterClient(Path(short) / "u.sock"))
        self.addCleanup(web.server_close)
        client = web.app.test_client()
        expected = updater.installation_id()
        deadline = time.monotonic() + 5
        while client.get("/api/rooms").json["installation_id"] != expected and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(client.get("/api/rooms").json["installation_id"], expected)


if __name__ == "__main__":
    unittest.main()
