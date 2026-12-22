"""Free QuadriFlow task. Mesh JSON is in caller-defined coordinates and units."""
import json
import math
from pathlib import Path

from blender_backend.job import TaskDefinition


def register():
    return TaskDefinition('model_quadriflow_remesh', '免费四边面重拓扑（QuadriFlow）',
                          'Blender 内置 QuadriFlow；无需商业插件，不保留 UV。', run)


def run(context, params):
    import bpy
    import bmesh
    from mathutils.bvhtree import BVHTree
    from mathutils import Vector

    src = Path(params['input_mesh']).resolve()
    data = json.loads(src.read_text(encoding='utf-8-sig'))
    verts, faces = data['vertices'], data['faces']
    target = int(params.get('target_faces', 1000))
    if not 16 <= target <= 200000:
        raise ValueError('目标面数需在 16–200000 之间')
    if not verts or not faces:
        raise ValueError('输入网格为空')
    if any(len(v) != 3 or not all(math.isfinite(float(x)) for x in v) for v in verts):
        raise ValueError('顶点坐标无效')
    if any(len(f) < 3 or len(set(f)) != len(f) or any(type(i) is not int or i < 0 or i >= len(verts) for i in f) for f in faces):
        raise ValueError('面索引无效')
    material_ids = data.get('material_ids', [1] * len(faces))
    if len(material_ids) != len(faces):
        raise ValueError('材质 ID 数量与输入面数不匹配')
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    mesh = bpy.data.meshes.new('QuadriFlowInput')
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    try:
        if any(len(e.link_faces) not in (1, 2) for e in bm.edges) or any(not v.link_faces for v in bm.verts):
            raise ValueError('存在非流形边或孤立顶点，请先清理模型')
        if any(f.calc_area() <= 1e-14 for f in bm.faces):
            raise ValueError('存在零面积面，请先清理模型')
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.to_mesh(mesh)
    finally:
        bm.free()
    reference = BVHTree.FromPolygons([Vector(v) for v in verts], faces, all_triangles=False)
    obj = bpy.data.objects.new('QuadriFlowInput', mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    context.log('QuadriFlow 开始', input_vertices=len(verts), input_faces=len(faces), target_faces=target)
    state = bpy.ops.object.quadriflow_remesh(
        mode='FACES', target_faces=target,
        use_mesh_symmetry=False,
        use_preserve_sharp=bool(params.get('preserve_sharp', True)),
        use_preserve_boundary=bool(params.get('preserve_boundary', True)),
        smooth_normals=bool(params.get('smooth_normals', False)),
        seed=int(params.get('seed', 0)))
    if 'FINISHED' not in state:
        raise RuntimeError('QuadriFlow 未生成新网格；请检查输入是否流形、法线是否一致')
    outverts = [list(v.co) for v in obj.data.vertices]
    outfaces = [list(p.vertices) for p in obj.data.polygons]
    if not outfaces or any(len(f) != 4 for f in outfaces):
        raise RuntimeError('输出为空或含非四边面，未导入宿主')
    mids = []
    for p in obj.data.polygons:
        _, _, idx, _ = reference.find_nearest(p.center)
        mids.append(int(material_ids[idx]))
    distances = [reference.find_nearest(Vector(v))[3] for v in outverts]
    report = {
        'engine': 'Blender QuadriFlow', 'blender_version': bpy.app.version_string,
        'input_vertices': len(verts), 'input_faces': len(faces),
        'target_faces': target, 'vertices': len(outverts), 'faces': len(outfaces),
        'quads': len(outfaces), 'uv_preserved': False,
        'material_ids': 'nearest source face; boundaries not constrained',
        'vertex_to_source_max': max(distances),
        'vertex_to_source_rms': math.sqrt(sum(x*x for x in distances)/len(distances)),
        'bounds': [[min(v[k] for v in outverts) for k in range(3)], [max(v[k] for v in outverts) for k in range(3)]]}
    context.output_dir.mkdir(parents=True, exist_ok=True)
    output = context.output_dir / 'mesh.json'
    output.write_text(json.dumps({'vertices': outverts, 'faces': outfaces, 'material_ids': mids, 'report': report}), encoding='utf-8')
    return {'output_mesh': str(output), 'report': report}
