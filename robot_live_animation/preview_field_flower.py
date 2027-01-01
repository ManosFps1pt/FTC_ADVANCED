import bpy
from pathlib import Path
from mathutils import Vector

scene = bpy.context.scene
for obj in scene.objects:
    if obj.type == "MESH" and "Flower" not in obj.name:
        obj.hide_render = True
camera_data = bpy.data.cameras.new("Flower preview")
camera = bpy.data.objects.new("Flower preview", camera_data)
scene.collection.objects.link(camera)
target = Vector((.594, -1.73, .28))
camera.location = target + Vector((.55, .8, .42))
camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
camera_data.type = "ORTHO"
camera_data.ortho_scale = .68
scene.camera = camera
scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.light = "STUDIO"
scene.display.shading.color_type = "MATERIAL"
scene.display.shading.show_cavity = True
scene.render.resolution_x = 640
scene.render.resolution_y = 800
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = str(Path(__file__).resolve().parent / "assets" / "field_flower_v2.png")
bpy.ops.render.render(write_still=True)
