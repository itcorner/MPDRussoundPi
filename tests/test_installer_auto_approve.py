"""A first installation approves its three reviews itself when they are exactly as expected.

tool.deployment_operator (plan_mismatches, expected_approval, --expect) and tool.install_pi
(the expectations). The plans are the real reviews of the fresh-card run of 2026-11-30.
"""

import copy
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import stat
import tempfile
import unittest

from tool import install_host, install_pi
from tool.deployment_operator import expected_approval, plan_mismatches
from test_install_pi import REVISION, FakePi

FIXTURE = json.loads((Path(__file__).parent / "fixtures/install-reviews-v1.json").read_text())


class MatcherTests(unittest.TestCase):
    def test_named_keys_only_none_means_absent_and_star_applies_to_every_child(self):
        plan = {"a": 1, "free": "anything", "scope": {"x": True}, "components": {"mpd": {"keep": [], "create": ["f"]},
                                                                           "state": {}}}
        self.assertEqual(plan_mismatches(plan, {"a": 1, "scope": {"layout": None},
                                                "components": {"*": {"keep": [], "regenerate": []}}}), [])
        found = plan_mismatches(plan, {"a": 2, "b": 1, "scope": {"x": None}, "components": {"*": {"create": []}}})
        self.assertEqual(len(found), 4, found)
        self.assertTrue(any(line.startswith("components.mpd.create") for line in found))

    def test_the_approval_prints_and_binds_the_digest_or_hands_over(self):
        review = {"plan": {"operation": "o", "kind": "k"}, "digest": "sha256:x"}
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(expected_approval(review, {"reason": "first installation", "plan": {"kind": "k"}}), "sha256:x")
        self.assertIn("Approved automatically: first installation.", output.getvalue())
        self.assertIn('"operation": "o"', output.getvalue(), "the plan is shown")
        with redirect_stdout(io.StringIO()) as other:
            self.assertIsNone(expected_approval(review, {"plan": {"kind": "other"}}))
        self.assertIn("approve it yourself", other.getvalue())


class InstallerExpectationTests(unittest.TestCase):
    """The installer's expectations accept the real reviews and refuse altered ones."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        key = self.base / "key"
        key.write_text("192.168.1.97 ssh-ed25519 AAAA\n")
        self.folder = install_host.init("musicpi-test", "192.168.1.97", "musicpi", base=self.base, known_hosts_from=key)
        (self.folder / "selection.json").write_text(json.dumps(FIXTURE["selection"]))
        (self.folder / "audio.json").write_text(json.dumps(FIXTURE["audio"]))
        self.plans = copy.deepcopy(FIXTURE["plans"])
        self.plans["audio"]["revision"] = REVISION  # the fake controller checkout

    def expectations(self, **options):
        pi = FakePi()
        installer = install_pi.Installer("musicpi-test", base=self.base, run=pi, say=lambda line: None, **options)
        installer.install()
        return pi, {name: json.loads((self.folder / f"expect-{name}.json").read_text())
                    for name in ("deploy", "audio", "connection") if (self.folder / f"expect-{name}.json").exists()}

    def test_the_real_reviews_are_exactly_as_expected(self):
        pi, expected = self.expectations()
        self.assertEqual(sorted(expected), ["audio", "connection", "deploy"])
        for name, expectation in expected.items():
            with self.subTest(step=name):
                self.assertEqual(plan_mismatches(self.plans[name], expectation["plan"]), [])
                self.assertEqual(stat.S_IMODE((self.folder / f"expect-{name}.json").stat().st_mode), 0o600)
        self.assertIn("first installation", expected["deploy"]["reason"])

    def test_anything_else_needs_the_user(self):
        _, expected = self.expectations()
        changes = {
            "deploy": [lambda p: p["scope"].update(adoption=True),
                       lambda p: p["scope"].update(layout_change="adds something"),
                       lambda p: p["selection"]["images"]["web"].update(reference="other@sha256:" + "0" * 64)],
            "audio": [lambda p: p.update(mode="update"), lambda p: p.update(recorded=True),
                      lambda p: p["components"]["mpd"].update(regenerate=["/home/musicpi/.config/mpd/x.conf"]),
                      lambda p: p["units"].update(stop=["mpd_stereo_front.service"]),
                      lambda p: p["agent"].update(proxy="https://192.168.1.97:8443")],
            "connection": [lambda p: p["scope"].update(layout_change="switches the playback connection …"),
                           lambda p: p["scope"].update(playback_acceptance=False)],
        }
        for name, alterations in changes.items():
            for number, alter in enumerate(alterations):
                plan = copy.deepcopy(self.plans[name])
                alter(plan)
                with self.subTest(step=name, change=number):
                    self.assertNotEqual(plan_mismatches(plan, expected[name]["plan"]), [])

    def test_review_flag_asks_for_every_step(self):
        pi, expected = self.expectations(review=True)
        self.assertEqual(expected, {})


if __name__ == "__main__":
    unittest.main()
