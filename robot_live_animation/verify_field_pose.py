"""Verify absolute HIVE orientations in the saved Blender scene."""
import bpy
import math
from mathutils import Vector

scene = bpy.context.scene
skins = [obj for obj in scene.objects if "Hive Goal Top Skin" in obj.name]

def slope(side):
    centers = []
    for obj in skins:
        center = obj.matrix_world @ (sum((Vector(c) for c in obj.bound_box), Vector()) / 8)
        if (center.x < 0) == (side == "red"):
            centers.append(center)
    a, b = sorted(centers, key=lambda p: p.y)
    return math.degrees(math.atan2(b.z - a.z, b.y - a.y))

for frame, side, expected in (
    (1, "red", -30), (1, "blue", 30),
    (31, "red", 0), (46, "blue", 0),
    (61, "red", 30), (91, "blue", -30),
):
    scene.frame_set(frame)
    actual = slope(side)
    print(f"POSE {side} frame {frame}: X-axis slope {actual:.3f} degrees")
    assert abs(actual - expected) < .2, (side, frame, actual, expected)
