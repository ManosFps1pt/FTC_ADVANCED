"""Rebuild the low-poly field from the saved CAD-derived scene in Blender.

Run with Blender in background mode against assets/field_lod.blend.
"""
import bpy
import math
from pathlib import Path
from mathutils import Matrix, Vector

ASSETS = Path(__file__).resolve().parent / "assets"
scene = bpy.data.scenes["Field LOD"]
source = bpy.data.scenes["Scene"]
bpy.context.window.scene = source
bpy.context.view_layer.update()

# Keep the actual CAD-derived flower parts, including their orientations.
flower_types = {
    "Flower Backstop": 180,
    "Flower Layer X": 300,
    "Flower Layer C": 500,
    "Flower Layer B": 400,
    "Flower HIPS Pipe": 48,
    "Flower Field Bracket": 180,
    "Flower Under Field Bracket": 120,
    "Flower Peanut Support": 80,
}
parts = []
flower_centers = []
for obj in source.objects:
    if obj.type != "MESH":
        continue
    for label, budget in flower_types.items():
        if label in obj.name:
            parts.append((obj.data, obj.matrix_world.copy(), obj.name, budget))
            if label == "Flower Layer C":
                flower_centers.append(sum((obj.matrix_world @ Vector(v) for v in obj.bound_box), Vector()) / 8)
            break
assert len(parts) == 47, f"Unexpected flower part count: {len(parts)}"

bpy.context.window.scene = scene
scene.name = "Field LOD v2"
scene.frame_set(1)
bpy.context.view_layer.update()
old_pivot = bpy.data.objects["Hive_Seesaw_Pivot"]
moving = [(obj, obj.matrix_world.copy()) for obj in old_pivot.children]
for obj in list(scene.objects):
    if obj.name.startswith(("Flower pipe", "Flower cap", "Flower flap")):
        bpy.data.objects.remove(obj, do_unlink=True)

def new_object(name, data=None):
    obj = bpy.data.objects.new(name, data)
    scene.collection.objects.link(obj)
    return obj

cache = {}
for mesh, world, name, budget in parts:
    key = (mesh.name, budget)
    if key not in cache:
        mesh.calc_loop_triangles()
        count = len(mesh.loop_triangles)
        if count > budget:
            temp = new_object("_flower_reduce", mesh)
            mod = temp.modifiers.new("Reduce flower", "DECIMATE")
            mod.ratio = budget / count
            mod.use_collapse_triangulate = True
            deps = bpy.context.evaluated_depsgraph_get()
            deps.update()
            reduced = bpy.data.meshes.new_from_object(
                temp.evaluated_get(deps), preserve_all_data_layers=True, depsgraph=deps
            )
            bpy.data.objects.remove(temp, do_unlink=True)
            cache[key] = reduced
        else:
            cache[key] = mesh
    obj = new_object(name, cache[key])
    obj.matrix_world = world

# Small metal posts support the purple backstop above the open upper ring.
post_material = bpy.data.materials.new("Flower backstop posts")
post_material.diffuse_color = (.55, .58, .62, 1)
for center in flower_centers:
    outward = Vector((0, 0, 0))
    if abs(center.x) > abs(center.y):
        outward.x = math.copysign(1, center.x)
    else:
        outward.y = math.copysign(1, center.y)
    tangent = Vector((-outward.y, outward.x, 0))
    for sign in (-1, 1):
        point = center + outward * .045 + tangent * (.045 * sign)
        vertices = [
            (point.x + .0025 * math.cos(i * math.tau / 8),
             point.y + .0025 * math.sin(i * math.tau / 8), z)
            for z in (.54, .574) for i in range(8)
        ]
        faces = [tuple(reversed(range(8))), tuple(range(8, 16))]
        faces += [(i, (i + 1) % 8, (i + 1) % 8 + 8, i + 8) for i in range(8)]
        mesh = bpy.data.meshes.new("Backstop post")
        mesh.from_pydata(vertices, [], faces)
        mesh.materials.append(post_material)
        mesh.update()
        new_object("Flower backstop post", mesh)

# CAD is already posed. Logical positive tilt is negative Blender X rotation.
# Remove the CAD pose from the children to establish a horizontal zero.
cad_rotation = {"Red": -30.0, "Blue": 30.0}
pivots = {}
for alliance, x in (("Red", -.324), ("Blue", .324)):
    pivot = new_object(f"Hive_{alliance}_Pivot")
    pivot.empty_display_type = "ARROWS"
    pivot.empty_display_size = .10
    pivot.location = (x, 0, 1.116)
    pivots[alliance] = pivot
bpy.context.view_layer.update()
for obj, world in moving:
    center = sum((world @ Vector(v) for v in obj.bound_box), Vector()) / 8
    alliance = "Red" if center.x < 0 else "Blue"
    pivot = pivots[alliance]
    obj.parent = pivot
    obj.matrix_parent_inverse = Matrix.Identity(4)
    unpose = Matrix.Rotation(math.radians(-cad_rotation[alliance]), 4, "X")
    obj.matrix_basis = unpose @ pivot.matrix_world.inverted() @ world
bpy.data.objects.remove(old_pivot, do_unlink=True)

keys = {
    "Red": [(f, 30 * math.cos((f - 1) * math.tau / 120)) for f in range(1, 362, 30)],
    "Blue": [(f, -30 * math.cos((f - 1) * math.tau / 180)) for f in range(1, 362, 45)],
}
for alliance, pivot in pivots.items():
    for frame, angle in keys[alliance]:
        pivot.rotation_euler.x = math.radians(-angle)
        pivot.keyframe_insert(data_path="rotation_euler", index=0, frame=frame)
    pivot.animation_data.action.name = f"{alliance} HIVE seesaw"
scene.frame_start = 1
scene.frame_end = 361
scene.frame_set(1)
bpy.context.view_layer.update()
scene_meshes = [o for o in scene.objects if o.type == "MESH"]
def triangles(mesh):
    mesh.calc_loop_triangles()
    return len(mesh.loop_triangles)
print("V2 triangles", sum(triangles(o.data) for o in scene_meshes))
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(ASSETS / "field_lod_v2.blend"))

# Batch static geometry and each independently moving HIVE by material.
items = []
for obj in scene_meshes:
    alliance = next((name for name, pivot in pivots.items() if obj.parent == pivot), None)
    items.append((obj.data, obj.matrix_world.copy(), alliance))
export = bpy.data.scenes.new("Field export v2")
bpy.context.window.scene = export
export.render.fps = 30
export.frame_start = 1
export.frame_end = 361
export_pivots = {}
for alliance, x in (("Red", -.324), ("Blue", .324)):
    pivot = new_object(f"Unused_{alliance}")
    scene.collection.objects.unlink(pivot)
    export.collection.objects.link(pivot)
    pivot.name = f"Export_Hive_{alliance}_Pivot"
    pivot.location = (x, 0, 1.116)
    pivot.rotation_euler.x = math.radians(-keys[alliance][0][1])
    export_pivots[alliance] = pivot
bpy.context.view_layer.update()
groups = {}
for mesh, world, alliance in items:
    mat = mesh.materials[0] if mesh.materials else None
    obj = bpy.data.objects.new("Part", mesh)
    export.collection.objects.link(obj)
    obj.matrix_world = world
    groups.setdefault((alliance, mat), []).append(obj)
for (alliance, mat), parts in groups.items():
    mesh = bpy.data.meshes.new("Field batch")
    anchor = bpy.data.objects.new(f"{alliance or 'Static'} {mat.name if mat else 'default'}", mesh)
    export.collection.objects.link(anchor)
    if alliance:
        anchor.parent = export_pivots[alliance]
        anchor.matrix_parent_inverse = export_pivots[alliance].matrix_world.inverted()
    bpy.context.view_layer.update()
    for obj in parts:
        obj.select_set(True)
    anchor.select_set(True)
    bpy.context.view_layer.objects.active = anchor
    bpy.ops.object.join()
    anchor.select_set(False)
for alliance, pivot in export_pivots.items():
    for frame, angle in keys[alliance]:
        pivot.rotation_euler.x = math.radians(-angle)
        pivot.keyframe_insert(data_path="rotation_euler", index=0, frame=frame)
    pivot.animation_data.action.name = f"Export {alliance} HIVE seesaw"
export.frame_set(1)
bpy.ops.export_scene.gltf(
    filepath=str(ASSETS / "field_lod_v2.glb"), export_format="GLB",
    use_active_scene=True, export_cameras=False, export_lights=False,
    export_animations=True,
)
