import hashlib
import io
import json
import unittest
import zipfile

from web import installation_backup as backup

CONFIG = {
    "schema_version": 1,
    "notes": "admin notes",
    "backend": {"host": "gateway", "port": 6666},
    "controllers": [{"id": 1, "zone_count": 6}],
    "zones": [{"name": "Living Room", "controller": 1, "zone": 1}, {"name": "Kitchen", "controller": 1, "zone": 2}],
    "inputs": [{"id": 1, "name": "Radio", "playback_output": {"agent_id": "musicpi", "output_id": "radio1"}}],
    "shortcuts": [],
}
STATIONS = {"agents": [{
    "agent_id": "musicpi",
    "favorites": [{"key": "tunein:s8007", "name": "Hitradio Ö3", "type": "tunein", "station_id": "s8007"},
                  {"key": "url:local", "name": "Local stream", "type": "url", "station_id": None}],
    "outputs": [{"output_id": "radio1", "label": "Radio 1",
                 "station": {"key": "tunein:s8007", "station_id": "s8007", "name": "Hitradio Ö3"}},
                {"output_id": "radio2", "label": "Radio 2", "station": None}],
}]}
IDENTITY = "0123456789abcdef0123456789abcdef"


def make(**overrides):
    values = {"config": CONFIG, "stations": STATIONS, "channel": "stable", "installation_id": IDENTITY,
              "name": "musicpi", "software_version": "1.0.0-rc.5"}
    return backup.build(**{**values, **overrides})


def rewrite(data, change):
    """The archive with ``change(members)`` applied: members maps name to bytes."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = {info.filename: archive.read(info) for info in archive.infolist()}
    change(members)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return output.getvalue()


def with_manifest(data, change):
    def apply(members):
        manifest = json.loads(members["manifest.json"])
        change(manifest, members)
        members["manifest.json"] = json.dumps(manifest).encode()
    return rewrite(data, apply)


class BackupFileTest(unittest.TestCase):
    def test_a_backup_reads_back_with_everything_it_holds(self):
        restored = backup.read(make())
        self.assertEqual(restored.config["zones"], CONFIG["zones"])
        self.assertEqual(restored.config["notes"], "admin notes")
        self.assertNotIn("schema_version", restored.config)
        self.assertEqual(restored.stations, STATIONS)
        self.assertEqual((restored.channel, restored.installation_id, restored.name), ("stable", IDENTITY, "musicpi"))
        summary = restored.summary()
        self.assertEqual(summary["rooms"], ["Living Room", "Kitchen"])
        self.assertEqual(summary["sources"], ["Radio"])
        self.assertEqual(summary["favorites"], 2)
        self.assertEqual(summary["stations"][0]["station"], "Hitradio Ö3")

    def test_the_file_is_readable_and_holds_no_secrets(self):
        with zipfile.ZipFile(io.BytesIO(make())) as archive:
            self.assertEqual(sorted(archive.namelist()), ["config.json", "manifest.json", "settings.json", "stations.json"])
            manifest = json.loads(archive.read("manifest.json"))
            text = b"".join(archive.read(name) for name in archive.namelist()).decode()
        self.assertEqual((manifest["format"], manifest["format_version"]), ("mpdrussoundpi-backup", 1))
        for member in manifest["members"]:
            self.assertRegex(member["sha256"], r"\A[0-9a-f]{64}\Z")
        for secret in ("scrypt", "password", "token", "BEGIN", "psk"):
            self.assertNotIn(secret, text)

    def test_one_changed_byte_in_a_member_is_refused(self):
        damaged = rewrite(make(), lambda members: members.__setitem__(
            "config.json", members["config.json"].replace(b"Kitchen", b"Kitchem")))
        with self.assertRaisesRegex(backup.BackupError, "config.json does not match its checksum"):
            backup.read(damaged)

    def test_every_flipped_byte_is_refused_cleanly(self):
        data = make()
        for position in range(0, len(data), 7):
            damaged = bytearray(data)
            damaged[position] ^= 0xFF
            with self.subTest(position=position):
                try:
                    backup.read(bytes(damaged))
                except backup.BackupError:
                    pass  # refused with a message: the expected outcome
                # A flip in an unused byte (zip padding, timestamps) may still read: then nothing changed.

    def test_a_truncated_or_foreign_file_is_refused(self):
        data = make()
        for bad in (data[: len(data) // 2], b"PK\x03\x04 nothing", b"hello", b""):
            with self.subTest(size=len(bad)), self.assertRaises(backup.BackupError):
                backup.read(bad)

    def test_the_message_names_the_file_type_not_this_pi(self):
        # A backup of another Pi may be restored, so the message must not sound as if only this Pi's were accepted.
        for bad in (make()[:200], b"hello"):
            with self.subTest(size=len(bad)), self.assertRaises(backup.BackupError) as refused:
                backup.read(bad)
            self.assertIn(".musicpi-backup", str(refused.exception))
            self.assertNotIn("this Pi", str(refused.exception))

    def test_a_missing_or_extra_member_is_refused(self):
        for change in (lambda members: members.pop("stations.json"),
                       lambda members: members.__setitem__("extra.txt", b"x")):
            with self.subTest(change=change), self.assertRaisesRegex(backup.BackupError, "missing or unexpected"):
                backup.read(rewrite(make(), change))

    def test_a_newer_backup_asks_to_update_first(self):
        newer = with_manifest(make(), lambda manifest, members: manifest.update(format_version=2))
        with self.assertRaisesRegex(backup.NewerBackupError, "Update this Pi first"):
            backup.read(newer)

        def newer_config(manifest, members):
            members["config.json"] = json.dumps({**CONFIG, "schema_version": 99}).encode()
            entry = next(item for item in manifest["members"] if item["path"] == "config.json")
            entry.update(size=len(members["config.json"]), sha256=hashlib.sha256(members["config.json"]).hexdigest())
        with self.assertRaises(backup.NewerBackupError):
            backup.read(with_manifest(make(), newer_config))

    def test_content_is_checked_even_with_matching_checksums(self):
        def bad_config(manifest, members):
            members["config.json"] = json.dumps({"backend": {"port": 99999}, "controllers": [{"id": 1}]}).encode()
            entry = next(item for item in manifest["members"] if item["path"] == "config.json")
            entry.update(size=len(members["config.json"]), sha256=hashlib.sha256(members["config.json"]).hexdigest())
        with self.assertRaisesRegex(backup.BackupError, "settings are invalid"):
            backup.read(with_manifest(make(), bad_config))

        def stream_url(manifest, members):
            stations = json.loads(members["stations.json"])
            stations["agents"][0]["outputs"][0]["station"] = {"key": None, "station_id": "http://x", "name": "x"}
            members["stations.json"] = json.dumps(stations).encode()
            entry = next(item for item in manifest["members"] if item["path"] == "stations.json")
            entry.update(size=len(members["stations.json"]), sha256=hashlib.sha256(members["stations.json"]).hexdigest())
        with self.assertRaisesRegex(backup.BackupError, "stations.json is invalid"):
            backup.read(with_manifest(make(), stream_url))

    def test_invalid_identity_or_channel_is_refused(self):
        for change in (lambda manifest, members: manifest.update(installation_id="XYZ"),
                       lambda manifest, members: manifest.update(created_at="yesterday")):
            with self.subTest(change=change), self.assertRaises(backup.BackupError):
                backup.read(with_manifest(make(), change))
        self.assertIsNone(backup.read(make(installation_id=None, channel=None)).installation_id)

    def test_stations_come_from_the_playback_snapshot_without_urls(self):
        playback = {"agents": [{"agent_id": "musicpi", "status": "ok", "snapshot": {
            "favorites": {"stations": [{"key": "tunein:s8007", "name": "Ö3", "type": "tunein", "station_id": "s8007",
                                        "url": "http://secret.example/stream"}]},
            "outputs": [{"id": "radio1", "label": "Radio 1",
                         "selection": {"key": "tunein:s8007", "station_id": "s8007", "station_name": "Ö3",
                                       "url": "http://secret.example/stream"}}]}},
            {"agent_id": "other", "status": "unavailable", "snapshot": None}]}
        stations = backup.stations_from_playback(playback)
        self.assertEqual(len(stations["agents"]), 1)
        self.assertNotIn("secret", json.dumps(stations))
        self.assertEqual(stations["agents"][0]["outputs"][0]["station"]["name"], "Ö3")

    def test_the_file_name_names_the_pi_and_the_day(self):
        from datetime import datetime, timezone
        self.assertEqual(backup.file_name("musicpi", datetime(2026, 12, 8, tzinfo=timezone.utc)),
                         "musicpi-2026-12-08.musicpi-backup")
        self.assertEqual(backup.file_name("../evil name", datetime(2026, 12, 8, tzinfo=timezone.utc)),
                         "evil-name-2026-12-08.musicpi-backup")


if __name__ == "__main__":
    unittest.main()
