"""Installer part 1, package P1: install-pi.yml (docs/plans/general_open_installer.md)."""

from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class InstallPiPlayTests(unittest.TestCase):
    def setUp(self):
        self.play = yaml.safe_load((ROOT / "ansible/playbooks/install-pi.yml").read_text())[0]
        self.tasks = self.play["tasks"]
        self.names = [task["name"] for task in self.tasks]

    def task(self, name):
        return self.tasks[self.names.index(name)]

    def test_one_pi_with_facts(self):
        self.assertEqual((self.play["hosts"], self.play["become"], self.play["gather_facts"]), ("all", True, False))
        # Facts and the sudo check run without sudo, so a fresh image gets the explanation, not a bare error.
        pre = self.play["pre_tasks"]
        self.assertEqual([task["name"] for task in pre[1:]], [
            "Gather facts without sudo", "Check passwordless sudo for the SSH user",
            "Explain how to allow passwordless sudo"])
        self.assertTrue(all(task.get("become") is False for task in pre[1:3]))
        self.assertEqual(self.play["pre_tasks"][0]["ansible.builtin.assert"]["that"],
                         ["ansible_play_hosts_all | length == 1"])

    def test_every_check_and_the_refusal_come_before_any_change(self):
        first_change = self.names.index("Prepare the installer's private directory")
        for name in ("Require Raspberry Pi OS Lite 64-bit on Debian 13 (trixie)",
                     "Require enough free space on the root file system",
                     "Require a synchronised clock (package signatures and certificates depend on it)",
                     "Refuse a Pi that already has an installation"):
            self.assertLess(self.names.index(name), first_change, name)
        refusal = self.task("Refuse a Pi that already has an installation")["ansible.builtin.assert"]["that"][0]
        self.assertIn("install_pi_pending.stat.exists or", refusal, "only its own unfinished run may continue")
        markers = self.task("Inspect existing MPDRussoundPi installation markers")["loop"]
        self.assertIn("/var/lib/mpdrussoundpi-operations", markers)
        self.assertIn("/opt/mpdrussoundpi-deploy", markers)

    def test_a_needed_reboot_happens_automatically_only_during_an_installation(self):
        reboot = self.task("Reboot the new Pi and wait until it is back (installer runs only)")
        self.assertEqual(reboot["when"], ["install_pi_reboot.stdout == 'needed'",
                                          "install_pi_reboot_marker.stat.exists | default(false)"])
        self.assertGreaterEqual(reboot["ansible.builtin.reboot"]["reboot_timeout"], 600)
        stop = self.task("Stop when a reboot is needed outside an installer run")
        self.assertIn("not (install_pi_reboot_marker.stat.exists | default(false))", stop["when"])
        marker = self.task("Inspect the installer marker before rebooting")["ansible.builtin.stat"]["path"]
        self.assertEqual(marker, "/var/lib/mpdrussoundpi-install/pending")
        # The marker is written before the reboot check, and everything after it continues after the reboot.
        self.assertLess(self.names.index("Mark the installation as in progress"),
                        self.names.index("Reboot the new Pi and wait until it is back (installer runs only)"))
        self.assertLess(self.names.index("Reboot the new Pi and wait until it is back (installer runs only)"),
                        self.names.index("Install the fixed package list without recommended extras"))
        text = (ROOT / "ansible/playbooks/install-pi.yml").read_text()
        self.assertEqual(text.count("ansible.builtin.reboot:"), 1)
        self.assertIn("linux-image-|raspi-firmware", self.task("Check whether the upgrade needs a reboot")["ansible.builtin.shell"])

    def test_docker_key_is_checked_before_the_repository_is_trusted(self):
        self.assertEqual(self.play["vars"]["install_pi_docker_key_fingerprint"], "9DC858229FC7DD38854AE2D88D81803C0EBFCD88")
        check = self.names.index("Refuse a Docker key with an unexpected fingerprint")
        self.assertLess(check, self.names.index("Install the verified Docker key"))
        self.assertLess(check, self.names.index("Add Docker's apt repository (deb822)"))
        source = self.task("Add Docker's apt repository (deb822)")["ansible.builtin.copy"]["content"]
        self.assertIn("Signed-By: /etc/apt/keyrings/docker.asc", source)

    def test_fixed_package_list_without_recommends(self):
        self.assertEqual(self.play["vars"]["install_pi_packages"], [
            "docker-ce", "docker-ce-cli", "containerd.io", "docker-compose-plugin", "git", "caddy", "nftables",
            "openssl", "mpd", "mpc", "pipewire", "pipewire-pulse", "wireplumber", "pulseaudio-utils", "ffmpeg",
            "python3-venv", "python3-packaging"])
        for name in ("Install all pending updates of the image", "Install the fixed package list without recommended extras"):
            argv = self.task(name)["ansible.builtin.command"]["argv"]
            self.assertIn("--no-install-recommends", argv if isinstance(argv, list) else str(argv), name)
        mpd = self.task("Disable the distribution's system-wide MPD daemon")
        self.assertEqual((mpd["ansible.builtin.systemd_service"]["enabled"], mpd["loop"]), (False, ["mpd.service", "mpd.socket"]))


if __name__ == "__main__":
    unittest.main()
