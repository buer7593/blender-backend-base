"""共享渲染槽只约束选择同一目录的后台进程。"""
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from blender_backend.state import lease, read, recover, request_cancel, status, write_result


class RenderSlotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.slot = self.root / "slot"
        self.slot.mkdir()

    def launch(self, name, *, slot=True, timeout=10, fail=False):
        project = self.root / name
        task = project / "tasks/demo"
        task.mkdir(parents=True)
        (task / "task.py").write_text(
            "from blender_backend.job import TaskDefinition\n"
            "from blender_backend.state import Busy\n"
            "def run(ctx, params):\n"
            "    with (ctx.output_dir / 'calls').open('a') as f: f.write('x')\n"
            "    if params['fail']: raise Busy('handler busy')\n"
            "    return {}\n"
            "def register(): return TaskDefinition('demo', 'demo', '', run)\n", encoding="utf-8")
        env = dict(os.environ, BLENDER_BACKEND_RENDER_SLOT=str(self.slot) if slot else "",
                   BLENDER_BACKEND_SLOT_TIMEOUT=str(timeout))
        p = subprocess.Popen([sys.executable, "-B", ROOT / "backend/run_blender_task.py",
                              "--project-root", project, "--task", "demo", "--job-id", "run",
                              "--params-json", json.dumps(dict(fail=fail))],
                             env=env, stdout=subprocess.DEVNULL)
        self.addCleanup(p.wait, timeout=15)
        return p, project / "outputs/run"

    def queued(self, folder):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status = folder / "status.json"
            if status.exists() and read(status).get("waiting_for_slot"):
                self.assertFalse((folder / "calls").exists())
                return
            time.sleep(0.02)
        self.fail("未进入等待状态")

    def test_cross_process_and_light_job(self):
        with lease(self.slot, render=True):
            heavy, job = self.launch("heavy")
            self.queued(job)
            light, other = self.launch("light", slot=False)
            self.assertEqual(light.wait(timeout=5), 0)
            self.assertTrue((other / "calls").exists())
            self.assertNotIn("waiting_for_slot", status(other))
            self.assertIsNone(heavy.poll())
        self.assertEqual(heavy.wait(timeout=5), 0)
        self.assertEqual((job / "calls").read_text(), "x")
        self.assertFalse(read(job / "status.json")["waiting_for_slot"])

    def test_cancel_and_timeout_before_handler(self):
        with lease(self.slot, render=True):
            p, job = self.launch("cancel")
            self.queued(job)
            request_cancel(job)
            self.assertEqual(p.wait(timeout=5), 1)
            self.assertEqual(read(job / "status.json")["state"], "cancelled")
            self.assertFalse(read(job / "status.json")["waiting_for_slot"])
            p, other = self.launch("timeout", timeout=0)
            self.assertEqual(p.wait(timeout=5), 1)
            self.assertIn("TimeoutError", read(other / "result.json")["traceback"])
        for path in (job, other):
            self.assertFalse((path / "calls").exists())

    def test_handler_busy_is_not_retried_and_releases_lock(self):
        p, job = self.launch("fails", fail=True)
        self.assertEqual(p.wait(timeout=5), 1)
        self.assertEqual((job / "calls").read_text(), "x")
        with lease(self.slot, render=True):
            self.assertIn("handler busy", read(job / "result.json")["error"])

    def test_slot_never_impersonates_another_worker(self):
        with lease(self.slot, render=True), lease(self.slot):
            self.assertTrue((self.slot / "render-slot.lock").exists())
        write_result(self.slot / "status.json", {"state": "completed"})
        p, folder = self.launch("job-dir", timeout=30)
        self.assertEqual(p.wait(timeout=5), 1)
        self.assertFalse((folder / "calls").exists())

    def test_slot_distinguishes_io_error_from_contention(self):
        op = "msvcrt.locking" if os.name == "nt" else "fcntl.flock"
        with patch(op, side_effect=OSError(errno.EIO, "io failure")):
            with self.assertRaises(OSError), lease(self.slot, render=True):
                self.fail("lock error swallowed")

    def test_empty_timeout_uses_default(self):
        p, job = self.launch("default", timeout="")
        self.assertEqual(p.wait(timeout=5), 0)
        self.assertTrue((job / "calls").is_file())

    def test_lost_worker_is_not_shown_as_queued(self):
        folder = self.root / "lost"
        folder.mkdir()
        write_result(folder / "status.json", dict(state="running", attempt="old",
                     task_id="sample", waiting_for_slot=True))
        self.assertFalse(status(folder).get("waiting_for_slot"))
        self.assertEqual(recover(folder)["state"], "interrupted")
        self.assertFalse(status(folder).get("waiting_for_slot"))

    @unittest.skipUnless(os.name == "nt", "Windows sharing violations")
    @patch("blender_backend.state.time.sleep")
    def test_retry_only_busy_status_reads(self, sleep):
        path = self.root / "status.json"
        with patch.object(Path, "read_text", side_effect=[PermissionError(), '{"state":"running"}']):
            self.assertEqual(read(path)["state"], "running")
        sleep.assert_called_once_with(0.02)
        sleep.reset_mock()
        with patch.object(Path, "read_text", side_effect=PermissionError()) as denied:
            with self.assertRaises(PermissionError):
                read(path)
            self.assertEqual(denied.call_count, 6)
            self.assertEqual(sleep.call_count, 5)
            sleep.reset_mock()
            with self.assertRaises(PermissionError):
                read(self.root / "result.json")
        with patch.object(Path, "read_text", return_value="{"):
            with self.assertRaises(json.JSONDecodeError):
                read(path)
        sleep.assert_not_called()

    def test_missing_slot_does_not_silently_run(self):
        self.slot = self.root / "missing"
        p, job = self.launch("invalid")
        self.assertEqual(p.wait(timeout=5), 1)
        self.assertFalse((job / "calls").exists())
