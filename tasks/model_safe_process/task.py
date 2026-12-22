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
        task_id="model_safe_process",
        display_name="模型安全预处理",
        description="执行原 Blender 安全预处理脚本，并由底座统一包装日志和结果。",
        handler=run,
    )


def run(context: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    input_model = Path(params.get("input_model", "")).expanduser()
    output_model = Path(params.get("output_model", "")).expanduser()
    safe_script = Path(params.get("safe_script", "")).expanduser()
    merge_distance = float(params.get("merge_distance", 0.0001))
    repair_non_manifold = bool(params.get("repair_non_manifold", False))

    validate_model(input_model, "输入模型")
    if not output_model:
        raise ValueError("缺少 output_model")
    if output_model.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"输出模型格式不支持: {output_model.suffix}")
    if not safe_script.exists():
        raise FileNotFoundError(f"安全预处理脚本不存在: {safe_script}")

    context.log("读取安全预处理参数", input_model=str(input_model), output_model=str(output_model))
    output_model.parent.mkdir(parents=True, exist_ok=True)

    argv = [
        str(safe_script),
        "--",
        "--input",
        str(input_model),
        "--output",
        str(output_model),
        "--merge-distance",
        str(merge_distance),
    ]
    if repair_non_manifold:
        argv.append("--repair-non-manifold")

    run_script(context, safe_script, argv)
    if not output_model.exists():
        raise RuntimeError(f"安全预处理完成但输出不存在: {output_model}")

    report_file = context.output_dir / "model_safe_process_report.json"
    report = {
        "mode": "blender_script",
        "input_model": str(input_model),
        "output_model": str(output_model),
        "merge_distance": merge_distance,
        "repair_non_manifold": repair_non_manifold,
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
        context.log("执行真实安全预处理脚本", script_path=str(script_path))
        runpy.run_path(str(script_path), run_name="__main__")
    finally:
        sys.argv = previous_argv
