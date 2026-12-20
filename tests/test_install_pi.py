"""Installer package P4: tool/install_pi.py and install-pi-target.yml (docs/plans/general_done_installer.md)."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import yaml

from tool import install_host, install_pi

ROOT = Path(__file__).resolve().parents[1]
REVISION = "a" * 40
SELECTION = {"kind": "release-image-candidate", "version": "1.0.0", "revision": "c" * 40}


class FakePi:
    """Answers the installer's commands; records the steps it ran."""

    def __init__(self, tooling="absent", committed=None, failing=None, dirty="", pushed="  origin/develop",
                 audio_committed=None, hostname="musicpi"):
        self.tooling, self.committed, self.failing = tooling, committed, failing
        self.hostname = hostname
        self.audio_committed = audio_committed
        self.dirty, self.pushed = dirty, pushed
        self.steps = []

    def __call__(self, argv, **kwargs):
        if argv[0] == "git":
            output = {"status": self.dirty, "rev-parse": REVISION, "branch": self.pushed}[argv[1]]
            return Mock(returncode=0, stdout=output + "\n", stderr="")
        if argv[0] == "ssh":
            command = argv[-1]
            if "bootstrap-pending" in command:
                return Mock(returncode=0, stdout=self.tooling + "\n", stderr="")
            if "deployment_state status" in command:
                deployments = {} if self.committed is None else {"russound": {"committed": self.committed}}
                if self.audio_committed is not None:
                    deployments["russound-audio"] = {"committed": self.audio_committed}
                return Mock(returncode=0, stdout=json.dumps({"blocked": False, "deployments": deployments}), stderr="")
            if "deployment_playback_connect" in command:
                self.steps.append("playback-connect")
                compose = "/etc/mpdrussoundpi-deploy/russound-compose-playback.json"
                return Mock(returncode=0, stdout=json.dumps({"compose": compose, "status": "installed"}), stderr="")
            if command == "hostname":
                return Mock(returncode=0 if self.hostname else 255, stdout=(self.hostname or "") + "\n", stderr="")
            if "rm -f" in command:
                self.steps.append("finish")
                return Mock(returncode=0, stdout="", stderr="")
            raise AssertionError(command)
        if argv[0].endswith("ansible-playbook"):
            play = Path(argv[3]).name
            extra = [argv[i + 1] for i, value in enumerate(argv) if value == "-e"]
            self.steps.append((play, *extra))
            return Mock(returncode=1 if play == self.failing else 0)
        if argv[1:3] == ["-m", "tool.deployment_operator"]:
            action = argv[3] if argv[3] != "deploy" or "--selection" in argv else "deploy-connection"
            self.steps.append("operator-" + action)
            return Mock(returncode=1 if self.failing in ("operator", "operator-" + action) else 0)
        if argv[1:3] == ["-m", "tool.deployment_images"]:
            Path(argv[argv.index("--output") + 1]).write_text(json.dumps(SELECTION))
            self.steps.append("resolve" + (" " + argv[-1] if "--version" in argv else ""))
            return Mock(returncode=0)
        raise AssertionError(argv)


class InstallPiTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        key = self.base / "key"
        key.write_text("192.168.1.105 ssh-ed25519 AAAA\n")
        self.folder = install_host.init("musicpi", "192.168.1.105", "musicpi", base=self.base, known_hosts_from=key)
        self.said = []

    def installer(self, pi, **kwargs):
        return install_pi.Installer("musicpi", base=self.base, run=pi, say=self.said.append, **kwargs)

    def test_a_new_pi_runs_every_step_in_order_and_you_approve_the_deploy(self):
        pi = FakePi()
        self.installer(pi).install()
        spec, config, selection, audio = (str(self.folder / name) for name in (
            "target.json", "russound_config.json", "selection.json", "audio.json"))
        self.assertEqual(pi.steps, [
            "resolve",
            ("install-pi.yml",),
            ("bootstrap-deployment.yml", f"deployment_tools_revision={REVISION}"),
            ("deploy-mdns.yml",),
            ("deploy-web-tls.yml", "web_tls_start=true"),
            ("deploy-updater.yml", f"updater_target_spec={spec}", f"updater_audio_spec={audio}"),
            ("install-pi-target.yml", f"install_spec_file={spec}", f"install_selection_file={selection}"),
            "operator-deploy",
            ("deploy-web-tls.yml", "web_tls_start=true"),
            "operator-audio-deploy",
            "playback-connect",
            ("deploy-updater.yml", f"updater_target_spec={spec}", f"updater_audio_spec={audio}"),
            "operator-deploy-connection",
            ("deploy-wifi-setup.yml",),
            "finish",
        ])
        self.assertEqual(json.loads((self.folder / "target.json").read_text())["require_playback"], True)
        self.assertFalse(Path(config).exists(), "no configuration: the browser opens the guided setup")
        self.assertTrue(any("guided setup" in line for line in self.said))
        self.assertTrue(any("Installed. Open https://musicpi.local" in line for line in self.said))
        self.assertTrue(any("asks for the administrator password first" in line for line in self.said))
        password = next(line for line in self.said if "reset the admin password" in line)
        self.assertIn("ssh -t ", password)
        self.assertIn("sudo docker exec -it $(sudo docker ps", password)

    def test_a_rerun_skips_what_the_pi_already_has(self):
        (self.folder / "selection.json").write_text(json.dumps(SELECTION))
        spec = json.loads((self.folder / "target.json").read_text())
        (self.folder / "target.json").write_text(json.dumps({**spec, "require_playback": True}))
        pi = FakePi(tooling=REVISION, committed={"selection": {"candidate": SELECTION}},
                    audio_committed={"selection": {"candidate": {"kind": "audio-tooling-revision"}}})
        self.installer(pi).install()
        self.assertNotIn("resolve", pi.steps)
        self.assertNotIn("operator-deploy", pi.steps)
        self.assertNotIn("operator-audio-deploy", pi.steps, "audio already active")
        self.assertNotIn("playback-connect", pi.steps, "already connected")
        self.assertFalse(any(isinstance(step, tuple) and step[0] in ("bootstrap-deployment.yml", "install-pi-target.yml")
                             for step in pi.steps))
        self.assertEqual(pi.steps[-1], "finish")

    def test_stops_on_a_failed_step_or_a_foreign_installation(self):
        for pi, message in ((FakePi(failing="install-pi.yml"), "install-pi.yml did not complete"),
                            (FakePi(failing="operator-deploy"), "first deploy did not complete"),
                            (FakePi(failing="operator-audio-deploy"), "audio activation did not complete"),
                            (FakePi(failing="operator-deploy-connection"), "playback connection did not complete"),
                            (FakePi(tooling="b" * 40), "not this checkout's"),
                            (FakePi(dirty=" M tool/install_pi.py"), "local changes"),
                            (FakePi(pushed=""), "not pushed"),
                            (FakePi(tooling=REVISION, committed={"selection": {"candidate": {"other": 1}}}),
                             "already runs another release")):
            with self.subTest(message=message), self.assertRaisesRegex(install_pi.InstallError, message):
                self.installer(pi).install()
            self.assertNotIn("finish", pi.steps, "the marker stays until everything passed")

    def test_explicit_version_and_a_configuration_kept_in_the_host_folder(self):
        config = self.folder / "russound_config.json"
        config.write_text('{"controllers": []}\n')
        pi = FakePi()
        self.installer(pi, version="1.0.0-rc.1").install()
        self.assertEqual(pi.steps[0], "resolve 1.0.0-rc.1")
        target = next(step for step in pi.steps if isinstance(step, tuple) and step[0] == "install-pi-target.yml")
        self.assertIn(f"install_config_file={config}", target)
        self.assertEqual(config.read_text(), '{"controllers": []}\n', "used as it is")
        self.assertFalse(any("guided setup" in line for line in self.said))

    def test_dev_channel_installs_the_newest_develop_build(self):
        pi = FakePi()
        original = FakePi.__call__
        def call(self_, argv, **kwargs):
            if argv[1:3] == ["-m", "tool.deployment_images"]:
                self_.steps.append("resolve " + argv[argv.index("--channel") + 1])
                Path(argv[argv.index("--output") + 1]).write_text(json.dumps(
                    dict(SELECTION, kind="development-image-candidate")))
                return Mock(returncode=0)
            return original(self_, argv, **kwargs)
        pi.__class__ = type("DevPi", (FakePi,), {"__call__": call})
        self.installer(pi, channel="dev").install()
        self.assertEqual(pi.steps[0], "resolve dev")
        self.assertTrue(any("follows the Development channel by itself" in line for line in self.said))
        with self.assertRaisesRegex(install_pi.InstallError, "Stable channel"):
            self.installer(FakePi(), channel="dev", version="1.0.0")

    def test_without_audio_and_with_an_audio_only_specification(self):
        pi = FakePi()
        self.installer(pi, audio=False).install()
        self.assertFalse(any("audio" in str(step) or "connect" in str(step) for step in pi.steps))
        self.assertEqual(json.loads((self.folder / "target.json").read_text())["require_playback"], False)
        (self.folder / "audio.json").write_text(json.dumps(
            {"schema_version": 1, "deployment": "russound-audio", "user": "musicpi"}))
        pi = FakePi()
        self.installer(pi).install()
        self.assertIn("operator-audio-deploy", pi.steps)
        self.assertNotIn("playback-connect", pi.steps, "no agent to connect to")
        self.assertTrue(any("No playback agent" in line for line in self.said))

    def test_the_wifi_setup_hotspot_is_installed_last_unless_skipped(self):
        pi = FakePi()
        self.installer(pi).install()
        self.assertEqual(pi.steps[-2:], [("deploy-wifi-setup.yml",), "finish"])
        self.assertTrue(any("open hotspot musicpi-setup" in line for line in self.said))
        pi, self.said[:] = FakePi(), []
        self.installer(pi, wifi_setup=False).install()
        self.assertNotIn(("deploy-wifi-setup.yml",), pi.steps)
        self.assertIn("Skipped (--no-wifi-setup)", self.said)
        self.assertFalse(any("open hotspot" in line for line in self.said), "no on-site hint")

    def test_the_closing_lines_name_the_pi_by_its_host_name_not_the_folder(self):
        # Seen on the rc.5 card (2026-12-19): folder musicpi-rc, host name musicpi.
        key = self.base / "key"
        install_host.init("musicpi-rc", "192.168.1.97", "musicpi", base=self.base, known_hosts_from=key)
        install_pi.Installer("musicpi-rc", base=self.base, run=FakePi(), say=self.said.append).install()
        self.assertTrue(any("Installed. Open https://musicpi.local " in line for line in self.said))
        self.assertTrue(any("open hotspot musicpi-setup;" in line for line in self.said))
        self.assertFalse(any("musicpi-rc.local" in line or "musicpi-rc-setup" in line for line in self.said))
        self.said[:] = []
        install_pi.Installer("musicpi-rc", base=self.base, run=FakePi(hostname=None), say=self.said.append).install()
        self.assertTrue(any("Installed. Open https://musicpi-rc.local " in line for line in self.said),
                        "the folder's name when the host name cannot be read")

    def test_an_older_folder_gets_its_audio_specification(self):
        (self.folder / "audio.json").unlink()
        pi = FakePi()
        self.installer(pi).install()
        self.assertEqual(json.loads((self.folder / "audio.json").read_text())["schema_version"], 2)
        self.assertIn("operator-audio-deploy", pi.steps)

    def test_needs_the_host_folder(self):
        with self.assertRaisesRegex(install_pi.InstallError, "install_host init"):
            install_pi.Installer("kitchen", base=self.base, run=FakePi())


class InstallPiTargetPlayTests(unittest.TestCase):
    def setUp(self):
        self.play = yaml.safe_load((ROOT / "ansible/playbooks/install-pi-target.yml").read_text())[0]
        self.tasks = {task["name"]: task for task in self.play["tasks"]}

    def test_runs_only_during_an_installation_and_never_overwrites(self):
        guard = self.play["pre_tasks"][-1]
        self.assertEqual(guard["ansible.builtin.assert"]["that"], ["install_marker.stat.exists"])
        config = self.tasks["Install a given web configuration only if none exists yet"]
        self.assertIs(config["ansible.builtin.copy"]["force"], False)
        self.assertEqual(config["when"], "install_config_file | default('') | length > 0", "optional (guided setup)")
        self.assertEqual(self.tasks["Create the private secrets directory"]["ansible.builtin.file"]["mode"], "0700")
        baseline = self.tasks["Render and install the protected Compose baseline"]["ansible.builtin.command"]["argv"]
        self.assertEqual(baseline[1:3], ["-m", "tool.deployment_baseline"])
        self.assertIn("rc == 0", self.tasks["Require a successful preflight"]["ansible.builtin.assert"]["that"][0])


if __name__ == "__main__":
    unittest.main()
