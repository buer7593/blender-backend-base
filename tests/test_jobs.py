"""独立检查任务状态、互斥、恢复和帧复用，不需要安装 Blender。"""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from blender_backend.frames import Sequence, digest, fingerprint, interval, manifest
from blender_backend.job import TaskDefinition, run_task
from blender_backend.state import (
    Busy, directory, read, recover, request_cancel, status, write_result,
)


class JobTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.job = directory(self.root, "demo")
        self.job.mkdir(parents=True)

    def execute(self, fn, task="sample", **params):
        with contextlib.redirect_stdout(io.StringIO()):
            return run_task(TaskDefinition(task, "sample", "", fn), self.root, "demo", params)

    def test_bad_ids(self):
        for bad in ("", ".", "..", "/out", "a/b", "a\\b", "D:asset", "nul", "com1.txt", "end."):
            with self.subTest(job=bad), self.assertRaises(ValueError):
                directory(self.root, bad)

    def test_progress_and_cancel_scoped_to_attempt(self):
        def first(ctx, params):
            ctx.progress(1, 4, "stage 1")
            self.assertEqual(status(self.job)["percent"], 25)
            self.assertTrue(request_cancel(self.job)["cancel_requested"])
            ctx.check_cancel()
            self.fail("cancel did not interrupt")

        self.assertEqual(self.execute(first), 1)
        self.assertEqual(status(self.job)["state"], "cancelled")
        self.assertEqual(self.execute(lambda c, p: c.progress(1, 1, "done")), 0)
        self.assertEqual(status(self.job)["state"], "completed")
        self.assertEqual(status(self.job)["percent"], 100)

    def test_live_worker_cannot_be_recovered_or_reentered(self):
        def test(ctx, params):
            self.assertTrue(status(self.job)["worker_active"])
            with self.assertRaises(Busy):
                recover(self.job)
            with self.assertRaises(Busy):
                self.execute(test)
        self.assertEqual(self.execute(test), 0)

    def test_lost_worker_does_not_inherit_previous_success(self):
        self.assertEqual(self.execute(lambda c, p: {}), 0)
        def interrupt(ctx, params):
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.execute(interrupt)
        self.assertFalse(status(self.job)["worker_active"])
        with self.assertRaises(ValueError):
            self.execute(interrupt)
        self.assertEqual(recover(self.job)["state"], "interrupted")
        self.assertEqual(recover(self.job)["state"], "interrupted")

    def test_crash_after_receipt(self):
        self.assertEqual(self.execute(lambda c, p: {}), 0)
        state = status(self.job)
        state["state"] = "running"
        write_result(self.job / "status.json", state)
        self.assertEqual(recover(self.job)["state"], "completed")

    def test_snapshot_id_cannot_be_reused(self):
        def fn(ctx, params):
            return {}
        self.assertEqual(self.execute(fn, "render_frames"), 0)
        old = status(self.job)["attempt"]
        with self.assertRaises(ValueError):
            self.execute(fn, "render_frames")
        with self.assertRaises(ValueError):
            self.execute(fn)
        self.assertEqual(self.execute(fn, "render_frames", resume_attempt=old), 0)
        with self.assertRaises(ValueError):
            self.execute(fn, "render_frames", resume_attempt=old)

    def test_manifest_bound_to_snapshot(self):
        scene = self.job / "snapshot.blend"
        scene.write_bytes(b"scene")
        data = dict(job_id="demo", schema=1, snapshot_sha256=digest(scene), range=[1, 3, 1])
        write_result(self.job / "manifest.json", data)
        (self.job / "manifest.sha256").write_text(fingerprint(data), encoding="ascii")
        self.assertEqual(manifest(self.job), data)
        scene.write_bytes(b"different")
        with self.assertRaises(ValueError):
            manifest(self.job)
        scene.write_bytes(b"scene")
        write_result(self.job / "manifest.json", dict(data, range=[1, 5, 1]))
        with self.assertRaises(ValueError):
            manifest(self.job)

    def test_damaged_frames_and_wrong_receipt(self):
        data = {"format": "exr", "range": [-1, 5, 2]}
        seq = Sequence(self.job, data)
        seq.path.mkdir()
        for n in seq.frames:
            f = seq.image(n)
            f.write_bytes(b"\x76\x2f\x31\x01" + bytes(60))
            write_result(f.with_suffix(".json"), seq.describe(n, f))
        self.assertTrue(seq.verify(save=True)["ok"])
        self.assertEqual(len(read(self.job / "frames.json")["frames"]), 4)
        other = Sequence(self.job, dict(data, snapshot_sha256="changed"))
        self.assertEqual(other.verify()["verified"], 0)
        seq.image(-1).unlink()
        seq.image(1).write_bytes(b"\x76\x2f\x31\x01" + b"x" * 60)
        seq.image(3).with_suffix(".json").write_text("{")
        self.assertEqual(seq.verify()["pending"], [-1, 1, 3])

    def test_invalid_ranges(self):
        for bad in ((1, 0, 1), (0, 3, 0), (1, 3, -1), (0, 1, True)):
            with self.assertRaises(ValueError):
                interval(*bad)

    def test_atomic_state_on_bad_json(self):
        f = self.job / "status.json"
        write_result(f, {"count": 1})
        with self.assertRaises(ValueError):
            write_result(f, {"count": float("nan")})
        self.assertEqual(read(f), {"count": 1})
        self.assertFalse(list(self.job.glob("*.tmp")))
