from pathlib import Path

import bpy


root = Path(__file__).resolve().parent
for obj in bpy.data.objects:
    obj.select_set(True)
bpy.ops.object.delete()

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0))
cube = bpy.context.object
cube.name = "BackendSampleCube"
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

uv = cube.data.uv_layers.new(name="UVMap")
for loop in uv.data:
    loop.uv = (0.25, 0.25)

for name in ("sample_model.fbx", "source_model.fbx", "target_model.fbx"):
    bpy.ops.export_scene.fbx(filepath=str(root / name), use_selection=False)

image = bpy.data.images.new("source_basecolor", width=16, height=16)
pixels = []
for y in range(16):
    for x in range(16):
        pixels.extend((x / 15.0, y / 15.0, 0.25, 1.0))
image.pixels = pixels
image.filepath_raw = str(root / "source_basecolor.png")
image.file_format = "PNG"
image.save()
