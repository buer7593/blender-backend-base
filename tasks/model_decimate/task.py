from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path
from typing import Any

from blender_backend.job import JobContext, TaskDefinition


SUPPORTED_EXTENSIONS = {".fbx", ".obj", ".glb", ".gltf"}


def register() -> TaskDefinition:
    return TaskDefinition(
        task_id="model_decimate",
        display_name="模型减面",
        description="执行原 Blender Decimate 后台脚本，并由底座统一包装日志和结果。",
        handler=run,
    )


def run(context: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    input_model = Path(params.get("input_model", "")).expanduser()
    output_model = Path(params.get("output_model", "")).expanduser()
    decimate_script = Path(params.get("decimate_script", "")).expanduser()
    target_triangles = int(params.get("target_triangles", 0))
    ratio = float(params.get("ratio", 0.5))
    preserve_uvs = bool(params.get("preserve_uvs", False))
    axis_fix = str(params.get("axis_fix", "x_minus_90") or "x_minus_90")
    if axis_fix not in {"x_minus_90", "none"}:
        raise ValueError(f"axis_fix 参数不支持: {axis_fix}")

    validate_model(input_model, "输入模型")
    if not output_model:
        raise ValueError("缺少 output_model")
    if output_model.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"输出模型格式不支持: {output_model.suffix}")
    if not decimate_script.exists():
        raise FileNotFoundError(f"减面脚本不存在: {decimate_script}")

    context.log("读取减面参数", input_model=str(input_model), output_model=str(output_model), axis_fix=axis_fix)
    output_model.parent.mkdir(parents=True, exist_ok=True)

    argv = [
        str(decimate_script),
        "--",
        "--input",
        str(input_model),
        "--output",
        str(output_model),
    ]
    if target_triangles > 0:
        argv.extend(["--target-triangles", str(target_triangles)])
    else:
        argv.extend(["--ratio", str(ratio)])
    if preserve_uvs:
        argv.append("--preserve-uvs")
    argv.extend(["--axis-fix", axis_fix])

    run_script(context, decimate_script, argv)
    if not output_model.exists():
        raise RuntimeError(f"减面完成但输出不存在: {output_model}")

    report_file = context.output_dir / "model_decimate_report.json"
    report = {
        "mode": "blender_script",
        "input_model": str(input_model),
        "output_model": str(output_model),
        "target_triangles": target_triangles,
        "ratio": ratio,
        "preserve_uvs": preserve_uvs,
        "axis_fix": axis_fix,
    }
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "report_file": str(report_file),
        "output_model": str(output_model),
        "summary": report,
    }


def validate_model(path: Path, label: str) -> None:
    if not path.exists():
        raise FileNotFoundError(f"{label}不存在: {path}")
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"{label}格式不支持: {path.suffix}")


def run_script(context: JobContext, script_path: Path, argv: list[str]) -> None:
    previous_argv = sys.argv[:]
    try:
        sys.argv = argv
        context.log("执行真实减面脚本", script_path=str(script_path))
        runpy.run_path(str(script_path), run_name="__main__")
    finally:
        sys.argv = previous_argv
