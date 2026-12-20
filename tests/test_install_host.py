"""Installer package P3: per-Pi controller files (tool/install_host.py)."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import yaml

from tool import install_host
from tool.deployment_compose import specification

KEY = "192.168.1.105 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFixture\n"


def fake_run(scan_output=KEY, scan_code=0):
    def run(argv, **kwargs):
        if argv[0] == "ssh-keyscan":
            return Mock(returncode=scan_code, stdout="# 192.168.1.105:22 SSH-2.0\n" + scan_output)
        if argv[:2] == ["ssh-keygen", "-lf"]:
            assert kwargs["input"] == KEY
            return Mock(returncode=0, stdout="256 SHA256:abcdef 192.168.1.105 (ED25519)\n")
        raise AssertionError(argv)
    return run


class InstallHostTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name) / "russound"

    def test_init_creates_private_per_host_files_after_confirming_the_key(self):
        asked = []
        folder = install_host.init("musicpi", "192.168.1.105", "musicpi", base=self.base, run=fake_run(),
                                   confirm=lambda address, value: asked.append((address, value)) or True)
        self.assertEqual(asked, [("192.168.1.105", "SHA256:abcdef")])
        self.assertEqual(folder, self.base / "musicpi")
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        self.assertEqual(sorted(path.name for path in folder.iterdir()),
                         ["audio.json", "evidence", "inventory.yaml", "known_hosts", "target.json"])
        for name in ("known_hosts", "inventory.yaml", "target.json", "audio.json"):
            self.assertEqual((folder / name).stat().st_mode & 0o777, 0o600, name)
        self.assertEqual((folder / "evidence").stat().st_mode & 0o777, 0o700)
        self.assertEqual((folder / "known_hosts").read_text(), KEY)
        host = yaml.safe_load((folder / "inventory.yaml").read_text())["all"]["hosts"]["musicpi"]
        self.assertEqual((host["ansible_host"], host["ansible_user"]), ("192.168.1.105", "musicpi"))
        self.assertEqual(host["ansible_ssh_common_args"],
                         f"-o UserKnownHostsFile={folder / 'known_hosts'} -o StrictHostKeyChecking=yes")
        self.assertEqual(host["web_tls_ca_copy"], str(folder / "web-ca.crt"))
        self.assertEqual(host["ansible_python_interpreter"], "/usr/bin/python3")
        spec = json.loads((folder / "target.json").read_text())
        self.assertEqual(specification(spec), spec)
        self.assertEqual((spec["gateway"], spec["publish_host"], spec["adopt"]), ("managed", "127.0.0.1", False))

    def test_two_pis_never_share_files_and_nothing_is_replaced(self):
        first = install_host.init("musicpi", "192.168.1.105", "musicpi", base=self.base, run=fake_run(),
                                  confirm=lambda *args: True)
        before = (first / "known_hosts").read_bytes()
        second = install_host.init("kitchen", "kitchen.local", "pi", base=self.base,
                                   known_hosts_from=first / "known_hosts", spec_changes={"serial_gid": 21})
        self.assertNotEqual(first, second)
        self.assertEqual(json.loads((second / "target.json").read_text())["serial_gid"], 21)
        with self.assertRaisesRegex(install_host.HostError, "never replaces"):
            install_host.init("musicpi", "192.168.1.106", "musicpi", base=self.base, run=fake_run(),
                              confirm=lambda *args: True)
        self.assertEqual((first / "known_hosts").read_bytes(), before)

    def test_refusals_write_nothing(self):
        for kwargs, message in (
            ({"host": "Music Pi"}, "plain host name"),
            ({"address": "not an address!"}, "IP address or a DNS name"),
            ({"user": "root;rm"}, "plain Linux user"),
            ({"spec_changes": {"publish_port": 0}}, "Invalid target specification"),
            ({"confirm": lambda *args: False}, "not confirmed"),
            ({"run": fake_run(scan_code=1)}, "Could not read the SSH host key"),
            ({"run": fake_run(scan_output="")}, "Could not read the SSH host key"),
        ):
            arguments = {"host": "musicpi", "address": "192.168.1.105", "user": "musicpi", "base": self.base,
                         "run": fake_run(), "confirm": lambda *args: True, **kwargs}
            with self.subTest(message=message), self.assertRaisesRegex(install_host.HostError, message):
                install_host.init(arguments.pop("host"), arguments.pop("address"), arguments.pop("user"), **arguments)
            self.assertFalse((self.base / "musicpi").exists(), message)

    def test_the_audio_specification_is_written_once(self):
        from tool.deployment_audio import specification as audio_specification
        folder = install_host.init("musicpi", "192.168.1.105", "musicpi", base=self.base, run=fake_run(),
                                   confirm=lambda address, value: True)
        spec = json.loads((folder / "audio.json").read_text())
        self.assertEqual(audio_specification(spec), {
            "schema_version": 2, "deployment": "russound-audio", "user": "musicpi",
            "agent": {"id": "musicpi", "proxy_host": "192.168.1.105", "access": "local"},
            "web": {"project": "russound", "secrets_dir": "/srv/russound/secrets", "uid": 1000, "gid": 1000}})
        with self.assertRaisesRegex(install_host.HostError, "already exists"):
            install_host.add_audio("musicpi", self.base)
        (folder / "audio.json").unlink()  # a folder from before audio.json existed
        self.assertEqual(json.loads(install_host.add_audio("musicpi", self.base).read_text()), spec)
        self.assertEqual((folder / "audio.json").stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(install_host.HostError, "run 'init' first"):
            install_host.add_audio("otherpi", self.base)

    def test_an_audio_only_specification_is_moved_aside_for_the_agent(self):
        folder = install_host.init("musicpi", "192.168.1.105", "musicpi", base=self.base, run=fake_run(),
                                   confirm=lambda address, value: True)
        first = '{"schema_version": 1, "deployment": "russound-audio", "user": "musicpi"}\n'
        (folder / "audio.json").write_text(first)
        install_host.add_audio("musicpi", self.base)
        self.assertEqual((folder / "audio.json.schema-1").read_text(), first)
        self.assertEqual(json.loads((folder / "audio.json").read_text())["schema_version"], 2)
        (folder / "audio.json").write_text(first)
        with self.assertRaisesRegex(install_host.HostError, "already exists"):
            install_host.add_audio("musicpi", self.base)  # the moved-aside copy is never replaced

    def test_a_dns_address_gives_an_audio_only_specification(self):
        self.assertEqual(install_host.audio_spec("musicpi", "musicpi.local", "musicpi", install_host.target()),
                         {"schema_version": 1, "deployment": "russound-audio", "user": "musicpi"})

    def test_show_lists_the_paths(self):
        install_host.init("musicpi", "192.168.1.105", "musicpi", base=self.base, run=fake_run(),
                          confirm=lambda *args: True)
        paths = install_host.show("musicpi", base=self.base)
        self.assertEqual(paths["target.json"], str(self.base / "musicpi" / "target.json"))
        with self.assertRaisesRegex(install_host.HostError, "run 'init' first"):
            install_host.show("kitchen", base=self.base)


if __name__ == "__main__":
    unittest.main()
