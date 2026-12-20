"""Installer A6c: audio updates and restores by the updater (tool/deployment_updater.py)."""

import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from tool.deployment_channel import ChannelError

ACTOR = {"session": "s1", "client": "192.168.1.20"}
AUDIO = {"schema_version": 2, "deployment": "russound-audio", "user": "musicpi",
         "agent": {"id": "musicpi", "proxy_host": "192.168.1.105"},
         "web": {"project": "russound", "secrets_dir": "/srv/russound/secrets", "uid": 1000, "gid": 1000}}


def plan(operation, action="activate"):
    return {"kind": "audio-activation-review", "operation": operation, "action": action, "mode": "update",
            "revision": "b" * 40, "outputs": {"stereo_front": 6601, "stereo_rear": 6603},
            "components": {"configuration": {"keep": ["x"]}, "mpd": {"create": [], "regenerate": ["y"]},
                           "agent": {"create": [], "keep": ["t"], "regenerate": []}},
            "interruption": "Playback on all outputs stops for about one to two minutes."}


class AudioUpdateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()  # /var is a symlink on macOS
        self.requests = []

    def updater(self, transaction, audio=AUDIO):
        from tool.deployment_updater import Updater
        evidence = self.root / "evidence"
        evidence.mkdir(mode=0o700, exist_ok=True)
        return Updater({"deployment": "russound", "gateway": "managed", "platform": "linux/arm64"},
                       evidence, self.root / "state.json", changelog=lambda *commits: {"entries": [], "more": 0}, committed=lambda: None,
                       target=lambda: {"deployments": {}, "blocked": False, "reservation": None},
                       transaction=transaction, audio_spec=audio, restart_self=lambda operation: None)

    def wait(self, updater, phases):
        deadline = time.time() + 5
        while updater.status()["phase"] not in phases and time.time() < deadline:
            time.sleep(0.01)
        return updater.status()

    def transaction(self, action="activate", fail=None, result=None):
        def run(request, approve, evidence, **kwargs):
            self.requests.append((request, kwargs))
            if request["action"] == "audio-deploy":
                review = plan(request["operation"], action)
                if approve({"plan": review, "digest": "sha256:" + "1" * 64}) != "sha256:" + "1" * 64:
                    raise ChannelError("Operation was declined")
            else:
                review = {"kind": "audio-recovery-review", "operation": request["operation"],
                          "restore": ["a", "b"], "move_aside": ["c"], "start": {"user": ["mpd_x.service"], "system": []}}
                if approve({"plan": review, "digest": "sha256:" + "2" * 64}) != "sha256:" + "2" * 64:
                    raise ChannelError("Recovery was declined")
            if fail:
                raise ChannelError(fail)
            return result or {"event": "complete", "operation": request["operation"], "required": {"units": "passed"}}
        return run

    def test_an_audio_update_is_reviewed_approved_and_run_over_the_local_pipes(self):
        updater = self.updater(self.transaction())
        operation = updater.handle({"op": "audio_review", "actor": ACTOR})["operation"]
        status = self.wait(updater, ("awaiting_approval",))
        summary = status["review"]["summary"]
        self.assertEqual((summary["part"], summary["components"], summary["outputs"]),
                         ("audio", ["mpd"], ["stereo_front", "stereo_rear"]))
        self.assertIn("token and certificate", summary["kept"])
        updater.handle({"op": "approve", "operation": operation, "digest": status["review"]["digest"], "actor": ACTOR})
        self.assertEqual(self.wait(updater, ("succeeded", "failed"))["phase"], "succeeded")
        request = self.requests[0][0]
        self.assertEqual((request["action"], request["spec"], request["revision"]), ("audio-deploy", AUDIO, None))

    def test_an_unchanged_audio_side_is_checked_without_asking(self):
        updater = self.updater(self.transaction(action="verify-unchanged",
                                                result={"event": "unchanged", "operation": "x", "required": {}}))
        updater.handle({"op": "audio_review", "actor": ACTOR})
        status = self.wait(updater, ("succeeded", "failed", "awaiting_approval"))
        self.assertEqual(status["phase"], "succeeded")
        self.assertEqual(status["result"]["event"], "unchanged")

    def test_a_failed_update_offers_the_restore_from_the_backup_on_this_pi(self):
        updater = self.updater(self.transaction(fail="Audio checks failed"))
        operation = updater.handle({"op": "audio_review", "actor": ACTOR})["operation"]
        status = self.wait(updater, ("awaiting_approval",))
        identity = {"operation": operation, "manifest_sha256": "f" * 64}
        from tool.deployment_compose import private_write
        private_write(self.root / "evidence" / (operation + ".backup-identity.json"), identity)
        updater.handle({"op": "approve", "operation": operation, "digest": status["review"]["digest"], "actor": ACTOR})
        status = self.wait(updater, ("failed",))
        self.assertTrue(status["restore_available"])
        updater.handle({"op": "audio_restore", "operation": operation, "actor": ACTOR})
        status = self.wait(updater, ("restore_awaiting_approval",))
        self.assertEqual((status["review"]["summary"]["restore_files"], status["review"]["summary"]["move_aside_files"]),
                         (2, 1))
        updater.handle({"op": "approve", "operation": operation, "digest": status["review"]["digest"], "actor": ACTOR})
        self.wait(updater, ("restored", "failed"))
        request, kwargs = self.requests[-1]
        self.assertEqual((request["action"], request["deployment"], request["backup"]),
                         ("audio-recover", "russound-audio", True))
        self.assertEqual(kwargs, {"recovery": self.root / "evidence" / operation, "recovery_checksum": "f" * 64})

    def test_a_failure_before_the_backup_restores_without_one(self):
        updater = self.updater(self.transaction(fail="connection lost"))
        operation = updater.handle({"op": "audio_review", "actor": ACTOR})["operation"]
        status = self.wait(updater, ("awaiting_approval",))
        updater.handle({"op": "approve", "operation": operation, "digest": status["review"]["digest"], "actor": ACTOR})
        self.assertTrue(self.wait(updater, ("failed",))["restore_available"])
        updater.handle({"op": "audio_restore", "operation": operation, "actor": ACTOR})
        status = self.wait(updater, ("restore_awaiting_approval",))
        updater.handle({"op": "approve", "operation": operation, "digest": status["review"]["digest"], "actor": ACTOR})
        self.wait(updater, ("restored", "failed"))
        request, kwargs = self.requests[-1]
        self.assertIs(request["backup"], False)
        self.assertEqual(kwargs, {"recovery": None, "recovery_checksum": None})

    def test_without_an_audio_specification_the_step_is_not_offered(self):
        updater = self.updater(self.transaction(), audio=None)
        self.assertEqual(updater.handle({"op": "capabilities"})["steps"], ["tooling", "images"])
        with self.assertRaisesRegex(Exception, "not set up"):
            updater.handle({"op": "audio_review", "actor": ACTOR})
        self.assertEqual(self.updater(self.transaction()).handle({"op": "capabilities"})["steps"],
                         ["tooling", "audio", "images"])

    def test_the_configuration_may_name_the_audio_specification(self):
        from tool.deployment_updater import UpdaterError, load_config
        path = self.root / "updater.json"
        for value, ok in (({"schema_version": 1, "spec": "/etc/t.json", "client_gid": 1000}, True),
                          ({"schema_version": 1, "spec": "/etc/t.json", "client_gid": 1000,
                            "audio_spec": "/etc/mpdrussoundpi-updater/audio.json"}, True),
                          ({"schema_version": 1, "spec": "/etc/t.json", "client_gid": 1000, "other": 1}, False)):
            path.unlink(missing_ok=True)
            path.write_text(json.dumps(value))
            path.chmod(0o600)
            with self.subTest(value=value):
                if ok:
                    self.assertEqual(load_config(path), value)
                else:
                    with self.assertRaises(UpdaterError):
                        load_config(path)


if __name__ == "__main__":
    unittest.main()
