"""在独立后台进程中固定已保存场景，并逐帧提交可复查的图像。"""
from __future__ import annotations

import shutil
from pathlib import Path

from blender_backend.frames import Sequence, digest, fingerprint, interval, manifest
from blender_backend.job import TaskDefinition, render_slot
from blender_backend.state import replace, write_result


def register():
    return TaskDefinition("render_frames", "快照渲染", "按帧校验并显式恢复 PNG 或多层 EXR", run,
                          manages_render_slot=True)


def open_scene(bpy, path):
    result = bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    if "FINISHED" not in result:
        raise RuntimeError("无法打开场景")
    if bpy.data.libraries:
        raise ValueError("请先将外链库本地化，再创建快照")
    scene = bpy.context.scene
    trees = list(bpy.data.node_groups)
    for item in bpy.data.scenes:
        tree = getattr(item, "compositing_node_group", None) or getattr(item, "node_tree", None)
        if tree:
            trees.append(tree)
    if any(node.type == "OUTPUT_FILE" or node.bl_idname == "CompositorNodeOutputFile"
           for tree in trees for node in tree.nodes):
        raise ValueError("场景包含合成器文件输出节点，请先移除以隔离写入")
    if scene.render.use_multiview:
        raise ValueError("请将多视图场景拆为单视图作业")
    return scene


def check_assets(bpy):
    paths = bpy.utils.blend_paths(absolute=True, packed=False)
    # 内置笔刷素材的来源记录会保留在文件中，外链库已在打开时拒绝。
    brushes = Path(bpy.utils.resource_path("LOCAL")) / "datafiles/assets/brushes"
    extra = [p for p in paths if p and not (
        Path(p).suffix.lower() == ".blend" and Path(p).resolve().is_relative_to(brushes.resolve())
    )]
    if extra:
        raise ValueError(f"仍有未打包资源，无法保证快照独立：{extra[:3]}")


def freeze(bpy, ctx, params):
    src = Path(params["scene"]).expanduser().resolve(strict=True)
    folder = ctx.output_dir
    snap = folder / "snapshot.blend"
    if not src.is_file() or src.suffix.lower() != ".blend" or src.is_relative_to(folder):
        raise ValueError("请指定任务目录外已保存的 .blend 文件")
    if snap.exists() or (folder / "manifest.json").exists():
        raise FileExistsError("已有快照，请使用新任务编号")
    available = shutil.disk_usage(folder).free
    if available < src.stat().st_size:
        raise OSError(f"{folder} 可用 {available} 字节，快照至少需要 {src.stat().st_size} 字节")
    source_hash = digest(src)
    scene = open_scene(bpy, src)
    span = [params.get("start", scene.frame_start), params.get("end", scene.frame_end),
            params.get("step", scene.frame_step)]
    interval(*span)
    fmt = params.get("format", "png")
    if fmt not in ("png", "exr"):
        raise ValueError("仅支持 png 和 exr")
    if not scene.camera and not scene.sequence_editor:
        raise ValueError("场景缺少渲染相机")
    ctx.log("打包外部资源", source_sha256=source_hash)
    bpy.ops.file.pack_all()
    check_assets(bpy)
    tmp = folder / f".{ctx.attempt}.blend"
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(filepath=str(tmp), copy=True, check_existing=False):
        raise RuntimeError("无法保存场景快照")
    if digest(src) != source_hash:
        raise ValueError("创建快照期间源文件改变，请重新提交")
    replace(tmp, snap)
    scene = open_scene(bpy, snap)
    check_assets(bpy)
    data = {"schema": 1, "job_id": ctx.job_id, "scene": scene.name,
            "blender": bpy.app.version_string, "build": bpy.app.build_hash.decode(),
            "source_sha256": source_hash, "snapshot_sha256": digest(snap),
            "format": fmt, "range": span, "engine": scene.render.engine}
    (folder / "manifest.sha256").write_text(fingerprint(data), encoding="ascii")
    write_result(folder / "manifest.json", data)
    return scene, data


def run(ctx, params):
    import bpy

    folder = ctx.output_dir
    if "resume_attempt" in params:
        if set(params) != {"resume_attempt"}:
            raise ValueError("续跑不能更改场景或参数")
        data = manifest(folder)
        if (data["blender"], data["build"]) != (bpy.app.version_string, bpy.app.build_hash.decode()):
            raise ValueError("Blender 版本或构建与快照不符")
        scene = open_scene(bpy, folder / "snapshot.blend")
        check_assets(bpy)
    else:
        scene, data = freeze(bpy, ctx, params)

    seq = Sequence(folder, data)
    total = len(seq.frames)
    ids = {"manifest_sha256": seq.binding, "snapshot_sha256": data["snapshot_sha256"]}
    ctx.publish("running", "快照已就绪", total=total, **ids)
    if params.get("snapshot_only"):
        ctx.publish("running", "已保存快照", snapshot_only=True, completed=1, total=1)
        return {**ids, "snapshot_only": True}

    # An asynchronous submit can return as soon as the immutable snapshot is ready.
    # A queued worker need not keep that whole scene resident while waiting.
    def unload():
        nonlocal scene
        if "FINISHED" not in bpy.ops.wm.read_factory_settings(use_empty=True):
            raise RuntimeError("等待前无法卸载场景")
        scene = None

    with render_slot(ctx, on_wait=unload):
        if scene is None:
            if manifest(folder) != data:
                raise ValueError("等待期间快照清单发生变化")
            scene = open_scene(bpy, folder / "snapshot.blend")
            check_assets(bpy)
        ctx.check_cancel()
        return render_sequence(bpy, ctx, scene, seq, data, ids)


def render_sequence(bpy, ctx, scene, seq, data, ids):
    folder = ctx.output_dir
    total = len(seq.frames)
    seq.path.mkdir(exist_ok=True)
    settings = scene.render.image_settings
    if hasattr(settings, "media_type"):
        settings.media_type = "IMAGE" if seq.extension == "png" else "MULTI_LAYER_IMAGE"
    settings.file_format = "PNG" if seq.extension == "png" else "OPEN_EXR_MULTILAYER"
    scene.render.use_file_extension = True
    scene.render.use_overwrite = True
    scene.render.use_placeholder = False
    rendered = reused = 0
    for index, frame in enumerate(seq.frames):
        ctx.progress(index, total, f"核对帧 {frame}", frame=frame, reused=reused, rendered=rendered)
        if seq.valid(frame):
            reused += 1
            continue
        ctx.progress(index, total, f"渲染帧 {frame}", frame=frame, reused=reused, rendered=rendered)
        target = seq.image(frame)
        tmp = target.with_name(f".{ctx.attempt}-{target.name}")
        scene.frame_set(frame)
        if tmp.resolve() != tmp or tmp.exists():
            raise ValueError("临时帧位置不安全或已占用")
        scene.render.filepath = str(tmp)
        try:
            outcome = bpy.ops.render.render(write_still=True)
            if "FINISHED" not in outcome:
                raise RuntimeError(f"帧 {frame} 渲染中止")
            record = seq.describe(frame, tmp)
            replace(tmp, target)
            write_result(target.with_suffix(".json"), record)
        finally:
            tmp.unlink(missing_ok=True)
        rendered += 1
        ctx.log("已写入帧", frame=frame, sha256=record["sha256"])
    ctx.progress(total, total, "正在复核帧序列", reused=reused, rendered=rendered)
    if manifest(folder) != data:
        raise ValueError("运行期间快照清单发生变化")
    check = seq.verify(save=True, check=ctx.check_cancel)
    if not check["ok"]:
        raise RuntimeError(f"最终复核未通过：{check['pending'][:10]}")
    return {**ids, **check, "rendered": rendered, "reused": reused,
            "artifacts": str(folder / "frames.json")}
