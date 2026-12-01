"""Installer A6a: which parts a release changes (tool/update_parts.py) and the updater's parts check."""

from pathlib import Path
import tempfile
import threading
import time
import unittest

from tool import update_parts as parts

A, B, C = "a" * 40, "b" * 40, "c" * 40
TAG_OBJECT = "d" * 40


class FakeGit:
    """ls-remote answers, and per commit the tree ID of each part path."""

    def __init__(self, trees, refs=None, fetchable=None):
        self.trees, self.refs = trees, refs or {}
        self.fetchable = set(trees) if fetchable is None else fetchable
        self.fetched, self.calls = set(), []

    def __call__(self, argv):
        self.calls.append(argv)
        if argv[0] == "ls-remote":
            lines = [f"{self.refs[ref]}\t{ref}" for ref in argv[2:] if ref in self.refs]
            return 0, "\n".join(lines) + "\n"
        if argv[0] == "init":
            Path(argv[-1]).mkdir(parents=True, exist_ok=True)
            (Path(argv[-1]) / "HEAD").write_text("ref: refs/heads/main\n")
            return 0, ""
        if "-C" in argv and "rev-parse" in argv:
            return 0, A + "\n"
        command = argv[2]
        if command == "cat-file":
            return (0, "") if argv[-1].split("^")[0] in self.fetched else (1, "")
        if command == "fetch":
            if argv[-1] not in self.fetchable:
                return 128, ""
            self.fetched.add(argv[-1])
            return 0, ""
        if command == "rev-parse":
            commit, path = argv[-1].split(":", 1)
            value = self.trees.get(commit, {}).get(path)
            return (0, value + "\n") if value else (1, "")
        raise AssertionError(argv)


def tree(**changes):
    base = {path: "1" * 40 for paths in parts.PARTS.values() for path in paths}
    return {**base, **changes}


class TargetTests(unittest.TestCase):
    def test_stable_follows_the_peeled_release_tag_and_development_the_branch(self):
        git = FakeGit({}, refs={"refs/tags/v1.0.1": TAG_OBJECT, "refs/tags/v1.0.1^{}": B, "refs/heads/develop": C})
        self.assertEqual(parts.target_commit("stable", "1.0.1", git=git), B, "the commit, not the tag object")
        self.assertEqual(parts.target_commit("development", None, git=git), C)
        lightweight = FakeGit({}, refs={"refs/tags/v1.0.2": B})
        self.assertEqual(parts.target_commit("stable", "1.0.2", git=lightweight), B)
        candidate = FakeGit({}, refs={"refs/tags/v1.0.0-rc.1": TAG_OBJECT, "refs/tags/v1.0.0-rc.1^{}": B})
        self.assertEqual(parts.target_commit("stable", "1.0.0-rc.1", git=candidate), B,
                         "an installed release candidate is looked up by its own tag")

    def test_refusals(self):
        git = FakeGit({}, refs={})
        with self.assertRaisesRegex(parts.PartsError, "no tags/v1.0.1"):
            parts.target_commit("stable", "1.0.1", git=git)
        for version in (None, "1.0", "1.0.1; rm", "1.0.0-rc", "1.0.0-beta.1"):
            with self.subTest(version=version), self.assertRaises(parts.PartsError):
                parts.target_commit("stable", version, git=git)
        with self.assertRaises(parts.PartsError):
            parts.target_commit("nightly", None, git=git)


class CompareTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name) / "source.git"

    def compare(self, git, installed, target=B, version="1.0.1", versions=None):
        return parts.compare(installed, target, target_version=version, installed_versions=versions or {},
                             git=git, cache=self.cache)

    def test_only_tests_or_docs_changed_offers_nothing(self):
        git = FakeGit({A: tree(), B: tree()})  # the part paths are identical; only other files differ
        result = self.compare(git, {"tooling": A, "audio": A}, versions={"tooling": "1.0.0", "audio": "1.0.0"})
        self.assertEqual((result["tooling"]["state"], result["audio"]["state"]), ("unchanged", "unchanged"))
        self.assertFalse(result["tooling"]["moves"])
        self.assertEqual(result["audio"]["target_version"], "1.0.0", "an unchanged part keeps its version")
        fetches = [call for call in git.calls if "fetch" in call]
        self.assertTrue(all("--filter=blob:none" in call and "--depth=1" in call for call in fetches))

    def test_changed_paths_are_named(self):
        git = FakeGit({A: tree(), B: tree(tool="2" * 40, **{"web/requirements.txt": "3" * 40})})
        result = self.compare(git, {"tooling": A, "audio": A})
        self.assertEqual(result["tooling"]["changed_paths"], ["tool", "web/requirements.txt"])
        self.assertEqual((result["tooling"]["target_version"], result["audio"]["state"]), ("1.0.1", "unchanged"))
        self.assertTrue(result["tooling"]["moves"] and result["tooling"]["own_files_changed"])

    def test_new_audio_code_moves_the_tooling_commit_without_tooling_changes(self):
        git = FakeGit({A: tree(), B: tree(mpdrussoundpi="4" * 40)})
        result = self.compare(git, {"tooling": A, "audio": A})
        self.assertEqual(result["audio"]["changed_paths"], ["mpdrussoundpi"])
        self.assertTrue(result["tooling"]["moves"])
        self.assertFalse(result["tooling"]["own_files_changed"], "step 1 says the tooling itself is unchanged")

    def test_parts_never_move_backwards(self):
        # 2026-12-01: after the switch to Stable the target (v0.9.1) was older than the installed
        # development tooling, and the guided update installed it. A target that does not contain
        # the installed commit leaves the part "ahead", with nothing offered.
        git = FakeGit({A: tree(), B: tree(tool="2" * 40, mpdrussoundpi="4" * 40)})
        asked = []
        older = parts.compare({"tooling": A, "audio": A}, B, target_version="0.9.1",
                              installed_versions={"tooling": None, "audio": None}, git=git, cache=self.cache,
                              contains=lambda target, installed: asked.append((target, installed)) or False)
        self.assertEqual((older["tooling"]["state"], older["audio"]["state"]), ("ahead", "ahead"))
        self.assertFalse(older["tooling"]["moves"], "never back to an older tooling")
        self.assertEqual((older["tooling"]["changed_paths"], older["audio"]["changed"]), ([], False))
        self.assertIn((B, A), asked)
        newer = parts.compare({"tooling": A, "audio": A}, B, target_version="1.0.1", installed_versions={},
                              git=git, cache=self.cache, contains=lambda target, installed: True)
        self.assertTrue(newer["tooling"]["moves"], "a target that contains the installed commit still moves")
        same = parts.compare({"tooling": B, "audio": B}, B, target_version=None, installed_versions={},
                             git=git, cache=self.cache, contains=lambda target, installed: False)
        self.assertEqual(same["tooling"]["state"], "unchanged", "the installed commit itself is never ahead")

    def test_an_audio_side_that_was_never_activated(self):
        git = FakeGit({A: tree(), B: tree()})
        result = self.compare(git, {"tooling": A, "audio": None})
        self.assertEqual(result["audio"]["state"], "not_installed")

    def test_a_commit_github_does_not_have_refuses(self):
        git = FakeGit({A: tree(), B: tree()}, fetchable={A})
        with self.assertRaisesRegex(parts.PartsError, "could not be fetched"):
            self.compare(git, {"tooling": A, "audio": A})

    def test_fetched_commits_are_reused(self):
        git = FakeGit({A: tree(), B: tree()})
        self.compare(git, {"tooling": A, "audio": A})
        count = sum(1 for call in git.calls if "fetch" in call)
        self.compare(git, {"tooling": A, "audio": A})
        self.assertEqual(sum(1 for call in git.calls if "fetch" in call), count)

    def test_installed_audio_comes_from_the_committed_audio_deployment(self):
        status = {"deployments": {
            "russound": {"committed": {"selection": {"candidate": {"kind": "registry"}}}},
            "russound-audio": {"committed": {"selection": {"candidate": {
                "kind": "audio-tooling-revision", "revision": C}}}}}}
        self.assertEqual(parts.installed_audio(status), C)
        self.assertIsNone(parts.installed_audio({"deployments": {}}))


class UpdaterPartsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def updater(self, source, installed=None, channel="stable"):
        from tool.deployment_updater import Updater
        (self.root / "channel.json").write_text('{"channel": "%s"}' % channel)
        return Updater({"deployment": "russound", "gateway": "managed", "platform": "linux/arm64"},
                       self.root, self.root / "state.json",
                       changelog=lambda *commits: {"entries": [], "more": 0}, resolve=lambda gateway, platform, channel: {"version": "1.0.1", "revision": B},
                       committed=lambda: installed, target=lambda: {"deployments": {}},
                       parts_source=source)

    def wait(self, updater):
        for thread in threading.enumerate():
            if thread.name == "updater-parts":
                thread.join(5)
        return updater.status()["parts"]

    def test_the_check_runs_in_the_background_and_status_reports_it(self):
        calls = []

        class Source:
            target_commit = staticmethod(lambda channel, version: calls.append((channel, version)) or
                                         (B if version == "1.0.1" else A))
            installed_tooling = staticmethod(lambda: A)
            installed_audio = staticmethod(lambda status: A)
            compare = staticmethod(lambda installed, target, **kwargs: {"installed": installed, "target": target,
                                                                      **kwargs})
        updater = self.updater(Source, installed={"kind": "release-image-candidate", "version": "1.0.0"})
        self.assertEqual(updater.status()["parts"], {"state": "unchecked"})
        self.assertEqual(updater.handle({"op": "parts_check"}), {"accepted": True})
        result = self.wait(updater)
        self.assertEqual((result["state"], result["channel"], result["target"]),
                         ("checked", "stable", {"commit": B, "version": "1.0.1"}))
        self.assertEqual(result["parts"]["installed_versions"], {"tooling": "1.0.0", "audio": "1.0.0"},
                         "both at the installed release's tag commit")
        self.assertIn(("stable", "1.0.0"), calls)

    def test_a_part_off_the_release_commit_shows_no_release_number(self):
        class Source:
            target_commit = staticmethod(lambda channel, version: B if version == "1.0.1" else A)
            installed_tooling = staticmethod(lambda: C)  # a development tooling commit
            installed_audio = staticmethod(lambda status: None)
            compare = staticmethod(lambda installed, target, **kwargs: kwargs)
        updater = self.updater(Source, installed={"kind": "release-image-candidate", "version": "1.0.0"})
        updater.handle({"op": "parts_check"})
        self.assertEqual(self.wait(updater)["parts"]["installed_versions"], {"tooling": None, "audio": None})

    def test_a_failed_check_is_reported_and_changes_nothing(self):
        class Source:
            @staticmethod
            def target_commit(channel, version):
                raise parts.PartsError("GitHub has no tags/v1.0.1 yet")
        updater = self.updater(Source, channel="stable")
        updater.handle({"op": "parts_check"})
        result = self.wait(updater)
        self.assertEqual(result["state"], "failed")
        self.assertIn("Nothing was changed", result["error"])
        self.assertEqual(updater.status()["phase"], "idle")

    def test_the_updater_compares_by_itself_but_never_during_an_operation(self):
        calls = []

        class Source:
            target_commit = staticmethod(lambda channel, version: calls.append(channel) or B)
            installed_tooling = staticmethod(lambda: A)
            installed_audio = staticmethod(lambda status: A)
            compare = staticmethod(lambda installed, target, **kwargs: {})
        updater = self.updater(Source, channel="development")
        stop = threading.Event()
        worker = threading.Thread(target=updater.refresh_parts, args=(stop,), kwargs={"first": 0.01, "interval": 0.05})
        worker.start()
        deadline = time.time() + 5
        while len(calls) < 2 and time.time() < deadline:
            time.sleep(0.01)
        self.assertGreaterEqual(len(calls), 2, "a first comparison soon, then regularly")
        updater.state["phase"] = "running"  # an update runs: no comparison meanwhile
        time.sleep(0.1)
        counted = len(calls)
        time.sleep(0.2)
        stop.set()
        worker.join(2)
        self.assertEqual(len(calls), counted)

    def test_capabilities_name_the_supported_steps(self):
        value = self.updater(object()).handle({"op": "capabilities"})
        self.assertEqual(value["steps"], ["tooling", "images"])
        self.assertIn("parts_check", value["operations"])


if __name__ == "__main__":
    unittest.main()
