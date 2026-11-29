"""Installer part 2, A5: the playback connection as the third named layout addition.

tool.deployment_compose (layout_changes), tool.deployment_playback_connect (on the Pi),
tool.connect_playback (on the controller) and the operator's unchanged-pin gate.
"""

import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from tool import connect_playback, deployment_baseline as baseline, deployment_playback_connect as target
from tool.deployment_audio import AudioError
from tool.deployment_compose import (
    PLAYBACK_AGENTS, ComposeError, layout_changes, playback_agents_value, playback_connection,
)
from test_deployment_baseline import rendered, spec_fixture

IMAGES = {"web": "registry.example/web@sha256:" + "a" * 64, "ser2net": "registry.example/ser2net@sha256:" + "b" * 64}
VALUE = playback_agents_value("musicpi", "192.168.1.105")


def installed():
    """The Compose input of a fresh installation: rendered plus the HTTPS layout and updater mount."""
    return baseline.with_additions(rendered(IMAGES))


def with_agents(config, value=VALUE):
    result = copy.deepcopy(config)
    result["services"]["russound-web"]["environment"][PLAYBACK_AGENTS] = value
    return result


def audio_fixture(**web):
    return {"schema_version": 2, "deployment": "russound-audio", "user": "musicpi",
            "agent": {"id": "musicpi", "proxy_host": "192.168.1.105"},
            "web": {"project": "russound", "secrets_dir": "/srv/russound/secrets", "uid": 1000, "gid": 1000, **web}}


class PlaybackLayoutTests(unittest.TestCase):
    def test_the_value_is_exactly_one_agent_behind_its_proxy(self):
        self.assertEqual(playback_connection(VALUE), ("musicpi", "https://192.168.1.105:8443"))
        self.assertEqual(json.loads(VALUE)[0]["token_file"], "/run/secrets/musicpi-playback-token")
        for other in (VALUE.replace("8443", "8444"), VALUE.replace("/run/secrets/musicpi-proxy", "/data/x"),
                      VALUE.replace("192.168.1.105", "musicpi.local"), "[" + VALUE[1:-1] + "," + VALUE[1:-1] + "]",
                      json.dumps(json.loads(VALUE), indent=1), "", "not json"):
            with self.subTest(other=other):
                self.assertIsNone(playback_connection(other))

    def test_the_connection_is_the_third_named_layout_addition(self):
        before = installed()
        layout, texts = layout_changes(before, with_agents(before))
        self.assertEqual(texts, ["connects the web app to the playback agent musicpi at https://192.168.1.105:8443"])
        self.assertEqual(layout, with_agents(before))

    def test_only_from_empty_to_exactly_that_value(self):
        before = installed()
        connected = with_agents(before)
        self.assertIsNone(layout_changes(connected, with_agents(before, VALUE.replace("105", "106"))),
                          "changing a connected agent is not an addition")
        self.assertIsNone(layout_changes(connected, before), "removing it is not an addition")
        self.assertIsNone(layout_changes(before, with_agents(before, VALUE.replace("8443", "8444"))))
        extra = with_agents(before)
        extra["services"]["russound-web"]["environment"]["RUSSOUND_DEBUG"] = "true"
        self.assertIsNone(layout_changes(before, extra), "nothing else may change with it")

    def test_it_may_arrive_with_the_earlier_additions(self):
        bare = rendered(IMAGES)
        layout, texts = layout_changes(bare, with_agents(installed()))
        self.assertEqual(len(texts), 3)


class TargetConnectTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.compose = self.base / "russound-compose.json"
        self.compose.write_text(json.dumps(installed()))
        self.compose.chmod(0o600)
        self.spec = spec_fixture(compose=str(self.compose))

    def test_the_connected_input_differs_only_by_the_agent(self):
        config, value = target.connected(self.spec, audio_fixture())
        self.assertEqual(value, VALUE)
        self.assertEqual(config, with_agents(installed()))
        self.assertEqual(target.target_path(self.compose), self.base / "russound-compose-playback.json")
        self.assertEqual(target.target_path(self.base / "x-playback.json"), self.base / "x-playback.json")

    def test_refusals(self):
        with self.assertRaisesRegex(AudioError, "names no agent"):
            target.connected(self.spec, {"schema_version": 1, "deployment": "russound-audio", "user": "musicpi"})
        for change in ({"uid": 1001}, {"secrets_dir": "/srv/other/secrets"}, {"project": "other"}):
            with self.subTest(change=change), self.assertRaisesRegex(ComposeError, "differs from the target"):
                target.connected(self.spec, audio_fixture(**change))
        self.compose.write_text(json.dumps(with_agents(installed(), VALUE.replace("105", "106"))))
        with self.assertRaisesRegex(ComposeError, "another playback agent"):
            target.connected(self.spec, audio_fixture())

    def test_connect_writes_beside_and_checks_the_secrets(self):
        with patch.object(target, "validate_runtime_files") as runtime, \
                patch.object(target, "install", return_value="installed") as install:
            result = target.connect(self.spec, audio_fixture())
        self.assertEqual(result, {"compose": str(self.base / "russound-compose-playback.json"), "status": "installed"})
        spec, environment = runtime.call_args.args
        self.assertIs(spec["require_playback"], True)
        self.assertEqual(environment, {PLAYBACK_AGENTS: VALUE})
        self.assertEqual(install.call_args.args, (self.base / "russound-compose-playback.json",
                                                  with_agents(installed())))
        self.compose.write_text(json.dumps(with_agents(installed())))
        with patch.object(target, "validate_runtime_files"), patch.object(target, "install") as install:
            self.assertEqual(target.connect(self.spec, audio_fixture())["status"], "connected")
        install.assert_not_called()


class ControllerConnectTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.folder = self.base / "musicpi"
        (self.folder / "evidence").mkdir(parents=True)
        (self.folder / "inventory.yaml").write_text(
            "all:\n  hosts:\n    musicpi:\n      ansible_host: 192.168.1.105\n      ansible_user: musicpi\n")
        (self.folder / "target.json").write_text(json.dumps(spec_fixture()))
        (self.folder / "audio.json").write_text(json.dumps(audio_fixture()))
        self.calls = []

    def fake(self, compose="/etc/mpdrussoundpi-deploy/russound-compose-playback.json", failing=None):
        def run(argv, **kwargs):
            self.calls.append((argv, kwargs))
            if argv[0] == "ssh":
                return Mock(returncode=0, stdout=json.dumps({"compose": compose, "status": "installed"}), stderr="")
            return Mock(returncode=1 if failing and failing in " ".join(argv) else 0)
        return run

    def test_the_four_steps_in_order(self):
        connection = connect_playback.Connection("musicpi", base=self.base, run=self.fake(), say=lambda line: None)
        connection.connect()
        ssh, updater, deploy = (call[0] for call in self.calls)
        self.assertEqual(json.loads(self.calls[0][1]["input"])["audio"], audio_fixture())
        self.assertIn("tool.deployment_playback_connect", ssh[-1])
        self.assertIn("sudo -n", ssh[-1])
        self.assertTrue(updater[-3].startswith("updater_target_spec="))
        self.assertEqual(updater[-1], f"updater_audio_spec={self.folder / 'audio.json'}", "audio updates (A6c)")
        self.assertEqual(deploy[2:4], ["tool.deployment_operator", "deploy"])
        self.assertNotIn("--selection", deploy, "the committed images stay")
        spec = json.loads((self.folder / "target.json").read_text())
        self.assertEqual((spec["compose"], spec["require_playback"]),
                         ("/etc/mpdrussoundpi-deploy/russound-compose-playback.json", True))
        self.assertEqual(json.loads((self.folder / "target.json.before-playback").read_text()), spec_fixture())
        self.assertEqual((self.folder / "target.json").stat().st_mode & 0o777, 0o600)

    def test_a_rerun_continues_and_never_replaces_the_kept_copy(self):
        connection = connect_playback.Connection("musicpi", base=self.base, run=self.fake(failing="deployment_operator"),
                                                 say=lambda line: None)
        with self.assertRaisesRegex(connect_playback.ConnectError, "update did not complete"):
            connection.connect()
        self.calls.clear()
        connect_playback.Connection("musicpi", base=self.base, run=self.fake(), say=lambda line: None).connect()
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(json.loads((self.folder / "target.json.before-playback").read_text()), spec_fixture())
        (self.folder / "target.json").write_text(json.dumps(spec_fixture()))  # someone restored the old one
        with self.assertRaisesRegex(connect_playback.ConnectError, "earlier attempt"):
            connect_playback.Connection("musicpi", base=self.base, run=self.fake(), say=lambda line: None).connect()

    def test_a_missing_audio_specification_stops_before_anything(self):
        (self.folder / "audio.json").unlink()
        with self.assertRaisesRegex(connect_playback.ConnectError, "audio.json is missing"):
            connect_playback.Connection("musicpi", base=self.base, run=self.fake(), say=lambda line: None)


class OperatorGateTests(unittest.TestCase):
    def test_a_layout_change_with_the_same_images_is_not_an_unchanged_pin(self):
        from tool import deployment_operator as operator
        compose = Mock(layout_change="connects the web app to the playback agent musicpi at https://x:8443")
        compose.unchanged_images.side_effect = AssertionError("must not be asked")
        compose.runner.side_effect = RuntimeError("runner reached")
        store = Mock()
        store.status.return_value = {"deployments": {"russound": {"committed": {
            "selection": {"candidate": {"kind": "registry"}}}}}}
        channel = Mock()
        channel.receive.return_value = {"action": "deploy", "spec": {"deployment": "russound"}, "selection": None,
                                        "operation": "11111111-2222-4333-8444-555555555555", "update": False}
        with patch.object(operator, "StateStore", return_value=store), \
                patch.object(operator, "candidate"), \
                patch.object(operator, "ComposeDeployment", return_value=compose):
            with self.assertRaisesRegex(RuntimeError, "runner reached"):
                operator.serve(channel, {"state": Path("/x"), "incoming": Path("/y")})


if __name__ == "__main__":
    unittest.main()
