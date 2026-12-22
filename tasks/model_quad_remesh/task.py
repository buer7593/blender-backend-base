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
        task_id="model_quad_remesh",
        display_name="Quad Remesher 四边面化",
        description="调用外部提供的 Quad Remesher 脚本和引擎生成四边面模型。",
        handler=run,
    )


def run(context: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    input_model = Path(params.get("input_model", "")).expanduser()
    output_model = Path(params.get("output_model", "")).expanduser()
    quad_remesh_script = Path(params.get("quad_remesh_script", "")).expanduser()
    engine_path = Path(params.get("engine_path", "")).expanduser()

    target_quad_count = int(params.get("target_quad_count", 5000))
    adaptive_size = float(params.get("adaptive_size", 50.0))
    adapt_quad_count = bool(params.get("adapt_quad_count", True))
    use_vertex_color = bool(params.get("use_vertex_color", False))
    use_materials = bool(params.get("use_materials", False))
    use_normals = bool(params.get("use_normals", False))
    autodetect_hard_edges = bool(params.get("autodetect_hard_edges", True))
    symmetry_x = bool(params.get("symmetry_x", False))
    symmetry_y = bool(params.get("symmetry_y", False))
    symmetry_z = bool(params.get("symmetry_z", False))

    validate_model(input_model, "输入模型")
    if not output_model:
        raise ValueError("缺少 output_model")
    if output_model.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"输出模型格式不支持: {output_model.suffix}")
    if not quad_remesh_script.exists():
        raise FileNotFoundError(f"Quad Remesher 脚本不存在: {quad_remesh_script}")
    if not engine_path.exists():
        raise FileNotFoundError(f"Quad Remesher 引擎不存在: {engine_path}")

    context.log(
        "读取 Quad Remesher 参数",
        input_model=str(input_model),
        output_model=str(output_model),
        engine_path=str(engine_path),
    )
    output_model.parent.mkdir(parents=True, exist_ok=True)

    argv = [
        str(quad_remesh_script),
        "--",
        "--input",
        str(input_model),
        "--output",
        str(output_model),
        "--engine",
        str(engine_path),
        "--target-quad-count",
        str(max(1, target_quad_count)),
        "--adaptive-size",
        str(max(0.0, min(100.0, adaptive_size))),
    ]
    if adapt_quad_count:
        argv.append("--adapt-quad-count")
    if use_vertex_color:
        argv.append("--use-vertex-color")
    if use_materials:
        argv.append("--use-materials")
    if use_normals:
        argv.append("--use-normals")
    if autodetect_hard_edges:
        argv.append("--autodetect-hard-edges")
    if symmetry_x:
        argv.append("--symmetry-x")
    if symmetry_y:
        argv.append("--symmetry-y")
    if symmetry_z:
        argv.append("--symmetry-z")

    run_script(context, quad_remesh_script, argv)
    if not output_model.exists():
        raise RuntimeError(f"Quad Remesher 完成但输出不存在: {output_model}")

    report_file = context.output_dir / "model_quad_remesh_report.json"
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "mode": "quad_remesher",
        "input_model": str(input_model),
        "output_model": str(output_model),
        "quad_remesh_script": str(quad_remesh_script),
        "engine_path": str(engine_path),
        "target_quad_count": target_quad_count,
        "adaptive_size": adaptive_size,
        "adapt_quad_count": adapt_quad_count,
        "use_vertex_color": use_vertex_color,
        "use_materials": use_materials,
        "use_normals": use_normals,
        "autodetect_hard_edges": autodetect_hard_edges,
        "symmetry_x": symmetry_x,
        "symmetry_y": symmetry_y,
        "symmetry_z": symmetry_z,
    }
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
        context.log("执行 Quad Remesher 脚本", script_path=str(script_path))
        runpy.run_path(str(script_path), run_name="__main__")
    finally:
        sys.argv = previous_argv
