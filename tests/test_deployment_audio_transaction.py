"""Installer part 2, A1 and A3: the reviewed audio transaction and its recovery (tool/deployment_audio.py).

The Pi is simulated: a systemctl/loginctl double for root, and an audio-user double whose
generators write marked files like ``audio-setup`` and ``mpd-setup`` do.
"""

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from mpdrussoundpi.russound.lib.mpdownership import CONTROL_UNITS, MARKER
from tool import deployment_audio as audio
from tool import deployment_backup
from tool.deployment_channel import Channel, ChannelError
from tool.deployment_compose import paths
from tool.deployment_state import AUDIO_CANDIDATE, StateError, StateStore, candidate

ROOT = Path(__file__).resolve().parents[1]
REVISION = "a" * 40


class FakePi:
    """Units, enablement, lingering and the generators, as far as the transaction can see them."""

    def __init__(self, test, home, system, tools):
        self.test, self.home, self.system, self.tools = test, home, system, tools
        self.states: dict[str, str] = {}
        self.enabled: set[str] = set()
        self.system_states: dict[str, str] = {}
        self.system_enabled: set[str] = set()
        self.web_running = True
        self.nft_table = False
        self.calls: list[list[str]] = []
        self.user_calls: list[list[str]] = []
        self.global_enabled = "enabled"
        self.distribution = "inactive"
        self.revision = REVISION
        self.once = 0
        self.fail: str | None = None
        self.generation = 0

    def run(self, argv):
        self.calls.append(argv)
        if argv[:2] == ["git", "-C"]:
            return 0, self.revision + "\n"
        if argv[0] == "docker":
            return self.docker(argv)
        if argv[0] == "openssl":
            return self.openssl(argv)
        if argv[0].endswith("caddy") or argv[0] == "systemd-analyze":
            return 0, ""
        if argv[0].endswith("nft"):
            return (0, "") if self.nft_table else (1, "")
        if argv[0] == "loginctl":
            linger = self.system / "var/lib/systemd/linger" / argv[2]
            linger.parent.mkdir(parents=True, exist_ok=True)
            linger.write_text("")
            return 0, ""
        names = [arg for arg in argv if arg.endswith((".service", ".socket", ".slice"))]
        if argv[:2] == ["systemctl", "start"] and argv[2].startswith("user@"):
            bus = self.system / "run/user" / argv[2][5:-8] / "bus"
            bus.parent.mkdir(parents=True, exist_ok=True)
            bus.write_text("")
            return 0, ""
        if "--global" in argv:
            return 0, "\n".join(self.global_enabled for _ in names) + "\n"
        if "--user" not in argv:  # system units
            if "is-active" in argv:
                return 0, "\n".join(self.distribution if name.startswith("mpd.") else
                                    self.system_states.get(name, "inactive") for name in names) + "\n"
            if "is-enabled" in argv:
                return 0, "\n".join("enabled" if name in self.system_enabled else "disabled"
                                    for name in names) + "\n"
            if "enable" in argv:
                self.system_enabled.update(names)
            if "disable" in argv:
                self.system_enabled.difference_update(names)
            if "start" in argv or "restart" in argv:
                self.system_states.update(dict.fromkeys(names, "active"))
                if "mpdrussoundpi-egress.service" in names:
                    self.nft_table = True
            if "stop" in argv:
                self.system_states.update(dict.fromkeys(names, "inactive"))
            return 0, ""
        if "show" in argv:
            return 0, "\n".join("mpdstreams.slice" if (self.home / ".config/systemd/user" / f"{name}.d/50-egress.conf")
                                .exists() else "app.slice" for name in names) + "\n"
        if "is-active" in argv:
            return 0, "\n".join(self.states.get(name, "inactive") for name in names) + "\n"
        if "is-enabled" in argv:
            return 0, "\n".join("enabled" if name in self.enabled else "disabled" for name in names) + "\n"
        if "enable" in argv:
            self.enabled.update(names)
        if "disable" in argv:
            self.enabled.difference_update(names)
        if "start" in argv or "--now" in argv or "restart" in argv:
            self.states.update(dict.fromkeys(names, "active"))
        if "stop" in argv:
            self.states.update(dict.fromkeys(names, "inactive"))
        return 0, ""

    def docker(self, argv):
        if argv[1] == "ps":
            return 0, "abc123\n" if self.web_running else ""
        if argv[1] == "inspect":
            return 0, json.dumps([{"NetworkSettings": {"Networks": {"russound_default": {}}}}])
        return 0, json.dumps([{"IPAM": {"Config": [{"Subnet": "172.18.0.0/16", "Gateway": "172.18.0.1"}]}}])

    def openssl(self, argv):
        if argv[1] == "req":
            self.write(Path(argv[argv.index("-keyout") + 1]), "private key\n", 0o600)
            self.write(Path(argv[argv.index("-out") + 1]), "certificate for " + argv[argv.index("-subj") + 1] + "\n")
            return 0, ""
        if "-modulus" in argv:
            return 0, "Modulus=ABCDEF\n"
        return 0, ""

    def write(self, path, text, mode=0o644):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)

    def outputs(self, config):
        return [entry["id"] for entry in json.loads(Path(config).read_text())["outputs"]]

    def run_user(self, argv):
        self.user_calls.append(argv)
        name = Path(argv[0]).name
        if self.fail and self.fail in " ".join(argv):
            return 1, ""
        if argv[:2] == ["mv", "-T"]:  # GNU only; the Pi has it, macOS does not
            os.rename(argv[2], argv[3])
            return 0, ""
        if argv[0] in ("mkdir", "install"):
            return subprocess.run(argv, capture_output=True, text=True).returncode, ""
        if argv[0] == "git":
            if "clone" in argv:
                Path(argv[-1]).mkdir()
            if "rev-parse" in argv:
                return 0, self.revision + "\n"
            return 0, ""
        if argv[1:3] == ["-m", "venv"]:
            Path(argv[3], "bin").mkdir(parents=True)
            return 0, ""
        if "--help" in argv or name == "pip":
            return 0, ""
        self.generation += 1
        stamp = f"generation {self.generation}\n"
        if name == "audio-setup":
            for item in audio.layout(self.home, "musicpi", []):
                if item.component == "pipewire":
                    self.write(item.path, item.marker + stamp)
        elif name == "mpd-setup" and "--install" in argv:
            units = self.home / ".config/systemd/user"
            for output in self.outputs(argv[-1]):
                self.write(self.home / ".config/mpd" / f"mpd_{output}.conf", MARKER + stamp)
                self.write(units / f"mpd_{output}.service", MARKER + stamp)
            for unit in CONTROL_UNITS:
                self.write(units / unit, MARKER + stamp)
        elif name == "mpd-setup" and "--restart" in argv:
            self.states.update({f"mpd_{output}.service": "active" for output in self.outputs(argv[-1])})
        elif name == "mpd-supervisor" and "--initialize" in argv:
            state = self.home / ".local/state/mpdrussoundpi/playback.json"
            if not state.exists():
                self.write(state, "{}\n", 0o600)
        elif name == "mpd-supervisor" and "--once" in argv:
            return self.once, ""
        return 0, ""

    def answers(self, port):
        config = json.loads((self.home / ".config/mpdrussoundpi/config.json").read_text())
        output = next(entry["id"] for entry in config["outputs"] if entry["port"] == port)
        return self.states.get(f"mpd_{output}.service") == "active"


class TransactionFixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name).resolve()
        self.home, self.system, self.tools = base / "home", base / "root", base / "tools"
        for path in (self.home, self.system):
            path.mkdir()
        seed = self.tools / audio.SEED
        seed.parent.mkdir(parents=True)
        shutil.copy(ROOT / audio.SEED, seed)
        operations = base / "operations"
        operations.mkdir(mode=0o700)
        self.storage = paths(operations)
        self.pi = FakePi(self, self.home, self.system, self.tools)
        self.config = self.home / ".config/mpdrussoundpi/config.json"
        self.spec = {"schema_version": 1, "deployment": "russound-audio", "user": "musicpi"}
        for relative in audio.EGRESS_SOURCES:
            target = self.tools / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / relative, target)
        for binary in (audio.CADDY, audio.NFT, "/usr/bin/openssl"):
            self.pi.write(self.system / binary.lstrip("/"), "#!/bin/sh\n", 0o755)
        for directory in ("etc/caddy", "etc/systemd/system", "etc/NetworkManager", "usr/local/lib", "var/lib/caddy",
                          "srv/russound"):
            (self.system / directory).mkdir(parents=True, exist_ok=True)
        (self.system / "srv/russound/secrets").mkdir(mode=0o700)
        self.pi.write(self.system / "etc/resolv.conf", "# Generated by NetworkManager\nnameserver 192.168.1.1\n"
                      "nameserver fe80::1%eth0\n")
        self.health_calls = []
        self.offhost_calls = []
        if not hasattr(os, "listxattr"):
            metadata = patch.object(deployment_backup.os, "listxattr", return_value=[], create=True)
            metadata.start()
            self.addCleanup(metadata.stop)

    def deployment(self, operation=None, revision=REVISION, **changes):
        options = dict(run=self.pi.run, run_user=self.pi.run_user, tools=self.tools, system_root=self.system,
                       account=(os.getuid(), os.getgid(), self.home), caddy=(os.getuid(), os.getgid()),
                       system_owner=os.getuid(), system_group=os.getgid(), answers=self.pi.answers,
                       free=lambda port: True,
                       health=self.health, sleep=lambda seconds: None)
        options.update(changes)
        return audio.AudioDeployment(self.spec, revision, self.storage, operation=operation or str(uuid4()),
                                     **options)

    def health(self, url, token, cafile, agent_id):
        self.health_calls.append((url, token, cafile))
        self.assertEqual(agent_id, "musicpi")
        return (self.pi.states.get("mpdrussoundpi-playback-agent.service") == "active"
                and self.pi.system_states.get("mpdrussoundpi-playback-agent-proxy.service") == "active"
                and bool(token) and cafile.exists())

    def with_agent(self):
        self.spec = {**self.spec, "schema_version": 2,
                     "agent": {"id": "musicpi", "proxy_host": "192.168.1.105"},
                     "web": {"project": "russound", "secrets_dir": "/srv/russound/secrets",
                             "uid": os.getuid(), "gid": os.getgid()}}

    def offhost(self, backup):
        self.offhost_calls.append(backup)
        audio.recovery_assets(backup.path, backup.operation, backup.manifest_sha256)

    def approve(self, review):
        self.reviews.append(review)
        return review["digest"]

    def execute(self, target, offhost=None):
        self.reviews = []
        return target.execute(self.approve, offhost or self.offhost)

    def store(self):
        return StateStore(self.storage["state"], owner_uid=os.getuid()).status()

    def install(self):
        return self.execute(self.deployment())


class AudioTransactionTests(TransactionFixture):
    def test_a_first_install_seeds_activates_checks_and_commits(self):
        result = self.install()
        self.assertEqual(result["event"], "complete")
        self.assertEqual(result["required"], {"units": "passed", "mpd": "passed", "routes": "passed"})
        plan = self.reviews[0]["plan"]
        self.assertEqual((plan["kind"], plan["mode"], plan["action"]),
                         ("audio-activation-review", "first-install", "activate"))
        self.assertEqual(plan["revision"], REVISION)
        self.assertEqual(plan["components"]["configuration"]["create"], [str(self.config)])
        self.assertIn("reference hardware profile", plan["components"]["configuration"]["seed"])
        self.assertEqual(plan["untouched"], ["agent", "proxy", "egress", "docker", "packages"])
        self.assertNotIn("agent", plan)
        self.assertIs(plan["automatic_rollback"], False)
        self.assertEqual(self.config.read_bytes(), (ROOT / audio.SEED).read_bytes())
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.assertTrue((self.system / "var/lib/systemd/linger/musicpi").exists())
        self.assertEqual(self.pi.enabled, set(CONTROL_UNITS))
        for unit in ("mpd_stereo_front.service", *CONTROL_UNITS):
            self.assertEqual(self.pi.states[unit], "active")
        committed = self.store()["deployments"]["russound-audio"]["committed"]
        self.assertEqual(committed["selection"]["candidate"]["kind"], AUDIO_CANDIDATE)
        self.assertEqual(len(self.offhost_calls), 1, "a first install still has a backup: its record")
        found = audio.recovery_assets(self.offhost_calls[0].path, self.offhost_calls[0].operation,
                                      self.offhost_calls[0].manifest_sha256)
        self.assertIn(str(self.config), found["record"]["absent"])
        self.assertEqual(found["record"]["sources"], {})
        staged = self.home / audio.CANDIDATES / REVISION
        self.assertTrue((staged / "venv/bin").is_dir())
        clone = next(call for call in self.pi.user_calls if "clone" in call)
        self.assertIn(f"GIT_CONFIG_GLOBAL={self.tools / audio.SAFE_GITCONFIG}", clone,
                      "the tooling checkout belongs to root")
        shipped = (ROOT / audio.SAFE_GITCONFIG).read_text()
        for path in (audio.TOOLS, audio.TOOLS / ".git"):
            self.assertIn(f"directory = {path}\n", shipped)
        once = [call for call in self.pi.user_calls if "--once" in call]
        supervisor = next(i for i, call in enumerate(self.pi.calls) if "mpd_playback_supervisor.service" in call
                          and "--now" in call)
        self.assertTrue(once, "routes and gains are verified")
        self.assertGreater(supervisor, 0)

    def test_declined_changes_nothing(self):
        target = self.deployment()
        with self.assertRaisesRegex(audio.AudioError, "declined"):
            target.execute(lambda review: None, self.offhost)
        self.assertFalse(self.config.exists())
        self.assertFalse((self.home / audio.CANDIDATES).exists())
        self.assertEqual(self.store()["reservation"], None)
        self.assertEqual(list(self.storage["assets"].iterdir()), [])

    def test_a_change_after_the_review_refuses(self):
        def approve(review):
            self.pi.write(self.config, (ROOT / audio.SEED).read_text(), 0o600)
            return review["digest"]
        with self.assertRaisesRegex(audio.AudioError, "changed after"):
            self.deployment().execute(approve, self.offhost)
        self.assertEqual(self.store()["reservation"], None)

    def test_missing_prerequisites_refuse_before_the_review(self):
        cases = {
            "PipeWire is not installed": lambda: setattr(self.pi, "global_enabled", "disabled"),
            "distribution's mpd": lambda: setattr(self.pi, "distribution", "active"),
            "tooling is not at the requested revision": lambda: setattr(self.pi, "revision", "b" * 40),
            "lacks the MPDRussoundPi ownership marker": lambda: self.pi.write(
                self.home / ".config/systemd/user/mpd_meta_control.service", "[Unit]\n"),
        }
        for message, prepare in cases.items():
            with self.subTest(message):
                self.setUp()
                prepare()
                with self.assertRaisesRegex(audio.AudioError, message):
                    self.deployment().execute(lambda review: self.fail("no review"), self.offhost)
        self.setUp()
        with self.assertRaisesRegex(audio.AudioError, "port 6602"):
            self.deployment(free=lambda port: port != 6602).preflight()

    def test_the_same_revision_and_configuration_only_checks(self):
        self.install()
        before = len(self.pi.user_calls)
        result = self.execute(self.deployment())
        self.assertEqual(result["event"], "unchanged")
        self.assertEqual(self.reviews[0]["plan"]["action"], "verify-unchanged")
        self.assertEqual(self.reviews[0]["plan"]["units"]["stop"], [])
        self.assertEqual(len(self.pi.user_calls), before, "nothing regenerated or restarted")

    def test_a_failed_staging_is_moved_aside_before_anything_stops(self):
        operation = str(uuid4())
        self.pi.fail = "pip"
        with self.assertRaisesRegex(audio.AudioError, "Installing the audio code"):
            self.execute(self.deployment(operation))
        root = self.home / audio.CANDIDATES
        self.assertEqual([path.name for path in root.iterdir()], [f"{REVISION}.failed-{operation}"])
        self.assertEqual(self.store()["reservation"], None)


class AudioRecoveryTransactionTests(TransactionFixture):
    def update(self, offhost=None):
        """An update after a first install: the configuration changed, so everything is regenerated."""
        config = json.loads(self.config.read_text())
        config["outputs"][0]["label"] = "Front (changed)"
        self.config.write_text(json.dumps(config))
        operation = str(uuid4())
        return operation, self.deployment(operation)

    def test_a_failed_update_is_recovered_from_the_offhost_backup(self):
        self.install()
        committed = self.store()["deployments"]["russound-audio"]["committed"]
        unit = self.home / ".config/systemd/user/mpd_stereo_front.service"
        before = unit.read_text()
        operation, target = self.update()
        self.pi.once = 1
        with self.assertRaisesRegex(audio.AudioError, "Routes and gains"):
            self.execute(target)
        plan = self.reviews[0]["plan"]
        self.assertEqual(plan["mode"], "update")
        self.assertEqual(plan["units"]["stop"][:1], ["mpd_meta_control.service"])
        self.assertNotEqual(unit.read_text(), before, "the update regenerated the unit")
        pending = self.store()["deployments"]["russound-audio"]["pending"]
        self.assertEqual(pending["phase"], "backup-complete")
        backup = self.offhost_calls[-1]
        result = audio.audio_recover(self.storage, "russound-audio", operation, backup.path,
                                     backup.manifest_sha256, lambda review: review["digest"], run=self.pi.run,
                                     system_root=self.system, system_owner=os.getuid())
        self.assertEqual(result["event"], "recovered")
        self.assertEqual(unit.read_text(), before, "the backed-up unit is back")
        self.assertTrue(Path(f"{unit}.failed-{result['recovery']}").exists(), "the failed one is kept")
        record = self.store()["deployments"]["russound-audio"]
        self.assertIsNone(record["pending"])
        self.assertEqual(record["committed"], committed, "the first install stays the committed state")
        self.assertEqual(self.pi.states["mpd_playback_supervisor.service"], "active", "what ran before runs again")
        self.assertEqual(self.pi.enabled, set(CONTROL_UNITS))

    def test_a_failure_before_the_backup_boundary_restarts_what_ran(self):
        self.install()
        operation, target = self.update()
        def lost(backup):
            raise ChannelError("connection lost")
        with self.assertRaises(ChannelError):
            self.execute(target, lost)
        self.assertEqual(self.pi.states["mpd_stereo_front.service"], "inactive", "stopped for the backup")
        with self.assertRaisesRegex(audio.AudioError, "pending"):
            audio.audio_recover(self.storage, "russound-audio", str(uuid4()), None, None,
                                lambda review: review["digest"], run=self.pi.run, system_root=self.system)
        result = audio.audio_recover(self.storage, "russound-audio", operation, None, None,
                                     lambda review: review["digest"], run=self.pi.run, system_root=self.system,
                                     system_owner=os.getuid())
        self.assertEqual((result["event"], result["restored"]), ("recovered", []))
        self.assertEqual(self.pi.states["mpd_stereo_front.service"], "active")
        self.assertIsNone(self.store()["deployments"]["russound-audio"]["pending"])

    def test_after_apply_started_recovery_needs_the_backup(self):
        self.install()
        operation, target = self.update()
        self.pi.once = 1
        with self.assertRaises(audio.AudioError):
            self.execute(target)
        with self.assertRaisesRegex(audio.AudioError, "off-host backup"):
            audio.audio_recover(self.storage, "russound-audio", operation, None, None,
                                lambda review: review["digest"], run=self.pi.run, system_root=self.system)

    def test_a_declined_recovery_changes_nothing(self):
        self.install()
        operation, target = self.update()
        self.pi.once = 1
        with self.assertRaises(audio.AudioError):
            self.execute(target)
        backup = self.offhost_calls[-1]
        with self.assertRaisesRegex(audio.AudioError, "declined"):
            audio.audio_recover(self.storage, "russound-audio", operation, backup.path, backup.manifest_sha256,
                                lambda review: None, run=self.pi.run, system_root=self.system,
                                system_owner=os.getuid())
        self.assertIsNotNone(self.store()["deployments"]["russound-audio"]["pending"])


class AudioAgentTransactionTests(TransactionFixture):
    """A4: the agent with its token, the TLS proxy and the egress filter in the same transaction."""

    def setUp(self):
        super().setUp()
        self.with_agent()

    def test_a_first_install_activates_the_agent_proxy_and_egress(self):
        result = self.install()
        self.assertEqual(result["required"], {"units": "passed", "mpd": "passed", "routes": "passed",
                                              "agent": "passed", "egress": "passed"})
        plan = self.reviews[0]["plan"]
        self.assertEqual(plan["untouched"], ["docker", "packages"])
        self.assertEqual(plan["agent"]["allowed_sources"], ["172.18.0.0/16", "192.168.1.105/32"])
        self.assertEqual(plan["agent"]["egress_resolvers"], ["192.168.1.1"], "IPv6 link-local is skipped")
        self.assertEqual(plan["agent"]["certificate"], "create")
        self.assertEqual(plan["units"]["start"][-3:], ["mpdrussoundpi-egress.service",
                                                       "mpdrussoundpi-playback-agent.service",
                                                       "mpdrussoundpi-playback-agent-proxy.service"])
        token = self.home / ".config/mpdrussoundpi-agent/token"
        self.assertEqual(token.stat().st_mode & 0o777, 0o600)
        self.assertGreaterEqual(len(token.read_text().strip()), 32)
        units = self.home / ".config/systemd/user"
        unit = (units / "mpdrussoundpi-playback-agent.service").read_text()
        self.assertIn("--agent-id musicpi", unit)
        self.assertIn("--operations-db", unit)
        self.assertIn(str(self.home / audio.CANDIDATES / REVISION / "venv/bin/playback-agent"), unit)
        for output in ("stereo_front", "stereo_centerlfe", "stereo_rear"):
            self.assertTrue((units / f"mpd_{output}.service.d/50-egress.conf").read_text()
                            .startswith(audio.EGRESS_MARKER))
        self.assertTrue((units / "mpdstreams.slice").exists())
        egress = (self.system / "etc/systemd/system/mpdrussoundpi-egress.service").read_text()
        self.assertIn("--user musicpi", egress)
        self.assertIn("--resolv-conf /etc/resolv.conf", egress, "the announced resolvers, read at each start")
        self.assertNotIn("--resolver", egress, "no resolver fixed at install time")
        hook = self.system / "etc/NetworkManager/dispatcher.d/90-mpdrussoundpi-egress"
        self.assertEqual(hook.stat().st_mode & 0o777, 0o755)
        self.assertIn("try-restart mpdrussoundpi-egress.service", hook.read_text())
        self.assertIn("dns-change", hook.read_text())
        self.assertEqual((self.system / "usr/local/lib/mpdrussoundpi-egress/mpdrussoundpi/russound/playbackegress.py")
                         .read_bytes(), (ROOT / "mpdrussoundpi/russound/playbackegress.py").read_bytes())
        caddy = (self.system / "etc/caddy/mpdrussoundpi-playback-agent.Caddyfile").read_text()
        self.assertIn("https://192.168.1.105:8443", caddy)
        self.assertIn("remote_ip 172.18.0.0/16 192.168.1.105/32", caddy)
        self.assertIn("/v1/outputs/*/operations", caddy)
        secrets = self.system / "srv/russound/secrets"
        self.assertEqual((secrets / "musicpi-playback-token").read_bytes(), token.read_bytes())
        self.assertEqual((secrets / "musicpi-proxy.crt").read_text(), "certificate for /CN=192.168.1.105\n")
        self.assertEqual((secrets / "musicpi-playback-token").stat().st_mode & 0o777, 0o400)
        self.assertEqual(self.pi.enabled, {*CONTROL_UNITS, "mpdrussoundpi-playback-agent.service"})
        self.assertEqual(self.pi.system_enabled, {"mpdrussoundpi-egress.service",
                                                  "mpdrussoundpi-playback-agent-proxy.service"})
        url, sent, cafile = self.health_calls[-1]
        self.assertEqual((url, sent), ("https://192.168.1.105:8443", token.read_text().strip()))
        # Egress before MPD starts, so no instance runs outside the protected slice.
        egress_start = next(i for i, call in enumerate(self.pi.calls) if call[:2] == ["systemctl", "restart"]
                            and "mpdrussoundpi-egress.service" in call)
        meta_start = next(i for i, call in enumerate(self.pi.calls) if "mpd_meta_control.service" in call
                          and "--now" in call)
        self.assertLess(egress_start, meta_start)

    def test_a_second_run_with_nothing_changed_only_checks_and_keeps_the_token(self):
        self.install()
        token = (self.home / ".config/mpdrussoundpi-agent/token").read_text()
        result = self.execute(self.deployment())
        self.assertEqual(result["event"], "unchanged")
        self.assertEqual(self.reviews[0]["plan"]["agent"]["certificate"], "keep")
        config = json.loads(self.config.read_text())
        config["outputs"][1]["label"] = "Center (changed)"
        self.config.write_text(json.dumps(config))
        self.execute(self.deployment())
        self.assertEqual(self.reviews[0]["plan"]["action"], "activate")
        self.assertIn(str(self.home / ".config/mpdrussoundpi-agent"), self.reviews[0]["plan"]["components"]["agent"]["keep"])
        self.assertEqual((self.home / ".config/mpdrussoundpi-agent/token").read_text(), token)

    def test_a_failed_first_install_with_the_agent_is_recovered(self):
        operation = str(uuid4())
        self.pi.once = 1
        with self.assertRaisesRegex(audio.AudioError, "Routes and gains"):
            self.execute(self.deployment(operation))
        self.assertTrue((self.system / "etc/systemd/system/mpdrussoundpi-egress.service").exists())
        self.assertIn("mpdrussoundpi-egress.service", self.pi.system_enabled)
        backup = self.offhost_calls[-1]
        result = audio.audio_recover(self.storage, "russound-audio", operation, backup.path,
                                     backup.manifest_sha256, lambda review: review["digest"], run=self.pi.run,
                                     system_root=self.system, system_owner=os.getuid())
        self.assertEqual(result["restored"], [])
        self.assertFalse((self.system / "etc/systemd/system/mpdrussoundpi-egress.service").exists())
        self.assertEqual(self.pi.system_enabled, set(), "enabled by the activation, disabled by the recovery")
        self.assertEqual(self.pi.enabled, set())
        self.assertFalse((self.home / ".config/systemd/user/mpd_stereo_front.service.d/50-egress.conf").exists())
        self.assertIsNone(self.store()["deployments"].get("russound-audio"))

    def test_missing_agent_prerequisites_refuse_before_the_review(self):
        cases = {
            "caddy": lambda: (self.system / "usr/bin/caddy").unlink(),
            "web app's container is not running": lambda: setattr(self.pi, "web_running", False),
            "Only one of the proxy certificate": lambda: self.pi.write(
                self.system / "etc/caddy/certs/mpdrussoundpi-playback-agent.crt", "x"),
            "secrets directory": lambda: (self.system / "srv/russound/secrets").rmdir(),
            "no IPv4 resolver": lambda: self.pi.write(self.system / "etc/resolv.conf", "nameserver ::1\n"),
        }
        for message, prepare in cases.items():
            with self.subTest(message):
                self.setUp()
                prepare()
                with self.assertRaisesRegex(audio.AudioError, message):
                    self.deployment().execute(lambda review: self.fail("no review"), self.offhost)
        self.setUp()
        with self.assertRaisesRegex(audio.AudioError, "proxy port 8443"):
            self.deployment(free=lambda port: port != 8443).preflight()

    def test_health_reads_the_agents_real_answer(self):
        """The agent answers ``status: "alive"`` (found on the fresh Pi: the check expected "ok")."""
        from unittest.mock import Mock
        from mpdrussoundpi.russound.lib import playbackagent
        token = "t" * 40
        observer = playbackagent.AgentObserver("unused.json", backend=Mock(
            configuration_snapshot=Mock(return_value=({}, (), "a" * 64))))
        self.addCleanup(observer.close)
        with patch.object(playbackagent, "PlaybackCollector"):
            client = playbackagent.create_app(observer, "musicpi", token).test_client()
            body = client.get("/v1/health", headers={"Authorization": "Bearer " + token}).data
        self.assertTrue(audio.healthy(body, "musicpi"))
        self.assertFalse(audio.healthy(body, "otherpi"), "another agent behind the proxy")
        self.assertFalse(audio.healthy(b'{"status": "ok", "agent_id": "musicpi"}', "musicpi"))
        self.assertFalse(audio.healthy(b"<html>", "musicpi"))

    def test_the_specification_checks_the_agent_and_web_fields(self):
        audio.specification(self.spec)
        for change in ({"agent": {"id": "musicpi", "proxy_host": "musicpi.local"}},
                       {"agent": {"id": "Music", "proxy_host": "192.168.1.105"}},
                       {"web": {**self.spec["web"], "secrets_dir": "/srv/../etc"}},
                       {"web": {**self.spec["web"], "uid": 0}},
                       {"schema_version": 1}):
            with self.subTest(change=change), self.assertRaises(audio.AudioError):
                audio.specification({**self.spec, **change})


class AudioStateAndOperatorTests(TransactionFixture):
    def test_the_audio_candidate_is_validated_and_skipped_by_image_cleanup(self):
        from tool import deployment_cleanup
        self.assertEqual(deployment_cleanup.AUDIO_CANDIDATE, AUDIO_CANDIDATE)
        good = {"kind": AUDIO_CANDIDATE, "revision": REVISION, "user": "musicpi", "config_sha256": "c" * 64}
        candidate(good)
        for bad in ({**good, "revision": "main"}, {**good, "user": "Root!"}, {**good, "extra": 1}):
            with self.subTest(bad=bad), self.assertRaises(StateError):
                candidate(bad)
        self.install()
        status = self.store()
        status["deployments"]["russound"] = {"pending": None, "committed": {"selection": {
            "candidate": {"images": {"web": {"index_digest": "sha256:" + "d" * 64}}}, "backup": None}}}
        keep = deployment_cleanup.keep_set(status, self.storage["assets"])
        self.assertEqual(set(keep.values()), {"committed version of russound"})

    def test_the_specification_names_only_the_deployment_and_the_user(self):
        audio.specification(self.spec)
        for bad in ({**self.spec, "extra": True}, {**self.spec, "user": "../x"}, {**self.spec, "deployment": "A"}):
            with self.subTest(bad=bad), self.assertRaises((audio.AudioError, StateError)):
                audio.specification(bad)

    def test_the_controller_checks_the_reviewed_audio_scope(self):
        from tool.deployment_operator import controller
        operation = str(uuid4())
        request = {"action": "audio-deploy", "spec": self.spec, "revision": REVISION, "operation": operation}
        plan = {"kind": "audio-activation-review", "operation": operation, "deployment": "russound-audio",
                "user": "musicpi", "revision": REVISION, "automatic_rollback": False,
                "scope": {"offhost_free_bytes_required": 1}}
        for change in ({"user": "pi"}, {"revision": "b" * 40}, {"kind": "native-deployment-review"},
                       {"automatic_rollback": True}):
            wire = io.BytesIO()
            Channel(io.BytesIO(), wire).send({"event": "review", "digest": "sha256:" + "a" * 64,
                                              "plan": {**plan, **change}})
            with self.subTest(change=change), self.assertRaisesRegex(ChannelError, "different audio"):
                controller(Channel(io.BytesIO(wire.getvalue()), io.BytesIO()), request, self.storage["evidence"],
                           lambda review: review["digest"])
        wire = io.BytesIO()
        target = Channel(io.BytesIO(), wire)
        target.send({"event": "review", "digest": "sha256:" + "a" * 64, "plan": plan})
        target.send({"event": "complete", "operation": operation})
        with self.assertRaisesRegex(ChannelError, "without verified off-host backup"):
            controller(Channel(io.BytesIO(wire.getvalue()), io.BytesIO()), request, self.storage["evidence"],
                       lambda review: review["digest"])


if __name__ == "__main__":
    unittest.main()
