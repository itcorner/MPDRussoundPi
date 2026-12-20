"""Installer A6b: tooling update and restore by the updater (tool/tooling_update.py, tool/deployment_updater.py)."""

import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from tool import tooling_update as tooling

A, B, C = "a" * 40, "b" * 40, "c" * 40
OPERATION = "11111111-2222-4333-8444-555555555555"
ACTOR = {"session": "s1", "client": "192.168.1.20"}


class FakePi:
    """Checkouts as directories holding their commit; the switch script swaps two of them."""

    def __init__(self, root, installed=A, fail=None):
        self.root, self.fail, self.calls = root, fail, []
        self.tools = root / "opt/mpdrussoundpi-deploy"
        self.checkout(self.tools, installed)
        (self.tools / "tool").mkdir()
        (self.tools / tooling.SCRIPT).write_text("# the real switch script\n")
        self.reserved = False

    def checkout(self, path, commit):
        path.mkdir(parents=True)
        (path / "COMMIT").write_text(commit)

    def __call__(self, argv, cwd=None, timeout=None):
        self.calls.append(argv)
        joined = " ".join(argv)
        if self.fail and self.fail in joined:
            return 1, "something went wrong\n"
        if argv[0] == "git" and "rev-parse" in argv:
            commit = Path(argv[2]) / "COMMIT"
            return (0, commit.read_text() + "\n") if commit.exists() else (128, "")
        if argv[0] == "git" and "status" in argv:
            return 0, ""
        if argv[:2] == ["git", "clone"]:
            (Path(argv[-1]) / "tool").mkdir(parents=True)
            (Path(argv[-1]) / tooling.SCRIPT).write_text("# the real switch script\n")
            return 0, ""
        if argv[0] == "git" and "checkout" in argv:
            (Path(argv[2]) / "COMMIT").write_text(argv[-1])
            return 0, ""
        if argv[0] == tooling.PYTHON and "-I" in argv:
            action = argv[4]
            if action == "acquire":
                self.reserved = True
                return 0, json.dumps({"operation": OPERATION}) + "\n"
            if action == "exchange":
                stage = self.tools.with_name(f"{self.tools.name}.upgrade-{argv[argv.index('--path-revision') + 1]}")
                swap = self.tools.with_name("swap")
                self.tools.rename(swap)
                stage.rename(self.tools)
                swap.rename(stage)
            if action in ("release", "reconcile"):
                self.reserved = False
            return 0, "{}\n"
        return 0, ""

    def actions(self):
        return [call[4] for call in self.calls if call[0] == tooling.PYTHON and "-I" in call]


class StepsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def steps(self, pi, **kwargs):
        return tooling.Steps(self.root / "run" / "op", run=pi, tools=pi.tools, **kwargs)

    def test_an_update_switches_installs_verifies_and_keeps_the_previous_checkout(self):
        pi = FakePi(self.root)
        lines = []
        result = self.steps(pi, report=lines.append).upgrade(A, B)
        self.assertEqual((result["from"], result["to"]), (A, B))
        self.assertEqual(pi.actions(), ["preflight", "acquire", "exchange", "verify", "release", "prune"])
        self.assertEqual((pi.tools / "COMMIT").read_text(), B)
        kept = pi.tools.with_name("mpdrussoundpi-deploy.upgrade-" + B)
        self.assertEqual((kept / "COMMIT").read_text(), A, "the replaced checkout stays for a restore")
        self.assertEqual(tooling.retained(B, tools=pi.tools, run=pi), A)
        script = self.root / "run/op/deployment_tool_upgrade.py"
        self.assertTrue(script.exists(), "the switch runs from a private copy")
        self.assertTrue(all(call[3] == str(script) for call in pi.calls if call[0] == tooling.PYTHON and "-I" in call))
        pip = next(call for call in pi.calls if call[0].endswith(".venv/bin/pip"))
        self.assertIn(str(pi.tools / "ansible/requirements-deployment.txt"), pip)
        self.assertIn("Switching to the new tooling", lines)
        self.assertFalse(pi.reserved)

    def test_a_failure_after_the_reservation_reconciles(self):
        pi = FakePi(self.root, fail="pip check")
        with self.assertRaisesRegex(tooling.ToolingError, "Checking the tooling's packages failed.*kept or put back"):
            self.steps(pi).upgrade(A, B)
        self.assertEqual(pi.actions()[-1], "reconcile")
        self.assertNotIn("prune", pi.actions())

    def test_refusals_before_anything_changes(self):
        pi = FakePi(self.root)
        for args, message in (((A, A), "already at"), ((B, C), "not at the reviewed commit"), (("main", B), "full commit")):
            with self.subTest(message=message), self.assertRaisesRegex(tooling.ToolingError, message):
                self.steps(pi).upgrade(*args)
        pi.checkout(pi.tools.with_name("mpdrussoundpi-deploy.upgrade-" + B), C)
        with self.assertRaisesRegex(tooling.ToolingError, "already exists"):
            self.steps(pi).upgrade(A, B)
        self.assertEqual(pi.actions(), [], "no reservation was taken")

    def test_a_restore_switches_back_without_network(self):
        pi = FakePi(self.root)
        self.steps(pi).upgrade(A, B)
        pi.calls.clear()
        result = self.steps(pi).restore(B, A)
        self.assertEqual((result["from"], result["to"]), (B, A))
        self.assertEqual((pi.tools / "COMMIT").read_text(), A)
        self.assertEqual(pi.actions(), ["preflight", "acquire", "exchange", "release"])
        self.assertFalse(any(call[:2] == ["git", "clone"] or call[0].endswith("pip") for call in pi.calls))
        with self.assertRaisesRegex(tooling.ToolingError, "kept previous tooling is not"):
            self.steps(pi).restore(A, C)

    def test_the_new_checkout_is_readable_by_the_audio_and_ssh_users(self):
        """The updater runs with UMask=0077; its tooling commands must not make /opt root-only."""
        from unittest.mock import Mock, patch
        with patch.object(tooling.subprocess, "run", return_value=Mock(returncode=0, stdout="")) as run:
            tooling.default_run(["git", "clone", "x", "y"])
        self.assertEqual(run.call_args.kwargs["umask"], 0o022)
        directory = self.root / "probe"
        code, _ = tooling.default_run(["mkdir", str(directory)])
        self.assertEqual((code, directory.stat().st_mode & 0o777), (0, 0o755))

    def test_the_plan_says_when_only_audio_code_moves_the_commit(self):
        parts = {"tooling": {"own_files_changed": False, "changed_paths": []}, "audio": {"changed": True}}
        plan = tooling.plan(A, B, parts, version="1.0.1")
        self.assertEqual((plan["own_files_changed"], plan["brings_audio_code"]), (False, True))
        self.assertIn("keep running", plan["interruption"])


class UpdaterToolingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.restarts = []

    def updater(self, *, moves=True, steps=None, retained=A, state=None):
        from tool.deployment_updater import Updater
        test = self

        class Source:
            target_commit = staticmethod(lambda channel, version: B)
            installed_tooling = staticmethod(lambda: A)
            installed_audio = staticmethod(lambda status: A)
            compare = staticmethod(lambda installed, target, **kwargs: {
                "tooling": {"moves": moves, "own_files_changed": moves, "changed_paths": ["tool"] if moves else [],
                            **({"state": state} if state else {})},
                "audio": {"changed": False}})

        class Tooling:
            TOOLS = Path("/opt/mpdrussoundpi-deploy")
            ToolingError = tooling.ToolingError
            plan = staticmethod(tooling.plan)
            revision = staticmethod(lambda path: A)
            retained = staticmethod(lambda active: retained)

            class Steps:
                def __init__(self, workdir, report):
                    self.report = report

                def upgrade(self, installed, target):
                    self.report("Switching to the new tooling")
                    if steps:
                        raise tooling.ToolingError(steps)
                    return {"from": installed, "to": target}

                def restore(self, active, previous):
                    return {"from": active, "to": previous}
        (self.root / "channel.json").write_text('{"channel": "development"}')
        return Updater({"deployment": "russound", "gateway": "managed", "platform": "linux/arm64"},
                       self.root, self.root / "state.json", changelog=lambda *commits: {"entries": [], "more": 0}, committed=lambda: None,
                       target=lambda: {"deployments": {}}, parts_source=Source, tooling=Tooling,
                       restart_self=test.restarts.append)

    def wait(self, updater, phases):
        deadline = time.time() + 5
        while updater.status()["phase"] not in phases and time.time() < deadline:
            time.sleep(0.01)
        return updater.status()

    def test_review_approve_update_and_restart(self):
        updater = self.updater()
        operation = updater.handle({"op": "tooling_review", "actor": ACTOR})["operation"]
        status = self.wait(updater, ("awaiting_approval",))
        summary = status["review"]["summary"]
        self.assertEqual((summary["part"], summary["from"], summary["to"], summary["changed_paths"]),
                         ("tooling", A, B, ["tool"]))
        self.assertIn("keep running", summary["interruption"])
        with self.assertRaises(Exception):
            updater.handle({"op": "approve", "operation": operation, "digest": "sha256:" + "0" * 64, "actor": ACTOR})
        updater.handle({"op": "approve", "operation": operation, "digest": status["review"]["digest"], "actor": ACTOR})
        status = self.wait(updater, ("succeeded", "failed"))
        self.assertEqual((status["phase"], status["result"]["event"], status["result"]["to"]),
                         ("succeeded", "tooling-updated", B))
        self.assertEqual(self.restarts, [operation])

    def test_nothing_to_do_when_no_part_moves_the_tooling(self):
        updater = self.updater(moves=False)
        updater.handle({"op": "tooling_review", "actor": ACTOR})
        self.assertEqual(self.wait(updater, ("up_to_date",))["phase"], "up_to_date")
        self.assertEqual(self.restarts, [])

    def test_an_older_target_waits_for_a_release_instead_of_moving_back(self):
        updater = self.updater(moves=False, state="ahead")
        updater.handle({"op": "tooling_review", "actor": ACTOR})
        self.assertEqual(self.wait(updater, ("waiting_for_release",))["phase"], "waiting_for_release")
        self.assertEqual(self.restarts, [])

    def test_the_updater_gives_the_comparison_its_history_check(self):
        seen = {}
        updater = self.updater()
        updater._parts_source = type("Recording", (), {
            "target_commit": staticmethod(lambda channel, version: B), "installed_tooling": staticmethod(lambda: A),
            "installed_audio": staticmethod(lambda status: A),
            "compare": staticmethod(lambda installed, target, **kwargs: seen.update(kwargs) or {
                "tooling": {"moves": False, "state": "ahead"}, "audio": {"changed": False}})})
        updater.handle({"op": "tooling_review", "actor": ACTOR})
        self.wait(updater, ("waiting_for_release",))
        self.assertIs(seen.get("contains"), updater._contains, "the comparison checks the history (never backwards)")

    def test_cancel_changes_nothing_and_failure_is_reported(self):
        updater = self.updater()
        operation = updater.handle({"op": "tooling_review", "actor": ACTOR})["operation"]
        self.wait(updater, ("awaiting_approval",))
        updater.handle({"op": "cancel", "operation": operation})
        self.assertEqual(self.wait(updater, ("cancelled",))["phase"], "cancelled")
        failing = self.updater(steps="Installing the tooling's packages failed")
        operation = failing.handle({"op": "tooling_review", "actor": ACTOR})["operation"]
        status = self.wait(failing, ("awaiting_approval",))
        failing.handle({"op": "approve", "operation": operation, "digest": status["review"]["digest"], "actor": ACTOR})
        status = self.wait(failing, ("failed",))
        self.assertIn("Installing the tooling's packages failed", status["error"])
        self.assertEqual(self.restarts, [])

    def test_restore_needs_a_kept_checkout(self):
        updater = self.updater()
        self.assertEqual(updater.status()["tooling"], {"installed": A, "restore_to": A})
        operation = updater.handle({"op": "tooling_restore", "actor": ACTOR})["operation"]
        status = self.wait(updater, ("restore_awaiting_approval",))
        self.assertEqual(status["review"]["summary"]["action"], "restore")
        updater.handle({"op": "approve", "operation": operation, "digest": status["review"]["digest"], "actor": ACTOR})
        self.assertEqual(self.wait(updater, ("restored",))["result"]["event"], "tooling-restored")
        none_kept = self.updater(retained=None)
        with self.assertRaisesRegex(Exception, "No previous tooling"):
            none_kept.handle({"op": "tooling_restore", "actor": ACTOR})


if __name__ == "__main__":
    unittest.main()
