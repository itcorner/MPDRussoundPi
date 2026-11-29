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
                return 0, "\n".join(self.distribution if name.startswith("mpd.") else "inactive"
                                    for name in names) + "\n"
            return 0, ""
        if "is-active" in argv:
            return 0, "\n".join(self.states.get(name, "inactive") for name in names) + "\n"
        if "is-enabled" in argv:
            return 0, "\n".join("enabled" if name in self.enabled else "disabled" for name in names) + "\n"
        if "enable" in argv:
            self.enabled.update(names)
        if "disable" in argv:
            self.enabled.difference_update(names)
        if "start" in argv or "--now" in argv:
            self.states.update(dict.fromkeys(names, "active"))
        if "stop" in argv:
            self.states.update(dict.fromkeys(names, "inactive"))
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
        self.offhost_calls = []
        if not hasattr(os, "listxattr"):
            metadata = patch.object(deployment_backup.os, "listxattr", return_value=[], create=True)
            metadata.start()
            self.addCleanup(metadata.stop)

    def deployment(self, operation=None, revision=REVISION):
        return audio.AudioDeployment(
            self.spec, revision, self.storage, operation=operation or str(uuid4()), run=self.pi.run,
            run_user=self.pi.run_user, tools=self.tools, system_root=self.system,
            account=(os.getuid(), os.getgid(), self.home), system_owner=os.getuid(),
            answers=self.pi.answers, free=lambda port: True, sleep=lambda seconds: None)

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
        busy = audio.AudioDeployment(
            self.spec, REVISION, self.storage, operation=str(uuid4()), run=self.pi.run, run_user=self.pi.run_user,
            tools=self.tools, system_root=self.system, account=(os.getuid(), os.getgid(), self.home),
            free=lambda port: port != 6602)
        with self.assertRaisesRegex(audio.AudioError, "port 6602"):
            busy.preflight()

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
