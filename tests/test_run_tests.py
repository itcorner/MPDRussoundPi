"""The parallel test runner of the CI (tool/ci/run_tests.py)."""

import subprocess
import unittest
from unittest.mock import patch

from tool.ci import run_tests


class RunTestsTests(unittest.TestCase):
    def test_every_module_once_and_the_slow_ones_first(self):
        names = run_tests.modules([])
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("test_run_tests", names)
        self.assertEqual(names[0], "test_container_profiles")

    def test_a_module_that_hangs_fails_and_is_named(self):
        def hang(*args, **kwargs):
            raise subprocess.TimeoutExpired(args[0], kwargs["timeout"], output="partial output")
        with patch.object(run_tests.subprocess, "run", side_effect=hang):
            name, code, _, output = run_tests.run_module("test_slow", 7)
        self.assertEqual((name, code), ("test_slow", -1))
        self.assertIn("test_slow did not finish within 7 s", output)
        self.assertIn("partial output", output)

    def test_the_summary_line(self):
        self.assertEqual(run_tests.summary("....\nRan 4 tests in 0.1s\n\nOK (skipped=1)\n"),
                         "Ran 4 tests in 0.1s OK (skipped=1)")


if __name__ == "__main__":
    unittest.main()
