"""Installer part 2, A2a: inventory and snapshot of the audio side (tool/deployment_audio.py)."""

import os
from pathlib import Path
import shutil
import tempfile
import unittest

from tool import deployment_audio as audio

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "mpdrussoundpi/russound/config.json"


class AudioSnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / "home"
        self.system = Path(directory.name) / "root"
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


if __name__ == "__main__":
    unittest.main()
