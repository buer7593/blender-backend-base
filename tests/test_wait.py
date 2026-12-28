"""启动器等终态时不轮询，异步提交仍需确认新快照。"""
import argparse
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import jobs
from blender_backend.process_client import BlenderJob


class WaitTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.job = root / "outputs/test"
        self.job.mkdir(parents=True)
        self.args = argparse.Namespace(action="submit", scene=Path(__file__), job="test",
                                       blender=sys.executable, start=None, end=None,
                                       step=None, format="png", wait=True)
        patch_root = patch.object(jobs, "ROOT", root)
        patch_root.start()
        self.addCleanup(patch_root.stop)

    @patch.object(jobs.time, "sleep", side_effect=AssertionError("unexpected polling"))
    @patch.object(jobs, "BlenderJob")
    def test_wait_and_snapshot(self, create, sleep):
        job = create.return_value
        job.process.returncode = 0
        for action, wait in [("submit", True), ("snapshot", False), ("resume", True)]:
            self.args.action, self.args.wait = action, wait
            job.reset_mock()
            with patch.object(jobs, "manifest"), patch.object(jobs, "read", return_value={
                "task_id": "render_frames", "state": "completed", "attempt": "old"
            }):
                self.assertIs(jobs.launch(self.args), job.result.return_value)
            job.wait.assert_called_once_with()
            job.poll.assert_not_called()
            job.result.assert_called_once_with()

    @patch.object(jobs, "BlenderJob")
    def test_error_after_wait(self, create):
        job = create.return_value
        job.process.returncode = 1
        job.log_path = "error.log"
        with self.assertRaisesRegex(RuntimeError, "error.log"):
            jobs.launch(self.args)
        job.wait.assert_called_once_with()
        job.result.assert_not_called()

    @patch.object(jobs.time, "sleep")
    @patch.object(jobs, "BlenderJob")
    def test_async_checks_current_process(self, create, sleep):
        job = create.return_value
        job.poll.return_value = None
        job.process.pid = 42
        self.args.wait = False
        (self.job / "status.json").touch()
        ready = dict(pid=42, state="running", attempt="current", snapshot_sha256="ok")
        with patch.object(jobs, "read", side_effect=[dict(ready, pid=41), ready]):
            self.assertEqual(jobs.launch(self.args), ready)
        job.wait.assert_not_called()
        sleep.assert_called_once_with(0.05)

    def test_wait_closes_log_and_preserves_exit_code(self):
        job = BlenderJob.__new__(BlenderJob)
        job._log = (self.job / "test.log").open("wb")
        self.addCleanup(job._log.close)
        with subprocess.Popen([sys.executable, "-B", "-c", "raise SystemExit(3)"],
                              stdout=job._log) as proc:
            job.process = proc
            self.assertEqual(job.wait(), 3)
            self.assertTrue(job._log.closed)
            self.assertEqual(job.poll(), 3)
