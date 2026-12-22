"""共用 FBX 比例变换和导出回读。"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any, Iterable


def load_bpy() -> Any:
    try:
        import bpy  # type: ignore
    except Exception as exc:
        raise RuntimeError("该任务必须通过 Blender 后台入口运行") from exc
    return bpy


def clear_scene(bpy: Any) -> None:
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for datablocks in (bpy.data.meshes, bpy.data.curves, bpy.data.materials, bpy.data.cameras, bpy.data.lights):
        for datablock in list(datablocks):
            if datablock.users == 0:
                datablocks.remove(datablock)


def import_model(bpy: Any, path: Path) -> list[Any]:
    before = set(bpy.data.objects)
    if path.suffix.lower() == ".fbx":
        bpy.ops.import_scene.fbx(filepath=str(path), automatic_bone_orientation=False, use_prepost_rot=True)
    elif path.suffix.lower() == ".obj":
        bpy.ops.wm.obj_import(filepath=str(path))
    else:
        raise ValueError(f"不支持的导入格式: {path.suffix}")
    return [obj for obj in bpy.data.objects if obj not in before]


def world_bbox(objects: Iterable[Any]) -> tuple[Any, Any, Any]:
    from mathutils import Vector

    points = [obj.matrix_world @ Vector(corner) for obj in objects for corner in obj.bound_box]
    if not points:
        raise RuntimeError("没有可计算包围盒的网格对象")
    lo = Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points)))
    hi = Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points)))
    return lo, hi, hi - lo


def transform_asset(bpy: Any, imported: list[Any], meshes: list[Any], lo: Any, hi: Any, factor: float) -> None:
    from mathutils import Matrix, Vector

    center_xy = Vector(((lo.x + hi.x) / 2.0, (lo.y + hi.y) / 2.0, lo.z))
    if not math.isfinite(factor) or factor <= 0:
        raise ValueError("缩放倍率必须为有限正数")
    # 先将原始底面中心移至原点，再做等比缩放。子级继承根节点变换。
    transform = Matrix.Scale(factor, 4) @ Matrix.Translation(-center_xy)
    for obj in imported:
        if obj.parent not in imported:
            obj.matrix_world = transform @ obj.matrix_world
    bpy.context.view_layer.update()
    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    for obj in meshes:
        obj.select_set(False)


def export_model(bpy: Any, meshes: list[Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.export_scene.fbx(
        filepath=str(path),
        use_selection=True,
        object_types={"MESH"},
        global_scale=1.0,
        apply_unit_scale=True,
        apply_scale_options="FBX_SCALE_UNITS",
        axis_forward="-Z",
        axis_up="Y",
        use_space_transform=True,
        bake_space_transform=False,
        use_mesh_modifiers=False,
        mesh_smooth_type="OFF",
        use_triangles=False,
        path_mode="COPY",
        embed_textures=True,
        add_leaf_bones=False,
    )
    for obj in meshes:
        obj.select_set(False)


def reimport_and_check(bpy: Any, path: Path, source_stats: dict[str, Any], expected_dim: Any) -> dict[str, Any]:
    imported = import_model(bpy, path)
    meshes = [o for o in imported if o.type == "MESH"]
    if not meshes:
        raise RuntimeError(f"输出回读没有网格: {path}")
    lo, hi, dim = world_bbox(meshes)
    stats = mesh_stats(meshes)
    if max(abs(dim[i] - expected_dim[i]) for i in range(3)) > 1e-4:
        raise RuntimeError(f"输出回读尺寸漂移: {path}, {vector_list(dim)}")
    if abs(lo.z) > 1e-4:
        raise RuntimeError(f"输出回读没有落地: {path}, z={lo.z}")
    if stats["vertices"] != source_stats["vertices"] or stats["polygons"] != source_stats["polygons"]:
        raise RuntimeError(f"输出回读拓扑数量变化: {path}, {stats} vs {source_stats}")
    result = {
        "passed": True,
        "dimensions_m": vector_list(dim),
        "bbox_min_m": vector_list(lo),
        "bbox_max_m": vector_list(hi),
        "stats": stats,
        "geometry_counts_preserved": stats["vertices"] == source_stats["vertices"] and stats["polygons"] == source_stats["polygons"],
    }
    for obj in imported:
        bpy.data.objects.remove(obj, do_unlink=True)
    return result


def mesh_stats(objects: Iterable[Any]) -> dict[str, Any]:
    meshes = list(objects)
    image_textures = 0
    for obj in meshes:
        for slot in obj.material_slots:
            material = slot.material
            node_tree = getattr(material, "node_tree", None) if material is not None else None
            if node_tree is None:
                continue
            image_textures += sum(
                1
                for node in node_tree.nodes
                if node.type == "TEX_IMAGE" and getattr(node, "image", None) is not None
            )
    return {
        "vertices": sum(len(obj.data.vertices) for obj in meshes),
        "polygons": sum(len(obj.data.polygons) for obj in meshes),
        "uv_layers": [len(obj.data.uv_layers) for obj in meshes],
        "material_slots": [len(obj.material_slots) for obj in meshes],
        "image_textures": image_textures,
    }


def vector_list(vector: Any) -> list[float]:
    return [float(vector.x), float(vector.y), float(vector.z)]


def object_descriptions(objects: Iterable[Any]) -> list[dict[str, Any]]:
    descriptions: list[dict[str, Any]] = []
    for obj in objects:
        if obj.type == "MESH":
            lo, hi, dim = world_bbox([obj])
            descriptions.append(
                {
                    "name": obj.name,
                    "type": obj.type,
                    "dimensions_m": vector_list(dim),
                    "bbox_min_m": vector_list(lo),
                    "bbox_max_m": vector_list(hi),
                    "location_m": vector_list(obj.matrix_world.translation),
                    "scale": [float(v) for v in obj.scale],
                    "parent": obj.parent.name if obj.parent else None,
                }
            )
        else:
            descriptions.append(
                {
                    "name": obj.name,
                    "type": obj.type,
                    "location_m": vector_list(obj.matrix_world.translation),
                    "scale": [float(v) for v in obj.scale],
                    "parent": obj.parent.name if obj.parent else None,
                }
            )
    return descriptions


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
