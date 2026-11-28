import io
import json
import unittest
from unittest.mock import patch

from tool import deployment_progress as progress
from tool.deployment_operator import relay


class ProgressTests(unittest.TestCase):
    def test_report_is_silent_until_the_target_enables_it(self):
        with patch.object(progress, "_enabled", False), patch("sys.stderr", io.StringIO()) as stderr:
            progress.report("Backing up the data")
        self.assertEqual(stderr.getvalue(), "")
        with patch.object(progress, "_enabled", True), patch("sys.stderr", io.StringIO()) as stderr:
            progress.report("Backing up the data", "63.0 MB")
        line = stderr.getvalue()
        self.assertTrue(line.startswith(progress.PREFIX))
        self.assertEqual(json.loads(line[len(progress.PREFIX):]), {"message": "Backing up the data", "detail": "63.0 MB"})
        self.assertEqual(progress.parse(line.encode()), ("Backing up the data", "63.0 MB"))

    def test_parse_accepts_only_progress_lines_and_strips_terminal_controls(self):
        self.assertIsNone(progress.parse(b"WARNING: something else\n"))
        self.assertIsNone(progress.parse(b"progress: not json\n"))
        self.assertIsNone(progress.parse(b'progress: ["list"]\n'))
        self.assertIsNone(progress.parse(b'progress: {"message": ""}\n'))
        hostile = 'progress: {"message": "Step\\u001b[2J one", "detail": "\\u009b31m' + "x" * 400 + '"}\n'
        message, detail = progress.parse(hostile.encode())
        self.assertEqual(message, "Step [2J one")
        self.assertNotIn("\x9b", detail)
        self.assertLessEqual(len(detail), progress.MAX_DETAIL)

    def test_printer_shows_a_timestamp_and_in_verbose_mode_durations_and_details(self):
        times = iter([1000.0, 1012.4])
        plain = io.StringIO()
        show = progress.Printer(plain, clock=lambda: next(times))
        show("Backing up the data", "63.0 MB")
        show("Off-host backup verified")
        lines = plain.getvalue().splitlines()
        self.assertRegex(lines[0], r"^\[\d\d:\d\d:\d\d\] Backing up the data$")
        self.assertRegex(lines[1], r"^\[\d\d:\d\d:\d\d\] Off-host backup verified$")
        times = iter([1000.0, 1012.4])
        verbose = io.StringIO()
        show = progress.Printer(verbose, verbose=True, clock=lambda: next(times))
        show("Backing up the data", "63.0 MB")
        show("Off-host backup verified")
        lines = verbose.getvalue().splitlines()
        self.assertTrue(lines[0].endswith("] Backing up the data: 63.0 MB"))
        self.assertTrue(lines[1].endswith("] Off-host backup verified (+12 s)"))

    def test_size_text(self):
        self.assertEqual([progress.size_text(n) for n in (12, 2048, 63 * 1024**2, 3 * 1024**3)],
                         ["12 bytes", "2.0 kB", "63.0 MB", "3.0 GB"])

    def test_relay_keeps_every_line_in_the_log_and_shows_only_progress(self):
        source = [b"ssh: warning\n", b'progress: {"message": "Starting the new containers"}\n', b"\xff\n"]
        log = io.BytesIO()
        shown = []
        relay(iter(source), log, lambda message, detail=None: shown.append((message, detail)))
        self.assertEqual(log.getvalue(), b"".join(source))
        self.assertEqual(shown, [("Starting the new containers", None)])

        class Broken:
            def __iter__(self):
                raise OSError("pipe closed")
        relay(Broken(), log, lambda *args: None)  # never raises


if __name__ == "__main__":
    unittest.main()
