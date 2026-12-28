"""启动器等终态时不轮询，异步提交仍需确认新快照。"""
import argparse
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))
import jobs
from blender_backend import process_client
from blender_backend.process_client import BlenderJob
from blender_backend.state import write_result


class WaitTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.job = self.root / "outputs/test"
        self.job.mkdir(parents=True)
        self.args = argparse.Namespace(action="submit", scene=Path(__file__), job="test",
                                       blender=sys.executable, start=None, end=None,
                                       step=None, format="png", wait=True)
        patch_root = patch.object(jobs, "ROOT", self.root)
        patch_root.start()
        self.addCleanup(patch_root.stop)

    def _prepare_worker(self, code):
        runner = self.root / "backend/run_blender_task.py"
        runner.parent.mkdir(parents=True, exist_ok=True)
        runner.write_text(code, encoding="utf-8")
        return runner

    def _patch_python_popen(self):
        real_popen = subprocess.Popen

        def launch_python(command, *args, **kwargs):
            runner_idx = command.index("--python") + 1
            sep_idx = command.index("--")
            py_command = [sys.executable, "-B", command[runner_idx], *command[sep_idx + 1:]]
            return real_popen(py_command, *args, **kwargs)

        return patch.object(process_client.subprocess, "Popen", side_effect=launch_python)

    def _write_prior(self, folder, *, attempt="oldattempt1", state="completed", ok=True,
                     pid=12345, task_id="render_frames", error=None, data=None):
        status_payload = {
            "job_id": folder.name, "task_id": task_id, "attempt": attempt,
            "state": state, "message": "ok" if ok else (error or "failed"),
            "pid": pid, "updated_at": 1.0, "started_at": 1.0,
        }
        result_payload = {
            "job_id": folder.name, "task_id": task_id, "attempt": attempt,
            "state": state, "ok": ok,
        }
        if error is not None:
            result_payload["error"] = error
        if data is not None:
            result_payload["data"] = data
        write_result(folder / "status.json", status_payload)
        write_result(folder / "result.json", result_payload)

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

    def test_resume_wait_rejects_stale_receipt_on_zero_exit(self):
        self._prepare_worker("raise SystemExit(0)\n")
        self._write_prior(self.job, attempt="old1", data={"snapshot_only": True})
        with self._patch_python_popen():
            job = BlenderJob(sys.executable, self.root, "render_frames",
                             {"resume_attempt": "old1"}, job_id="test", resume=True)
            self.assertEqual(job.wait(), 0)
            with self.assertRaisesRegex(RuntimeError, "不符"):
                job.result()

            self.args.action = "resume"
            self.args.wait = True
            with patch.object(jobs, "manifest"):
                with self.assertRaisesRegex(RuntimeError, "不符"):
                    jobs.launch(self.args)

    def test_resume_rejects_stale_attempt_even_with_matching_pid(self):
        self._prepare_worker(
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "args = sys.argv[1:]\n"
            "root = Path(args[args.index('--project-root') + 1])\n"
            "job_id = args[args.index('--job-id') + 1]\n"
            "status_path = root / 'outputs' / job_id / 'status.json'\n"
            "data = json.loads(status_path.read_text(encoding='utf-8'))\n"
            "data['pid'] = os.getpid()\n"
            "status_path.write_text(json.dumps(data), encoding='utf-8')\n"
        )
        self._write_prior(self.job, attempt="old1", data={"snapshot_only": True})
        with self._patch_python_popen():
            job = BlenderJob(sys.executable, self.root, "render_frames",
                             {"resume_attempt": "old1"}, job_id="test", resume=True)
            self.assertEqual(job.wait(), 0)
            with self.assertRaisesRegex(RuntimeError, "不符"):
                job.result()

    def test_result_rejects_pid_state_and_attempt_mismatch(self):
        cases = [
            ("wrong_job", {"state": "completed", "attempt": "new1", "pid": "SELF"},
             {"ok": True, "state": "completed", "attempt": "new1", "job_id": "other"}),
            ("wrong_task", {"state": "completed", "attempt": "new1", "pid": "SELF", "task_id": "other"},
             {"ok": True, "state": "completed", "attempt": "new1"}),
            ("wrong_pid", {"state": "completed", "attempt": "new1", "pid": -1},
             {"ok": True, "state": "completed", "attempt": "new1"}),
            ("status_not_completed", {"state": "running", "attempt": "new1", "pid": "SELF"},
             {"ok": True, "state": "completed", "attempt": "new1"}),
            ("result_not_completed", {"state": "completed", "attempt": "new1", "pid": "SELF"},
             {"ok": True, "state": "cancelled", "attempt": "new1"}),
            ("attempt_mismatch", {"state": "completed", "attempt": "new1", "pid": "SELF"},
             {"ok": True, "state": "completed", "attempt": "new2"}),
            ("empty_attempt", {"state": "completed", "attempt": "", "pid": "SELF"},
             {"ok": True, "state": "completed", "attempt": ""}),
            ("missing_attempt", {"state": "completed", "pid": "SELF"},
             {"ok": True, "state": "completed"}),
        ]
        self._prepare_worker(
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "args = sys.argv[1:]\n"
            "root = Path(args[args.index('--project-root') + 1])\n"
            "job_id = args[args.index('--job-id') + 1]\n"
            "params = json.loads(Path(args[args.index('--params') + 1]).read_text(encoding='utf-8'))\n"
            "status_data = dict(params['status'])\n"
            "if status_data.get('pid') == 'SELF':\n"
            "    status_data['pid'] = os.getpid()\n"
            "folder = root / 'outputs' / job_id\n"
            "(folder / 'status.json').write_text(json.dumps(status_data), encoding='utf-8')\n"
            "(folder / 'result.json').write_text(json.dumps(params['result']), encoding='utf-8')\n"
        )
        with self._patch_python_popen():
            for name, status_data, result_data in cases:
                with self.subTest(case=name):
                    job = BlenderJob(sys.executable, self.root, "demo",
                                     {"status": {"job_id": f"case_{name}", "task_id": "demo", **status_data},
                                      "result": {"job_id": f"case_{name}", "task_id": "demo", **result_data}},
                                     job_id=f"case_{name}")
                    self.assertEqual(job.wait(), 0)
                    with self.assertRaisesRegex(RuntimeError, "不符"):
                        job.result()

    def test_resume_validates_and_aligns_resume_attempt(self):
        self._prepare_worker("raise SystemExit(0)\n")
        self._write_prior(self.job, attempt="old1")
        with self.assertRaisesRegex(ValueError, "不符"):
            BlenderJob(sys.executable, self.root, "render_frames",
                       {"resume_attempt": "other"}, job_id="test", resume=True)

        params = {}
        with self._patch_python_popen():
            job = BlenderJob(sys.executable, self.root, "render_frames", params,
                             job_id="test", resume=True)
            self.assertEqual(job.wait(), 0)
        self.assertEqual(params, {})
        param_files = list(self.job.glob("*-params.json"))
        self.assertEqual(len(param_files), 1)
        self.assertEqual(json.loads(param_files[0].read_text(encoding="utf-8")),
                         {"resume_attempt": "old1"})

    def test_resume_nonzero_exit_does_not_leak_stale_error(self):
        self._prepare_worker("raise SystemExit(2)\n")
        self._write_prior(self.job, attempt="old1", state="failed", ok=False, error="stale failure")
        with self._patch_python_popen():
            job = BlenderJob(sys.executable, self.root, "demo", {}, job_id="test", resume=True)
            self.assertEqual(job.wait(), 2)
            with self.assertRaises(RuntimeError) as caught:
                job.result()
        self.assertIn("代码 2", str(caught.exception))
        self.assertNotIn("stale failure", str(caught.exception))

    def test_real_run_task_initial_and_resume_succeed(self):
        self._prepare_worker(
            "import sys\n"
            f"sys.path.insert(0, {str(REPO_ROOT / 'backend')!r})\n"
            "from blender_backend.cli import main\n"
            "raise SystemExit(main())\n"
        )
        task_dir = self.root / "tasks/demo"
        task_dir.mkdir(parents=True)
        (task_dir / "task.py").write_text(
            "from blender_backend.job import TaskDefinition\n"
            "def run(ctx, params):\n"
            "    return {'step': params['step'], 'attempt': ctx.attempt}\n"
            "def register():\n"
            "    return TaskDefinition('demo', 'demo', '', run)\n",
            encoding="utf-8",
        )
        with self._patch_python_popen():
            first = BlenderJob(sys.executable, self.root, "demo", {"step": 1}, job_id="realjob")
            self.assertEqual(first.wait(), 0)
            first_receipt = first.result()
            self.assertTrue(first_receipt["ok"])
            self.assertEqual(first_receipt["state"], "completed")
            self.assertEqual(first_receipt["data"]["step"], 1)

            second = BlenderJob(sys.executable, self.root, "demo", {"step": 2},
                                job_id="realjob", resume=True)
            self.assertEqual(second.wait(), 0)
            second_receipt = second.result()
            self.assertTrue(second_receipt["ok"])
            self.assertEqual(second_receipt["state"], "completed")
            self.assertEqual(second_receipt["data"]["step"], 2)
            self.assertNotEqual(second_receipt["attempt"], first_receipt["attempt"])
            self.assertEqual(second.status()["pid"], second.process.pid)
