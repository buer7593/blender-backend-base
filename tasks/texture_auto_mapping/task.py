from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path
from typing import Any

from blender_backend.job import JobContext, TaskDefinition


SUPPORTED_MODEL_EXTENSIONS = {".fbx", ".obj", ".glb", ".gltf"}
SUPPORTED_TEXTURE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff"}


def register() -> TaskDefinition:
    return TaskDefinition(
        task_id="texture_auto_mapping",
        display_name="贴图一键映射",
        description="统一任务入口，接收源模型、目标模型和贴图，输出重映射贴图与任务报告。",
        handler=run,
    )


def run(context: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    source_models = [Path(path).expanduser() for path in params.get("source_models", [])]
    target_models = [Path(path).expanduser() for path in params.get("target_models", [])]
    source_model = Path(params.get("source_model", "")).expanduser()
    target_model = Path(params.get("target_model", "")).expanduser()
    source_texture = Path(params.get("source_texture", "")).expanduser()
    base_atlas = Path(params.get("base_atlas", "")).expanduser() if params.get("base_atlas") else None
    output_texture = Path(params.get("output_texture", "")).expanduser() if params.get("output_texture") else None
    bake_script = (
        Path(params["bake_script"]).expanduser()
        if params.get("bake_script")
        else Path(__file__).with_name("texture_remap_bake.py")
    )
    resolution = int(params.get("resolution", 2048))
    ray_distance = float(params.get("ray_distance", 0.08))
    margin = int(params.get("margin", 16))
    auto_align = bool(params.get("auto_align", False))

    if not source_models:
        source_models = [source_model]
    if not target_models:
        target_models = [target_model]

    if len(source_models) != len(target_models):
        raise ValueError(f"源模型和目标模型数量必须一致: source={len(source_models)}, target={len(target_models)}")
    for path in source_models:
        validate_file(path, SUPPORTED_MODEL_EXTENSIONS, "源模型")
    for path in target_models:
        validate_file(path, SUPPORTED_MODEL_EXTENSIONS, "目标模型")
    validate_file(source_texture, SUPPORTED_TEXTURE_EXTENSIONS, "源贴图")
    if base_atlas is not None:
        validate_file(base_atlas, SUPPORTED_TEXTURE_EXTENSIONS, "目标图集底图")
    if not bake_script.exists():
        raise FileNotFoundError(f"贴图烘焙脚本不存在: {bake_script}")

    if output_texture is None:
        output_texture = context.output_dir / f"{target_models[0].stem}_BaseColor_Mapped.png"
    report_file = context.output_dir / "texture_mapping_report.json"
    context.log("读取贴图映射参数", source_count=len(source_models), target_count=len(target_models), source_texture=str(source_texture), output_texture=str(output_texture))

    report = run_blender_process(
        context,
        source_models=source_models,
        target_models=target_models,
        source_texture=source_texture,
        base_atlas=base_atlas,
        output_texture=output_texture,
        bake_script=bake_script,
        resolution=resolution,
        ray_distance=ray_distance,
        margin=margin,
        auto_align=auto_align,
    )
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "report_file": str(report_file),
        "output_texture": str(output_texture.resolve()),
        "summary": report["summary"],
    }


def validate_file(path: Path, extensions: set[str], label: str) -> None:
    if not path.exists():
        raise FileNotFoundError(f"{label}不存在: {path}")
    if path.suffix.lower() not in extensions:
        raise ValueError(f"{label}格式不支持: {path.suffix}")


def run_blender_process(
    context: JobContext,
    source_models: list[Path],
    target_models: list[Path],
    source_texture: Path,
    base_atlas: Path | None,
    output_texture: Path,
    bake_script: Path | None,
    resolution: int,
    ray_distance: float,
    margin: int,
    auto_align: bool,
) -> dict[str, Any]:
    try:
        import bpy  # type: ignore # noqa: F401
    except Exception:
        raise RuntimeError("贴图映射任务必须在 Blender Python 中运行。")

    if bake_script is None:
        raise RuntimeError("缺少 bake_script，无法执行真实贴图烘焙逻辑。")

    output_texture.parent.mkdir(parents=True, exist_ok=True)
    argv = [
        str(bake_script.resolve()),
        "--",
        "--source-models",
        *[str(path.resolve()) for path in source_models],
        "--target-models",
        *[str(path.resolve()) for path in target_models],
        "--source-texture",
        str(source_texture.resolve()),
        "--output-texture",
        str(output_texture.resolve()),
        "--resolution",
        str(resolution),
        "--ray-distance",
        str(ray_distance),
        "--margin",
        str(margin),
    ]
    if base_atlas is not None:
        argv.extend(["--base-atlas", str(base_atlas.resolve())])
    if auto_align:
        argv.append("--auto-align")

    previous_argv = sys.argv[:]
    try:
        sys.argv = argv
        context.log("执行真实贴图烘焙脚本", bake_script=str(bake_script))
        runpy.run_path(str(bake_script), run_name="__main__")
    finally:
        sys.argv = previous_argv

    if not output_texture.exists():
        raise RuntimeError(f"贴图烘焙完成但输出不存在: {output_texture}")

    return {
        "mode": "blender_script",
        "source_models": [str(path.resolve()) for path in source_models],
        "target_models": [str(path.resolve()) for path in target_models],
        "source_texture": str(source_texture.resolve()),
        "base_atlas": str(base_atlas) if base_atlas is not None else "",
        "output_texture": str(output_texture.resolve()),
        "summary": {
            "resolution": resolution,
            "ray_distance": ray_distance,
            "margin": margin,
            "auto_align": auto_align,
            "warnings": [],
        },
    }
