"""The web app reaches the playback agent on the same Pi by a fixed name, not by its address.

Network relocation idea, aspect 2: extra_hosts mpdrussoundpi-agent:host-gateway, the fourth named
layout addition (address -> name), the audio side's access mode, certificate and health check.
"""

import copy
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from tool import connect_playback, deployment_audio as audio, deployment_playback_connect as target
from tool.deployment_audio import AudioError
from tool.deployment_compose import (
    AGENT_EXTRA_HOST, AGENT_HOST, PLAYBACK_AGENTS, ComposeError, layout_changes, playback_agents_value,
    playback_connection,
)
from test_deployment_baseline import spec_fixture
from test_playback_connect import VALUE, audio_fixture, installed, with_agents

NAMED = playback_agents_value("musicpi", AGENT_HOST)


def by_name(config, value=NAMED, hosts=(AGENT_EXTRA_HOST,)):
    result = with_agents(config, value)
    if hosts is not None:
        result["services"]["russound-web"]["extra_hosts"] = list(hosts)
    return result


def local_audio():
    value = audio_fixture()
    value["agent"]["access"] = "local"
    return value


class LayoutTests(unittest.TestCase):
    def test_the_name_form_is_a_connection_this_tooling_writes(self):
        self.assertEqual(playback_connection(NAMED), ("musicpi", "https://mpdrussoundpi-agent:8443"))
        self.assertIsNone(playback_connection(NAMED.replace(AGENT_HOST, "other-agent")))

    def test_a_first_connection_by_name_brings_its_host_mapping(self):
        before = installed()
        layout, texts = layout_changes(before, by_name(before))
        self.assertEqual(texts, ["connects the web app to the playback agent musicpi at https://mpdrussoundpi-agent:8443"])
        self.assertEqual(layout["services"]["russound-web"]["extra_hosts"], [AGENT_EXTRA_HOST])
        self.assertIsNone(layout_changes(before, by_name(before, hosts=None)), "the name needs the mapping")

    def test_switching_from_the_address_to_the_name_is_the_fourth_addition(self):
        connected = with_agents(installed())
        layout, texts = layout_changes(connected, by_name(installed()))
        self.assertEqual(texts, ["switches the playback connection of agent musicpi from https://192.168.1.105:8443 "
                                 "to https://mpdrussoundpi-agent:8443 (a fixed name through the Docker host gateway, "
                                 "independent of the Pi's address)"])
        self.assertEqual(layout, by_name(installed()))
        for refused, why in ((by_name(installed(), hosts=None), "without the mapping"),
                             (by_name(installed(), hosts=(AGENT_EXTRA_HOST, "x:1.2.3.4")), "another mapping"),
                             (by_name(installed(), NAMED.replace('"musicpi"', '"kitchen"').replace("musicpi-", "kitchen-")),
                              "another agent")):
            with self.subTest(why=why):
                self.assertIsNone(layout_changes(connected, refused))
        self.assertIsNone(layout_changes(by_name(installed()), connected), "never back to the address")


class TargetSwitchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.compose = self.base / "russound-compose-playback.json"
        self.compose.write_text(json.dumps(with_agents(installed())))
        self.compose.chmod(0o600)
        self.spec = spec_fixture(compose=str(self.compose))

    def test_local_access_switches_an_address_connection_to_the_name(self):
        config, value = target.connected(self.spec, local_audio())
        self.assertEqual((value, config), (NAMED, by_name(installed())))
        with patch.object(target, "validate_runtime_files"), \
                patch.object(target, "install", return_value="installed") as install:
            result = target.connect(self.spec, local_audio())
        self.assertEqual(result["compose"], str(self.base / "russound-compose-playback-name.json"))
        self.assertEqual(install.call_args.args[1], by_name(installed()))
        self.assertEqual(target.target_path(self.base / "x.json", True), self.base / "x-playback-name.json")
        self.assertEqual(target.target_path(self.base / "x-playback-name.json", True), self.base / "x-playback-name.json")

    def test_lan_access_keeps_the_address_and_a_name_is_never_switched_back(self):
        self.assertEqual(target.connected(self.spec, audio_fixture())[1], VALUE)
        self.compose.write_text(json.dumps(by_name(installed())))
        self.assertEqual(target.connected(self.spec, local_audio())[1], NAMED, "already by name: unchanged")
        with self.assertRaisesRegex(ComposeError, "another playback agent"):
            target.connected(self.spec, audio_fixture())

    def test_a_fresh_installation_connects_by_name_at_once(self):
        self.compose.write_text(json.dumps(installed()))
        config, value = target.connected(self.spec, local_audio())
        self.assertEqual((value, config), (NAMED, by_name(installed())))


class ControllerSwitchTests(unittest.TestCase):
    def test_the_switch_keeps_its_own_copy_of_target_json(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base)
        folder = base / "musicpi"
        (folder / "evidence").mkdir(parents=True)
        (folder / "inventory.yaml").write_text(
            "all:\n  hosts:\n    musicpi:\n      ansible_host: 192.168.1.105\n      ansible_user: musicpi\n")
        connected = spec_fixture(compose="/etc/x/russound-compose-playback.json", require_playback=True)
        (folder / "target.json").write_text(json.dumps(connected))
        (folder / "target.json.before-playback").write_text("{}")  # from the first connection
        (folder / "audio.json").write_text(json.dumps(local_audio()))

        def run(argv, **kwargs):
            if argv[0] == "ssh":
                return Mock(returncode=0, stdout=json.dumps(
                    {"compose": "/etc/x/russound-compose-playback-name.json", "status": "installed"}), stderr="")
            return Mock(returncode=0)
        connect_playback.Connection("musicpi", base=base, run=run, say=lambda line: None).connect()
        self.assertEqual(json.loads((folder / "target.json").read_text())["compose"],
                         "/etc/x/russound-compose-playback-name.json")
        self.assertEqual(json.loads((folder / "target.json.before-agent-name").read_text()), connected)
        self.assertEqual((folder / "target.json.before-playback").read_text(), "{}", "the first copy stays")


class AudioAccessTests(unittest.TestCase):
    def test_the_access_mode_and_what_the_proxy_names(self):
        lan, local = audio_fixture()["agent"], local_audio()["agent"]
        self.assertEqual((audio.agent_access(lan), audio.proxy_names(lan), audio.proxy_url(lan)),
                         ("lan", ["192.168.1.105"], "https://192.168.1.105:8443"))
        self.assertEqual((audio.agent_access(local), audio.proxy_names(local), audio.proxy_url(local)),
                         ("local", [AGENT_HOST, "192.168.1.105"], "https://mpdrussoundpi-agent:8443"))
        self.assertEqual(audio.specification(local_audio())["agent"]["access"], "local")
        bad = local_audio()
        bad["agent"]["access"] = "internet"
        with self.assertRaisesRegex(AudioError, "access local or lan"):
            audio.specification(bad)
        self.assertEqual(AGENT_HOST, audio.AGENT_HOST, "one name for both sides")

    def test_the_proxy_site_answers_the_name_and_the_address(self):
        content = audio.caddyfile([AGENT_HOST, "192.168.1.105"], ["172.18.0.0/16", "127.0.0.1/32"], "c", "k").decode()
        self.assertIn("https://mpdrussoundpi-agent:8443, https://192.168.1.105:8443 {", content)
        self.assertIn("remote_ip 172.18.0.0/16 127.0.0.1/32", content)
        self.assertIn("https://192.168.1.105:8443 {", audio.caddyfile("192.168.1.105", [], "c", "k").decode())

    def test_the_health_check_reaches_the_name_over_loopback(self):
        with patch.object(audio, "_loopback_health", return_value=True) as loopback:
            self.assertTrue(audio.agent_health("https://mpdrussoundpi-agent:8443", "t", Path("ca"), "musicpi"))
        loopback.assert_called_once_with("t", Path("ca"), "musicpi")

    @unittest.skipUnless(shutil.which("openssl"), "openssl required")
    def test_an_address_only_certificate_is_replaced_for_local_access(self):
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, directory)

        def make(name, alternative):
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout",
                            str(directory / (name + ".key")), "-out", str(directory / (name + ".crt")),
                            "-days", "3650", "-subj", "/CN=x", "-addext", "subjectAltName=" + alternative,
                            "-addext", "basicConstraints=critical,CA:TRUE"], check=True, capture_output=True)
            return directory / (name + ".crt"), directory / (name + ".key")

        def runner(argv):
            result = subprocess.run(argv, capture_output=True, text=True)
            return result.returncode, result.stdout + result.stderr
        old, named = make("old", "IP:192.168.1.105"), make("named", f"DNS:{AGENT_HOST},IP:192.168.1.105")
        deployment = Mock(agent=local_audio()["agent"], run=runner)
        check = audio.AudioDeployment._check_certificate
        self.assertTrue(check(deployment, *old, allow_missing_name=True), "replaced, not refused")
        with self.assertRaisesRegex(AudioError, "does not name mpdrussoundpi-agent"):
            check(deployment, *old)
        self.assertFalse(check(deployment, *named))
        self.assertFalse(check(Mock(agent=audio_fixture()["agent"], run=runner), *old), "lan keeps it")


if __name__ == "__main__":
    unittest.main()
