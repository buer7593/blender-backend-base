import argparse
import os
import sys

import bpy
from mathutils import Vector


SUPPORTED_MODEL_EXTENSIONS = {".fbx", ".obj", ".glb", ".gltf"}


def parse_args():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []

    parser = argparse.ArgumentParser(description="Bake a source base color texture to a target model UV set.")
    parser.add_argument("--source-model")
    parser.add_argument("--target-model")
    parser.add_argument("--source-models", nargs="+")
    parser.add_argument("--target-models", nargs="+")
    parser.add_argument("--source-texture", required=True)
    parser.add_argument("--base-atlas")
    parser.add_argument("--output-texture", required=True)
    parser.add_argument("--resolution", type=int, default=2048)
    parser.add_argument("--ray-distance", type=float, default=0.08)
    parser.add_argument("--margin", type=int, default=16)
    parser.add_argument("--auto-align", action="store_true")
    return parser.parse_args(argv)


def clear_scene():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()


def import_model(path):
    before = set(bpy.data.objects)
    extension = os.path.splitext(path)[1].lower()
    if extension == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif extension == ".obj":
        bpy.ops.wm.obj_import(filepath=path)
    elif extension in {".glb", ".gltf"}:
        bpy.ops.import_scene.gltf(filepath=path)
    else:
        raise RuntimeError("Unsupported model extension: " + extension)

    imported = [obj for obj in bpy.data.objects if obj not in before and obj.type == "MESH"]
    if not imported:
        raise RuntimeError("No mesh object imported from: " + path)
    return imported


def import_model_group(paths):
    imported = []
    for path in paths:
        imported.append(import_model(path))
    return imported


def join_meshes(objects, name):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]
    if len(objects) > 1:
        bpy.ops.object.join()
    result = bpy.context.view_layer.objects.active
    result.name = name
    return result


def flatten_object_groups(object_groups):
    return [obj for group in object_groups for obj in group]


def pair_name(index, source_paths, target_paths):
    return "PAIR_{} source={} target={}".format(index + 1, os.path.basename(source_paths[index]), os.path.basename(target_paths[index]))


def ensure_target_has_uv(target):
    mesh = target.data
    if not mesh.uv_layers or len(mesh.uv_layers) == 0:
        raise RuntimeError("Target model has no UV. v1 requires an existing target UV.")


def uv_range(uv_layer):
    coords = [loop.uv for loop in uv_layer.data]
    if not coords:
        raise RuntimeError("Target active UV has no coordinates.")

    min_u = min(coord.x for coord in coords)
    max_u = max(coord.x for coord in coords)
    min_v = min(coord.y for coord in coords)
    max_v = max(coord.y for coord in coords)
    return min_u, max_u, min_v, max_v


def format_uv_range(bounds):
    return "u={:.6f}..{:.6f}, v={:.6f}..{:.6f}".format(bounds[0], bounds[1], bounds[2], bounds[3])


def uv_needs_wrapping(bounds):
    min_u, max_u, min_v, max_v = bounds
    return min_u < 0.0 or max_u > 1.0 or min_v < 0.0 or max_v > 1.0


def set_active_uv(mesh, uv_layer):
    mesh.uv_layers.active = uv_layer
    if hasattr(uv_layer, "active_render"):
        uv_layer.active_render = True


def prepare_target_bake_uv(target, label="TARGET_UV"):
    mesh = target.data
    active_uv = mesh.uv_layers.active
    if active_uv is None:
        raise RuntimeError("Target model has no active UV.")

    bounds = uv_range(active_uv)
    print("{} active={}".format(label, active_uv.name))
    print("{} original_range={}".format(label, format_uv_range(bounds)))

    if not uv_needs_wrapping(bounds):
        set_active_uv(mesh, active_uv)
        print("{} bake_uv={} wrapped=False".format(label, active_uv.name))
        return active_uv.name

    bake_uv = mesh.uv_layers.new(name="TextureRemap_BakeUV")
    for index, source_loop in enumerate(active_uv.data):
        bake_uv.data[index].uv = (source_loop.uv.x % 1.0, source_loop.uv.y % 1.0)

    set_active_uv(mesh, bake_uv)
    wrapped_bounds = uv_range(bake_uv)
    print("{} bake_uv={} wrapped=True".format(label, bake_uv.name))
    print("{} wrapped_range={}".format(label, format_uv_range(wrapped_bounds)))
    return bake_uv.name


def world_bounds(obj):
    bpy.context.view_layer.update()
    corners = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
    min_corner = Vector((min(corner.x for corner in corners), min(corner.y for corner in corners), min(corner.z for corner in corners)))
    max_corner = Vector((max(corner.x for corner in corners), max(corner.y for corner in corners), max(corner.z for corner in corners)))
    center = (min_corner + max_corner) * 0.5
    size = max_corner - min_corner
    return center, size


def max_dimension(size):
    return max(size.x, size.y, size.z)


def align_source_to_target(source, target):
    source_center, source_size = world_bounds(source)
    target_center, target_size = world_bounds(target)
    source_max = max_dimension(source_size)
    target_max = max_dimension(target_size)
    if source_max <= 0.000001:
        raise RuntimeError("Source model bounds are too small to align.")
    if target_max <= 0.000001:
        raise RuntimeError("Target model bounds are too small to align.")

    scale_factor = target_max / source_max
    source.scale = source.scale * scale_factor
    bpy.context.view_layer.update()

    scaled_source_center, _ = world_bounds(source)
    translation = target_center - scaled_source_center
    source.location = source.location + translation
    bpy.context.view_layer.update()

    print("AUTO_ALIGN source_center_before={}".format(tuple(round(value, 6) for value in source_center)))
    print("AUTO_ALIGN source_size_before={}".format(tuple(round(value, 6) for value in source_size)))
    print("AUTO_ALIGN target_center={}".format(tuple(round(value, 6) for value in target_center)))
    print("AUTO_ALIGN target_size={}".format(tuple(round(value, 6) for value in target_size)))
    print("AUTO_ALIGN scale_factor={:.6f}".format(scale_factor))
    print("AUTO_ALIGN translation={}".format(tuple(round(value, 6) for value in translation)))


def align_object_group_to_target(source_objects, target_objects, label):
    source = join_meshes(source_objects, label + "_Source_Align")
    target = join_meshes(target_objects, label + "_Target_Align")
    align_source_to_target(source, target)
    return source, target


def create_source_material(texture_path):
    material = bpy.data.materials.new("Source_BaseColor_Material")
    material.use_nodes = True
    nodes = material.node_tree.nodes
    bsdf = nodes.get("Principled BSDF")
    texture = nodes.new(type="ShaderNodeTexImage")
    image = bpy.data.images.load(texture_path)
    image.colorspace_settings.name = "sRGB"
    texture.image = image
    material.node_tree.links.new(texture.outputs["Color"], bsdf.inputs["Base Color"])
    return material


def create_bake_image(output_path, resolution):
    image = bpy.data.images.new("Remapped_BaseColor", width=resolution, height=resolution, alpha=True)
    image.generated_color = (0, 0, 0, 0)
    image.filepath_raw = output_path
    image.file_format = "PNG"
    image.colorspace_settings.name = "sRGB"
    return image


def create_target_bake_material(output_path, resolution):
    material = bpy.data.materials.new("Target_Bake_Material")
    material.use_nodes = True
    nodes = material.node_tree.nodes
    texture = nodes.new(type="ShaderNodeTexImage")
    image = create_bake_image(output_path, resolution)
    texture.image = image
    nodes.active = texture
    return material, image, texture


def prepare_render_settings(args):
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.render.bake.use_selected_to_active = True
    scene.render.bake.cage_extrusion = args.ray_distance
    scene.render.bake.max_ray_distance = args.ray_distance
    scene.render.bake.margin = args.margin
    scene.render.bake.use_clear = True
    print("BAKE use_clear={}".format(scene.render.bake.use_clear))


def load_base_atlas_pixels(path, resolution):
    base_image = bpy.data.images.load(path)
    original_width, original_height = base_image.size[0], base_image.size[1]
    if original_width != resolution or original_height != resolution:
        print("BASE_ATLAS resize from={}x{} to={}x{}".format(original_width, original_height, resolution, resolution))
        base_image.scale(resolution, resolution)
    else:
        print("BASE_ATLAS size={}x{}".format(original_width, original_height))

    pixels = list(base_image.pixels)
    bpy.data.images.remove(base_image)
    return pixels


def create_gray_base_pixels(resolution):
    print("BASE_ATLAS composite=True default=gray")
    return [0.5, 0.5, 0.5, 1.0] * (resolution * resolution)


def composite_bake_over_base(image, base_atlas_path, resolution):
    if base_atlas_path:
        print("BASE_ATLAS composite=True path={}".format(base_atlas_path))
        output_pixels = load_base_atlas_pixels(base_atlas_path, resolution)
    else:
        output_pixels = create_gray_base_pixels(resolution)
    bake_pixels = list(image.pixels)
    covered = 0

    for index in range(0, len(bake_pixels), 4):
        alpha = bake_pixels[index + 3]
        color_sum = bake_pixels[index] + bake_pixels[index + 1] + bake_pixels[index + 2]
        if alpha > 0.001 or color_sum > 0.001:
            output_pixels[index] = bake_pixels[index]
            output_pixels[index + 1] = bake_pixels[index + 1]
            output_pixels[index + 2] = bake_pixels[index + 2]
            output_pixels[index + 3] = 1.0
            covered += 1

    print("BASE_ATLAS covered_pixels={}".format(covered))
    if covered == 0:
        raise RuntimeError("Bake produced no covered pixels; refusing to overwrite base atlas output.")

    image.pixels.foreach_set(output_pixels)
    image.update()


def resolve_model_paths(args):
    source_paths = args.source_models if args.source_models else ([args.source_model] if args.source_model else [])
    target_paths = args.target_models if args.target_models else ([args.target_model] if args.target_model else [])
    if not source_paths:
        raise RuntimeError("No source model paths were provided.")
    if not target_paths:
        raise RuntimeError("No target model paths were provided.")
    if len(source_paths) != len(target_paths):
        raise RuntimeError("Source and target model counts must match. source={}, target={}".format(len(source_paths), len(target_paths)))
    return source_paths, target_paths


def bake(args):
    clear_scene()
    source_paths, target_paths = resolve_model_paths(args)
    print("MODEL_GROUP source_count={} target_count={}".format(len(source_paths), len(target_paths)))
    source_groups = import_model_group(source_paths)
    target_groups = import_model_group(target_paths)

    if args.auto_align:
        aligned_sources = []
        aligned_targets = []
        for index, (source_objects, target_objects) in enumerate(zip(source_groups, target_groups)):
            print(pair_name(index, source_paths, target_paths))
            source, target = align_object_group_to_target(source_objects, target_objects, "Pair_{}".format(index + 1))
            aligned_sources.append([source])
            aligned_targets.append([target])
        source_groups = aligned_sources
        target_groups = aligned_targets

    for index, target_objects in enumerate(target_groups):
        for target_object in target_objects:
            ensure_target_has_uv(target_object)
            prepare_target_bake_uv(target_object, "TARGET_UV pair={} object={}".format(index + 1, target_object.name))

    source = join_meshes(flatten_object_groups(source_groups), "Source_Group")
    target = join_meshes(flatten_object_groups(target_groups), "Target_Group")

    source.data.materials.clear()
    source.data.materials.append(create_source_material(args.source_texture))

    target.data.materials.clear()
    target_material, image, bake_node = create_target_bake_material(args.output_texture, args.resolution)
    target.data.materials.append(target_material)
    target_material.node_tree.nodes.active = bake_node

    prepare_render_settings(args)

    bpy.ops.object.select_all(action="DESELECT")
    source.select_set(True)
    target.select_set(True)
    bpy.context.view_layer.objects.active = target

    bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"})
    composite_bake_over_base(image, args.base_atlas, args.resolution)
    image.save()

    if not os.path.exists(args.output_texture):
        raise RuntimeError("Bake finished but output texture was not created: " + args.output_texture)


def main():
    args = parse_args()
    source_paths, target_paths = resolve_model_paths(args)
    required_paths = source_paths + target_paths + [args.source_texture]
    if args.base_atlas:
        required_paths.append(args.base_atlas)

    for path in required_paths:
        if not os.path.exists(path):
            raise RuntimeError("Input file does not exist: " + path)

    os.makedirs(os.path.dirname(args.output_texture), exist_ok=True)
    bake(args)
    print("Texture remap bake completed: " + args.output_texture)


if __name__ == "__main__":
    main()
