"""Test status output without a background process, clock delays or real job data."""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import jobs


class WatchTests(unittest.TestCase):
    running = dict(state="running", worker_active=True, cancel_requested=False, completed=1)
    finished = dict(state="completed", completed=2)

    def watch(self, flags, events):
        output = io.StringIO()
        with patch.object(sys, "argv", ["jobs.py", "status", "demo", *flags]), \
                patch.object(jobs, "dispatch", side_effect=events), \
                patch.object(jobs.time, "sleep") as pause, contextlib.redirect_stdout(output):
            code = jobs.main()
        self.assertEqual(pause.call_count, len(events) - 1)
        return code, [json.loads(line) for line in output.getvalue().splitlines()]

    def test_changes_only_suppresses_identical_rows(self):
        rows = [dict(self.running) for _ in range(60)] + [self.finished]
        self.assertEqual(self.watch(["--watch-changes"], rows), (0, [self.running, self.finished]))
        self.assertEqual(self.watch(["--watch"], rows), (0, rows))

    def test_progress_cancel_and_loss(self):
        progress = dict(self.running, completed=2)
        cancel = dict(progress, cancel_requested=True)
        lost = dict(cancel, worker_active=False)
        rows = [self.running, progress, progress, cancel, lost]
        self.assertEqual(self.watch(["--watch-changes"], rows),
                         (1, [self.running, progress, cancel, lost]))

    def test_terminal_first_and_single_status(self):
        self.assertEqual(self.watch(["--watch-changes"], [self.finished]), (0, [self.finished]))
        failed = dict(state="failed", message="失败")
        self.assertEqual(self.watch(["--watch-changes"], [failed]), (1, [failed]))
        self.assertEqual(self.watch([], [self.running]), (0, [self.running]))

    def test_ambiguous_flags_are_rejected(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            self.watch(["--watch", "--watch-changes"], [])
        self.assertEqual(caught.exception.code, 2)
