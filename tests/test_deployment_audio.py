"""Installer part 2, A2a: inventory and snapshot of the audio side (tool/deployment_audio.py)."""

import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from tool import deployment_audio as audio
from tool import deployment_backup


def without_xattrs(test):
    """Backups inspect Linux extended attributes; on other systems report none, like the backup tests."""
    if not hasattr(os, "listxattr"):
        metadata = patch.object(deployment_backup.os, "listxattr", return_value=[], create=True)
        metadata.start()
        test.addCleanup(metadata.stop)

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "mpdrussoundpi/russound/config.json"


class AudioSnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name).resolve()  # /var is a symlink on macOS; backups refuse symlinked ancestors
        self.home = base / "home"
        self.system = base / "root"
        self.home.mkdir()
        self.system.mkdir()
        self.config = self.home / ".config/mpdrussoundpi/config.json"
        self.calls = []

    def run_fake(self, user_states="active", system_states="inactive"):
        def run(argv):
            self.calls.append(argv)
            names = [arg for arg in argv[1:] if arg.endswith((".service", ".slice"))]
            state = user_states if "--user" in argv else system_states
            return 0, "\n".join(state for _ in names) + "\n"
        return run

    def write(self, path, text, mode=0o644):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)
        return path

    def take(self, **kwargs):
        return audio.snapshot(self.home, "musicpi", os.getuid(), self.config, run=self.run_fake(**kwargs),
                              system_root=self.system)

    def test_a_first_install_has_no_outputs_and_everything_absent(self):
        value = self.take()
        self.assertEqual(value["outputs"], [])
        self.assertTrue(all(not entry["exists"] for entry in value["files"]))
        self.assertEqual(audio.problems(value), [])
        self.assertIn(str(self.config), audio.absent(value))
        self.assertTrue(all(name.startswith(str(self.system)) for name in
                            (entry["path"] for entry in value["files"] if entry["side"] == "system")))
        self.assertEqual(value["units"]["user"]["mpdrussoundpi-playback-agent.service"], "unknown",
                         "without lingering the user manager is not asked")

    def test_layout_follows_the_configured_outputs(self):
        self.write(self.config, SEED.read_text(), 0o600)
        outputs = audio.output_ids(self.config)
        self.assertEqual(outputs, ["stereo_front", "stereo_centerlfe", "stereo_rear"])
        paths = {str(item.path.relative_to(self.home)) for item in audio.layout(self.home, "musicpi", outputs)
                 if item.side == "user"}
        for output in outputs:
            self.assertIn(f".config/mpd/mpd_{output}.conf", paths)
            self.assertIn(f".config/systemd/user/mpd_{output}.service", paths)
            self.assertIn(f".config/systemd/user/mpd_{output}.service.d/50-egress.conf", paths)
        self.assertIn(".config/systemd/user/mpd_playback_supervisor.service", paths)
        self.assertIn(".config/systemd/user/mpdrussoundpi-playback-agent.service", paths)

    def test_snapshot_hashes_files_checks_markers_and_reads_units(self):
        self.write(self.config, SEED.read_text(), 0o600)
        (self.system / "var/lib/systemd/linger").mkdir(parents=True)
        (self.system / "var/lib/systemd/linger/musicpi").write_text("")
        unit = self.write(self.home / ".config/systemd/user/mpd_stereo_front.service", audio.MARKER + "[Unit]\n")
        legacy = self.write(self.home / ".config/systemd/user/mpd_stereo_rear.service", "[Unit]\n")
        value = self.take(user_states="active", system_states="inactive")
        entries = {entry["path"]: entry for entry in value["files"]}
        self.assertEqual(entries[str(unit)]["marker"], True)
        self.assertEqual(len(entries[str(unit)]["sha256"]), 64)
        self.assertEqual(entries[str(legacy)]["marker"], False)
        self.assertEqual(audio.problems(value),
                         [f"{legacy} lacks the MPDRussoundPi ownership marker (migrate it first)"])
        self.assertEqual(value["units"]["user"]["mpd_stereo_front.service"], "active")
        self.assertIn("--machine=musicpi@.host", next(call for call in self.calls if "--user" in call))
        self.assertEqual(audio.active_units(value)["system"], [])
        self.assertIn("mpd_playback_supervisor.service", audio.active_units(value)["user"])

    def test_unsafe_existing_paths_refuse(self):
        self.write(self.config, SEED.read_text(), 0o600)
        target = self.write(self.home / "elsewhere.conf", audio.MARKER)
        link = self.home / ".config/mpd/mpd_stereo_front.conf"
        link.parent.mkdir(parents=True)
        link.symlink_to(target)
        writable = self.write(self.home / ".config/systemd/user/mpd_stereo_centerlfe.service", audio.MARKER, 0o666)
        found = audio.problems(self.take())
        self.assertIn(f"{link} is a symlink", found)
        self.assertIn(f"{writable} is writable by group or others", found)

    def test_a_changed_file_changes_the_snapshot(self):
        self.write(self.config, SEED.read_text(), 0o600)
        first = self.take()
        self.write(self.home / ".config/pipewire/pipewire.conf.d/remapped-sinks.conf", audio.AUDIOSETUP_HEADER)
        second = self.take()
        self.assertNotEqual(first["files"], second["files"], "the review digest binds these facts")


class AudioBackupTests(AudioSnapshotTests):
    """A2b: one backup of every existing managed path, only while the writers are stopped."""

    def setUp(self):
        super().setUp()
        without_xattrs(self)

    def installed(self):
        self.write(self.config, SEED.read_text(), 0o600)
        self.write(self.home / ".local/state/mpdrussoundpi/playback.json", '{"favorites": []}', 0o600)
        self.write(self.home / ".config/systemd/user/mpd_stereo_front.service", audio.MARKER + "[Unit]\n")
        self.write(self.home / ".config/mpdrussoundpi-agent/token", "secret-token\n", 0o600)
        self.write(self.system / "etc/systemd/system/mpdrussoundpi-playback-agent-proxy.service", "[Unit]\n")
        self.write(self.system / "var/lib/systemd/linger/musicpi", "")
        self.parent = self.home.parent / "backups"
        self.parent.mkdir(mode=0o700)

    def capture(self, **kwargs):
        value = self.take(**kwargs)
        return value, audio.capture_backup(value, self.parent, "11111111-2222-4333-8444-555555555555",
                                           run=self.run_fake(**kwargs), system_root=self.system,
                                           system_owner=os.getuid())

    def test_backs_up_user_and_system_paths_and_records_what_to_recreate(self):
        self.installed()
        value, (backup, record) = self.capture(user_states="inactive", system_states="active")
        self.assertEqual(backup.verify()["kind"], "verified-file-backup")
        backed = set(record["sources"].values())
        self.assertIn(str(self.config), backed)
        self.assertIn(str(self.home / ".config/mpdrussoundpi-agent"), backed, "the agent's token tree")
        self.assertIn(str(self.system / "etc/systemd/system/mpdrussoundpi-playback-agent-proxy.service"), backed)
        self.assertNotIn(str(self.home / ".config/mpd/mpd_stereo_rear.conf"), backed)
        self.assertIn(str(self.home / ".config/mpd/mpd_stereo_rear.conf"), record["absent"])
        self.assertEqual(record["active"]["system"], ["mpdrussoundpi-egress.service",
                                                       "mpdrussoundpi-playback-agent-proxy.service"])
        self.assertEqual(record["manifest_sha256"], backup.manifest_sha256)
        restored = self.home.parent / "restored"
        backup.restore_new(restored, verify_quiescent=lambda: None)
        self.assertEqual({path.name for path in restored.iterdir()}, set(record["sources"]))
        token = next(name for name, path in record["sources"].items() if path.endswith("mpdrussoundpi-agent"))
        self.assertEqual((restored / token / "token").read_text(), "secret-token\n")

    def test_refuses_while_writers_run_unowned_files_or_nothing_to_back_up(self):
        self.installed()
        with self.assertRaisesRegex(audio.AudioError, "writers are still running"):
            self.capture(user_states="active")
        self.assertEqual(list(self.parent.iterdir()), [], "nothing captured while writers run")
        self.write(self.home / ".config/systemd/user/mpd_stereo_rear.service", "[Unit]\n")
        with self.assertRaisesRegex(audio.AudioError, "not ours to back up"):
            self.capture(user_states="inactive")
        first = AudioSnapshotTests.take(self)
        with self.assertRaisesRegex(audio.AudioError, "not ours"):
            audio.capture_backup(first, self.parent, "11111111-2222-4333-8444-555555555556",
                                 run=self.run_fake(user_states="inactive"), system_root=self.system)

    def test_a_first_install_has_nothing_to_back_up(self):
        self.parent = self.home.parent / "backups"
        self.parent.mkdir(mode=0o700)
        with self.assertRaisesRegex(audio.AudioError, "Nothing to back up"):
            self.capture()


class AudioRecoveryTests(AudioBackupTests):
    """A2c: back to the recorded state; nothing deleted, the units that ran before restarted."""

    RECOVERY = "99999999-2222-4333-8444-555555555555"

    def fake_units(self, states, enabled=None):
        """systemctl double: start/stop change ``states``, enable/disable change ``enabled``."""
        enabled = set() if enabled is None else enabled
        def run(argv):
            self.calls.append(argv)
            names = [arg for arg in argv if arg.endswith((".service", ".slice"))]
            for verb in ("start", "stop"):
                if verb in argv:
                    for name in names:
                        states[name] = "active" if verb == "start" else "inactive"
                    return 0, ""
            for verb in ("enable", "disable"):
                if verb in argv:
                    (enabled.update if verb == "enable" else enabled.difference_update)(names)
                    return 0, ""
            if "is-active" in argv:
                return 0, "\n".join(states.get(name, "inactive") for name in names) + "\n"
            if "is-enabled" in argv:
                return 0, "\n".join("enabled" if name in enabled else "disabled" for name in names) + "\n"
            return 0, ""
        return run

    def test_an_update_is_undone_and_the_previous_units_run_again(self):
        self.installed()
        states = {"mpd_stereo_front.service": "inactive"}
        value = audio.snapshot(self.home, "musicpi", os.getuid(), self.config, run=self.fake_units(states),
                               system_root=self.system)
        value["units"]["user"]["mpd_stereo_front.service"] = "active"  # was playing before the stop
        restores = self.home.parent / "restores"
        restores.mkdir(mode=0o700)
        backup, record = audio.capture_backup(value, self.parent, "11111111-2222-4333-8444-555555555555",
                                              run=self.fake_units(states), system_root=self.system,
                                              system_owner=os.getuid())
        unit = self.home / ".config/systemd/user/mpd_stereo_front.service"
        created = self.home / ".config/mpd/mpd_stereo_rear.conf"
        # The activation changed a unit, created a file and started the agent; then it failed.
        unit.write_text(audio.MARKER + "[Unit]\nDescription=new\n")
        self.write(created, audio.MARKER + "new\n")
        states["mpdrussoundpi-playback-agent.service"] = "active"
        result = audio.recover(record, self.RECOVERY, restores, backup=backup, run=self.fake_units(states),
                               system_owner=os.getuid(), system_root=self.system, sleep=lambda seconds: None)
        self.assertEqual(result["checks"], "passed", result)
        self.assertEqual(unit.read_text(), audio.MARKER + "[Unit]\n", "the backed-up unit is back")
        self.assertEqual(Path(str(unit) + ".failed-" + self.RECOVERY).read_text(),
                         audio.MARKER + "[Unit]\nDescription=new\n", "the changed one is kept beside it")
        self.assertFalse(created.exists())
        self.assertTrue(Path(str(created) + ".failed-" + self.RECOVERY).exists(), "created files are moved aside")
        self.assertEqual(states["mpdrussoundpi-playback-agent.service"], "inactive", "stopped, not restarted")
        self.assertEqual(states["mpd_stereo_front.service"], "active", "what ran before runs again")
        self.assertIn(str(created) + ".failed-" + self.RECOVERY, result["retained"])
        self.assertIn(["systemctl", "daemon-reload"], self.calls)

    def test_a_failed_first_install_is_moved_aside(self):
        self.parent = self.home.parent / "backups"
        value = self.take(user_states="inactive")
        record = audio.recovery_record(value, "11111111-2222-4333-8444-555555555555")
        self.write(self.config, SEED.read_text(), 0o600)
        self.write(self.system / "etc/systemd/system/mpdrussoundpi-egress.service", "[Unit]\n")
        result = audio.recover(record, self.RECOVERY, self.home.parent, run=self.fake_units({}),
                               system_owner=os.getuid(), system_root=self.system, sleep=lambda seconds: None)
        self.assertEqual((result["restored"], result["checks"]), ([], "passed"))
        self.assertFalse(self.config.exists())
        self.assertEqual(len(result["retained"]), 2)

    def test_units_that_do_not_come_back_are_reported_not_repaired(self):
        self.installed()
        value = self.take(user_states="inactive")
        value["units"]["system"]["mpdrussoundpi-egress.service"] = "active"
        restores = self.home.parent / "restores"
        restores.mkdir(mode=0o700)
        backup, record = audio.capture_backup(value, self.parent, "11111111-2222-4333-8444-555555555555",
                                              run=self.run_fake(user_states="inactive"), system_root=self.system,
                                              system_owner=os.getuid())
        never = self.run_fake(user_states="inactive", system_states="failed")
        moments = iter(range(0, 1000, 30))
        result = audio.recover(record, self.RECOVERY, restores, backup=backup, run=never,
                               system_owner=os.getuid(), system_root=self.system, sleep=lambda seconds: None,
                               clock=lambda: next(moments))
        self.assertEqual((result["checks"], result["missing"]), ("failed", ["mpdrussoundpi-egress.service"]))

    def test_refuses_a_backup_that_is_not_the_recorded_one(self):
        self.installed()
        value = self.take(user_states="inactive")
        record = audio.recovery_record(value, "11111111-2222-4333-8444-555555555555")
        backup, _ = audio.capture_backup(value, self.parent, "11111111-2222-4333-8444-555555555556",
                                         run=self.run_fake(user_states="inactive"), system_root=self.system,
                                         system_owner=os.getuid())
        with self.assertRaisesRegex(audio.AudioError, "exactly the backup"):
            audio.recover(record, self.RECOVERY, self.parent, backup=backup, run=self.run_fake())


class PerSourceOwnerTests(unittest.TestCase):
    def test_other_owners_need_root_and_must_name_selected_roots(self):
        from tool.deployment_backup import BackupError, FileBackup
        without_xattrs(self)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "a").write_text("a")
            parent = root / "backups"
            parent.mkdir(mode=0o700)
            backup = FileBackup.capture(parent, "11111111-2222-4333-8444-555555555555", {"one": root / "a"},
                                        verify_quiescent=lambda: None, source_owners={"one": os.getuid()})
            self.assertEqual(backup.verify()["entries"], 1)
            for owners in ({"other": os.getuid()}, {"one": os.getuid() + 1}, {"one": -1}):
                with self.subTest(owners=owners), self.assertRaises(BackupError):
                    FileBackup.capture(parent, "11111111-2222-4333-8444-555555555556", {"one": root / "a"},
                                       verify_quiescent=lambda: None, source_owners=owners)


if __name__ == "__main__":
    unittest.main()
