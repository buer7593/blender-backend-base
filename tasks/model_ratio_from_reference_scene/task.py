from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from blender_backend.job import JobContext, TaskDefinition
from blender_backend.ratio import (
    load_bpy, clear_scene, import_model, world_bbox, transform_asset,
    export_model, reimport_and_check, mesh_stats, vector_list, sha256,
)


def register() -> TaskDefinition:
    return TaskDefinition(
        task_id="model_ratio_from_reference_scene",
        display_name="按最新 FBX 参考场景调整人比",
        description="读取用户最新提供的合并 FBX，按其中对应网格的实际高度调整源 FBX，并进行回读复核。",
        handler=run,
    )


def run(context: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    reference_scene = Path(params.get("reference_scene", "")).expanduser().resolve()
    input_dir = Path(params.get("input_dir", "")).expanduser().resolve()
    output_dir = Path(params.get("output_dir") or context.output_dir).expanduser().resolve()
    object_map = {str(key): str(value) for key, value in dict(params.get("object_map", {})).items()}
    overwrite = bool(params.get("overwrite", False))
    if not reference_scene.exists():
        raise FileNotFoundError(f"参考 FBX 不存在: {reference_scene}")
    if not input_dir.is_dir():
        raise FileNotFoundError(f"输入目录不存在: {input_dir}")
    if not object_map:
        raise ValueError("object_map 不能为空")

    output_dir.mkdir(parents=True, exist_ok=True)
    bpy = load_bpy()
    clear_scene(bpy)
    reference_objects = import_model(bpy, reference_scene)
    reference_meshes = [obj for obj in reference_objects if obj.type == "MESH"]
    if not reference_meshes:
        raise RuntimeError("最新参考 FBX 没有网格对象")
    reference_by_name = {obj.name: obj for obj in reference_meshes}
    missing_reference_objects = [name for name in object_map if name not in reference_by_name]
    if missing_reference_objects:
        raise ValueError(f"参考 FBX 缺少指定对象: {missing_reference_objects}")
    reference_targets = {
        name: world_bbox([obj])
        for name, obj in reference_by_name.items()
    }
    reference_mesh_names = list(reference_by_name)

    records: list[dict[str, Any]] = []
    context.progress(0, len(object_map), "准备比例检查")
    for index, (reference_name, source_folder) in enumerate(object_map.items(), start=1):
        if not source_folder or Path(source_folder).name != source_folder or source_folder in {".", ".."}:
            raise ValueError("请传入单层源目录名称")
        source_candidates = sorted((input_dir / source_folder).glob("*.fbx"))
        if len(source_candidates) != 1:
            raise FileNotFoundError(f"源目录应有一个 FBX: {input_dir / source_folder}, 实际 {len(source_candidates)}")
        source_path = source_candidates[0]
        reference_lo, reference_hi, reference_dim = reference_targets[reference_name]
        target_height = reference_dim.z

        clear_scene(bpy)
        imported = import_model(bpy, source_path)
        meshes = [obj for obj in imported if obj.type == "MESH"]
        if not meshes:
            raise RuntimeError(f"源模型没有网格: {source_path}")
        source_lo, source_hi, source_dim = world_bbox(meshes)
        source_stats = mesh_stats(meshes)
        factor = target_height / source_dim.z
        transform_asset(bpy, imported, meshes, source_lo, source_hi, factor)
        bpy.context.view_layer.update()
        output_lo, output_hi, output_dim = world_bbox(meshes)
        if abs(output_dim.z - target_height) > 1e-4 or abs(output_lo.z) > 1e-4:
            raise RuntimeError(f"变换后尺寸未匹配参考: {source_folder}, {vector_list(output_dim)}")

        output_path = output_dir / f"{source_folder}_按最新基准_{round(target_height * 100):04d}cm.fbx"
        if output_path.exists() and not overwrite:
            raise FileExistsError(f"输出已存在，未覆盖: {output_path}")
        export_model(bpy, meshes, output_path)
        reimport_check = reimport_and_check(bpy, output_path, source_stats, output_dim)
        record = {
            "index": index,
            "reference_object": reference_name,
            "source_folder": source_folder,
            "source": str(source_path),
            "source_sha256": sha256(source_path),
            "reference_dimensions_m": vector_list(reference_dim),
            "reference_bbox_min_m": vector_list(reference_lo),
            "reference_bbox_max_m": vector_list(reference_hi),
            "source_dimensions_m": vector_list(source_dim),
            "uniform_scale": factor,
            "target_height_m": target_height,
            "output_dimensions_m": vector_list(output_dim),
            "output": str(output_path),
            "output_sha256": sha256(output_path),
            "source_stats": source_stats,
            "fbx_reimport": reimport_check,
        }
        records.append(record)
        context.progress(index, len(object_map), "已检查模型", model=record["source"])
        context.log("按最新参考调整完成", source_folder=source_folder, target_height_m=target_height, output=str(output_path))

    report = {
        "blender": bpy.app.version_string,
        "reference_scene": str(reference_scene),
        "reference_scene_sha256": sha256(reference_scene),
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "reference_mesh_count": len(reference_mesh_names),
        "unpaired_reference_objects": [name for name in reference_mesh_names if name not in object_map],
        "processed_count": len(records),
        "records": records,
    }
    report_file = context.output_dir / "reference_scene_ratio_report.json"
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"report_file": str(report_file), "processed_count": len(records), "output_dir": str(output_dir)}
