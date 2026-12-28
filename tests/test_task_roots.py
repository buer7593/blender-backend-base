import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RUNNER = Path(__file__).resolve().parents[1] / "backend/run_blender_task.py"


class TaskRoots(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for directory, task in (("tasks", "core"), ("tasks.local", "extra"), ("skill", "skill")):
            path = self.root / directory / task
            path.mkdir(parents=True)
            (path / "task.py").write_text(
                "from blender_backend.job import TaskDefinition\n"
                f"def register(): return TaskDefinition('{task}', 'name', 'description', None)\n",
                encoding="utf-8",
            )

    def listing(self, *args):
        return subprocess.run(
            [sys.executable, "-X", "utf8", "-B", RUNNER, "--project-root", self.root, "--list-tasks", *args],
            capture_output=True, encoding="utf-8",
        )

    def test_default_includes_local(self):
        result = self.listing()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([line.split()[0] for line in result.stdout.splitlines()], ["core", "extra"])

    def test_skill_is_isolated(self):
        (self.root / "tasks.local/extra/task.py").write_text("raise RuntimeError()", encoding="utf-8")
        result = self.listing("--tasks-root", self.root / "skill")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split()[0], "skill")

    def test_job_directory_exists_before_handler(self):
        task = self.root / "tasks/core/task.py"
        task.write_text(
            "from blender_backend.job import TaskDefinition\n"
            "def run(ctx, params): (ctx.output_dir / 'ok').touch()\n"
            "def register(): return TaskDefinition('core', 'name', 'description', run)\n",
            encoding="utf-8",
        )
        subprocess.run(
            [sys.executable, "-B", RUNNER, "--project-root", self.root, "--task", "core", "--job-id", "test"],
            capture_output=True, check=True,
        )
        self.assertTrue((self.root / "outputs/test/ok").is_file())

    def test_no_override(self):
        local = self.root / "tasks.local/extra/task.py"
        local.write_bytes((self.root / "tasks/core/task.py").read_bytes())
        result = self.listing()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Duplicate task ids", result.stderr)
