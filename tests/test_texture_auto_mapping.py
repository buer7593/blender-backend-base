from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from blender_backend.job import JobContext  # noqa: E402
from tasks.texture_auto_mapping import task  # noqa: E402


class TextureAutoMappingTests(unittest.TestCase):
    def test_uses_bundled_bake_script_when_param_is_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_model = root / "source.fbx"
            target_model = root / "target.fbx"
            source_texture = root / "source.png"
            output_texture = root / "mapped.png"
            for path in (source_model, target_model, source_texture):
                path.write_bytes(b"test")

            context = JobContext(
                project_root=PROJECT_ROOT,
                task_id="texture_auto_mapping",
                job_id="default-script-test",
                output_dir=root / "job-output",
                log_file=root / "job.log",
            )
            params = {
                "source_model": str(source_model),
                "target_model": str(target_model),
                "source_texture": str(source_texture),
                "output_texture": str(output_texture),
            }

            with patch.object(
                task,
                "run_blender_process",
                return_value={"summary": {"warnings": []}},
            ) as run_blender:
                task.run(context, params)

            expected_script = Path(task.__file__).with_name("texture_remap_bake.py")
            self.assertEqual(run_blender.call_args.kwargs["bake_script"], expected_script)


if __name__ == "__main__":
    unittest.main()
