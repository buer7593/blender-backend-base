from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from blender_backend.job import JobContext, TaskDefinition
from blender_backend.ratio import (
    load_bpy, clear_scene, import_model, world_bbox, transform_asset,
    export_model, reimport_and_check, mesh_stats, vector_list, object_descriptions, sha256,
)


SUPPORTED_MODEL_EXTENSIONS = {".fbx", ".obj"}


def register() -> TaskDefinition:
    return TaskDefinition(
        task_id="model_ratio_batch",
        display_name="人物比例批量调整",
        description="使用人物模型作为比例基准，对一批 FBX 资产执行等比缩放、落地、导出和回读复核。",
        handler=run,
    )


def run(context: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    reference_model = Path(params.get("reference_model", "")).expanduser().resolve()
    input_dir = Path(params.get("input_dir", "")).expanduser().resolve()
    output_dir = Path(params.get("output_dir") or context.output_dir).expanduser().resolve()
    mode = str(params.get("mode", "inspect")).lower()
    reference_unit_scale = float(params.get("reference_unit_scale", 1.0))
    if reference_unit_scale <= 0:
        raise ValueError("reference_unit_scale 必须为正数")
    if not reference_model.exists():
        raise FileNotFoundError(f"人物基准模型不存在: {reference_model}")
    if reference_model.suffix.lower() not in SUPPORTED_MODEL_EXTENSIONS:
        raise ValueError(f"人物基准模型格式不支持: {reference_model.suffix}")
    if not input_dir.exists() or not input_dir.is_dir():
        raise FileNotFoundError(f"批量输入目录不存在: {input_dir}")
    if mode not in {"inspect", "process"}:
        raise ValueError("mode 只支持 inspect 或 process")

    input_paths = sorted(
        p for p in input_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in {".fbx"}
    )
    if not input_paths:
        raise FileNotFoundError(f"输入目录中没有 FBX: {input_dir}")

    target_heights = parse_target_heights(params.get("target_heights", {}))
    report_file = context.output_dir / ("inspection.json" if mode == "inspect" else "ratio_batch_report.json")
    context.log(
        "读取人物比例批处理参数",
        mode=mode,
        reference_model=str(reference_model),
        input_dir=str(input_dir),
        input_count=len(input_paths),
        output_dir=str(output_dir),
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    bpy = load_bpy()
    clear_scene(bpy)
    reference_objects = import_model(bpy, reference_model)
    reference_meshes = [o for o in reference_objects if o.type == "MESH"]
    if not reference_meshes:
        raise RuntimeError(f"人物基准模型未导入网格: {reference_model}")
    reference_lo, reference_hi, reference_dim = world_bbox(reference_meshes)
    reference_stats = mesh_stats(reference_meshes)
    reference_descriptions = object_descriptions(reference_objects)
    reference_height = reference_dim.z * reference_unit_scale
    if reference_height <= 0:
        raise RuntimeError(f"人物基准模型高度无效: {reference_height}")

    records: list[dict[str, Any]] = []
    context.progress(0, len(input_paths), "准备比例检查")
    for index, source in enumerate(input_paths, start=1):
        clear_scene(bpy)
        imported = import_model(bpy, source)
        meshes = [o for o in imported if o.type == "MESH"]
        if not meshes:
            raise RuntimeError(f"模型未导入网格: {source}")
        lo, hi, dim = world_bbox(meshes)
        source_stats = mesh_stats(meshes)
        record: dict[str, Any] = {
            "index": index,
            "name": source.parent.name,
            "source": str(source),
            "source_sha256": sha256(source),
            "source_dimensions_m": vector_list(dim),
            "source_bbox_min_m": vector_list(lo),
            "source_bbox_max_m": vector_list(hi),
            "source_stats": source_stats,
            "parented_objects": sum(1 for o in imported if o.parent is not None),
            "objects": len(imported),
        }
        if mode == "process":
            target_height = target_heights.get(source.parent.name)
            if target_height is None:
                target_height = target_heights.get(source.stem)
            if target_height is None or target_height <= 0:
                raise ValueError(f"缺少有效目标高度: {source.parent.name}")
            output_path = output_dir / f"{source.parent.name}_人比_{round(target_height * 100):04d}cm.fbx"
            if output_path.exists() and not bool(params.get("overwrite", False)):
                raise FileExistsError(f"输出已存在，未覆盖: {output_path}")
            factor = target_height / dim.z
            transform_asset(bpy, imported, meshes, lo, hi, factor)
            bpy.context.view_layer.update()
            lo2, hi2, dim2 = world_bbox(meshes)
            if abs(dim2.z - target_height) > 1e-4 or abs(lo2.z) > 1e-4:
                raise RuntimeError(f"变换后尺寸未达标: {source.parent.name}, {vector_list(dim2)}, z={lo2.z}")
            export_model(bpy, meshes, output_path)
            output_hash = sha256(output_path)
            reimport_check = reimport_and_check(bpy, output_path, source_stats, dim2)
            record.update(
                {
                    "target_height_m": target_height,
                    "uniform_scale": factor,
                    "output": str(output_path),
                    "output_sha256": output_hash,
                    "output_dimensions_m": vector_list(dim2),
                    "output_bbox_min_m": vector_list(lo2),
                    "output_bbox_max_m": vector_list(hi2),
                    "output_stats": mesh_stats(meshes),
                    "fbx_reimport": reimport_check,
                }
            )
            context.log(
                "完成模型比例调整",
                index=index,
                asset=source.parent.name,
                target_height_m=target_height,
                uniform_scale=factor,
                output=str(output_path),
            )
        records.append(record)
        context.progress(index, len(input_paths), "已检查模型", model=str(source))

    report = {
        "blender": bpy.app.version_string,
        "unit": "meter",
        "mode": mode,
        "reference_model": str(reference_model),
        "reference_sha256": sha256(reference_model),
        "reference_unit_scale": reference_unit_scale,
        "reference_dimensions_raw": vector_list(reference_dim),
        "reference_bbox_min_raw": vector_list(reference_lo),
        "reference_bbox_max_raw": vector_list(reference_hi),
        "reference_dimensions_m": [v * reference_unit_scale for v in vector_list(reference_dim)],
        "reference_height_m": reference_height,
        "reference_stats": reference_stats,
        "reference_objects": reference_descriptions,
        "input_dir": str(input_dir),
        "input_count": len(input_paths),
        "records": records,
        "target_heights_m": target_heights,
    }
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "report_file": str(report_file),
        "mode": mode,
        "reference_height_m": reference_height,
        "input_count": len(input_paths),
        "output_dir": str(output_dir) if mode == "process" else "",
    }


def parse_target_heights(value: Any) -> dict[str, float]:
    if not isinstance(value, dict):
        return {}
    return {str(key): float(height) for key, height in value.items()}
