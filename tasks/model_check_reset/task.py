from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from blender_backend.job import JobContext, TaskDefinition


SUPPORTED_EXTENSIONS = {".fbx", ".obj", ".glb", ".gltf", ".blend"}


def register() -> TaskDefinition:
    return TaskDefinition(
        task_id="model_check_reset",
        display_name="模型检查重置",
        description="导入模型后执行基础检查、可选应用变换、清理松散点线并输出处理报告。",
        handler=run,
    )


def run(context: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    input_model = Path(params.get("input_model", "")).expanduser()
    if not input_model.exists():
        raise FileNotFoundError(f"输入模型不存在: {input_model}")
    if input_model.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"不支持的模型格式: {input_model.suffix}")

    export_model = bool(params.get("export_model", True))
    apply_transform = bool(params.get("apply_transform", True))
    apply_unity_axis_fix = bool(params.get("apply_unity_axis_fix", True))
    cleanup_loose = bool(params.get("cleanup_loose", True))
    recalc_normals = bool(params.get("recalc_normals", True))
    output_model = Path(params.get("output_model", "")).expanduser() if params.get("output_model") else context.output_dir / f"{input_model.stem}_Checked{input_model.suffix}"
    if output_model.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"输出模型格式不支持: {output_model.suffix}")
    report_file = context.output_dir / "model_check_report.json"

    context.log("读取模型检查参数", input_model=str(input_model), export_model=export_model)
    report = run_blender_process(
        context,
        input_model=input_model,
        output_model=output_model,
        export_model=export_model,
        apply_transform=apply_transform,
        apply_unity_axis_fix=apply_unity_axis_fix,
        cleanup_loose=cleanup_loose,
        recalc_normals=recalc_normals,
    )
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "report_file": str(report_file),
        "output_model": str(output_model) if export_model else "",
        "summary": report["summary"],
    }


def run_blender_process(
    context: JobContext,
    input_model: Path,
    output_model: Path,
    export_model: bool,
    apply_transform: bool,
    apply_unity_axis_fix: bool,
    cleanup_loose: bool,
    recalc_normals: bool,
) -> dict[str, Any]:
    try:
        import bpy  # type: ignore
    except Exception:
        context.log("未检测到 Blender Python，执行骨架占位输出", level="WARNING")
        output_model.parent.mkdir(parents=True, exist_ok=True)
        if export_model:
            shutil.copy2(input_model, output_model)
        return {
            "mode": "python_stub",
            "input_model": str(input_model),
            "output_model": str(output_model) if export_model else "",
            "summary": {
                "objects": 0,
                "mesh_objects": 0,
                "vertices": 0,
                "triangles": 0,
                "warnings": ["当前在普通 Python 中运行，未执行真实 Blender 模型处理。"],
            },
        }

    clear_scene(bpy)
    imported = import_model(bpy, input_model)
    mesh_objects = [obj for obj in imported if obj.type == "MESH"]
    warnings: list[str] = []
    vertices = 0
    triangles = 0

    for obj in mesh_objects:
        context.log("处理网格", object_name=obj.name)
        bpy.context.view_layer.objects.active = obj
        obj.select_set(True)
        if apply_transform:
            bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        if cleanup_loose:
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.mesh.delete_loose()
            bpy.ops.object.mode_set(mode="OBJECT")
        if recalc_normals:
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.mesh.normals_make_consistent(inside=False)
            bpy.ops.object.mode_set(mode="OBJECT")
        obj.select_set(False)
        vertices += len(obj.data.vertices)
        triangles += sum(len(poly.vertices) - 2 for poly in obj.data.polygons)
        if not obj.data.uv_layers:
            warnings.append(f"{obj.name} 没有 UV")

    if export_model and apply_unity_axis_fix:
        rotate_axis_apply(mesh_objects)

    if export_model:
        export_model_file(bpy, output_model)

    return {
        "mode": "blender",
        "input_model": str(input_model),
        "output_model": str(output_model) if export_model else "",
        "summary": {
            "objects": len(imported),
            "mesh_objects": len(mesh_objects),
            "vertices": vertices,
            "triangles": triangles,
            "warnings": warnings,
        },
    }


def clear_scene(bpy: Any) -> None:
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()


def import_model(bpy: Any, path: Path) -> list[Any]:
    before = set(bpy.data.objects)
    extension = path.suffix.lower()
    if extension == ".fbx":
        bpy.ops.import_scene.fbx(filepath=str(path))
    elif extension == ".obj":
        bpy.ops.wm.obj_import(filepath=str(path))
    elif extension in {".glb", ".gltf"}:
        bpy.ops.import_scene.gltf(filepath=str(path))
    elif extension == ".blend":
        with bpy.data.libraries.load(str(path), link=False) as (data_from, data_to):
            data_to.objects = data_from.objects
        for obj in data_to.objects:
            bpy.context.collection.objects.link(obj)
    return [obj for obj in bpy.data.objects if obj not in before]


def rotate_axis_apply(mesh_objects: list[Any]) -> None:
    import math
    import mathutils

    rotation = mathutils.Matrix.Rotation(math.radians(-90.0), 4, "X")
    for obj in mesh_objects:
        obj.data.transform(rotation)
        obj.data.update()


def export_model_file(bpy: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    extension = path.suffix.lower()
    if extension == ".fbx":
        bpy.ops.export_scene.fbx(
            filepath=str(path),
            use_selection=False,
            apply_unit_scale=True,
            bake_space_transform=False,
            axis_forward="-Z",
            axis_up="Y",
        )
    elif extension == ".obj":
        bpy.ops.wm.obj_export(filepath=str(path))
    elif extension in {".glb", ".gltf"}:
        bpy.ops.export_scene.gltf(filepath=str(path))
    elif extension == ".blend":
        bpy.ops.wm.save_as_mainfile(filepath=str(path))
    else:
        raise ValueError(f"不支持的导出格式: {extension}")
