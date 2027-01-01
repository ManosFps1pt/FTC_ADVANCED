# Robot Live Animation (FTC 25070)

Interactive FTC 25070 robot twin with a Python motion controller and a self-contained WebGL2 viewer.

## Rendering and idle behavior

The viewer loads `assets/field_lod_v2.glb`, a 38,308-triangle field with transparent perimeter panels, metal rails, CAD-derived flowers, and independent HIVE pivots. Pollen, nectar, and small fasteners are omitted. If loading fails, the viewer uses a schematic tile layout.

Use the red and blue Hive Seesaws sliders or animation buttons in the dashboard. Red starts at +30 degrees and blue at -30 degrees. Reset restores those positions. Python exposes `set_hive_tilt(degrees, alliance="red")` and `animate_hive(enabled=True, alliance="blue")` on `LiveRobot`. Each angle is absolute and limited to -30 through +30 degrees. Positive HIVE tilt corresponds to negative rotation about the field X axis. The Blender scene and GLB contain separate animations for each HIVE.

The editable Blender scene is `assets/field_lod_v2.blend`. The GLB combines geometry by material and separates both moving HIVEs from the stationary field. Its glass uses glTF alpha blending. Browser rendering during motion still requires graphics resources.

The viewer draws on demand when controls, camera, or motion change. Continuous drawing occurs during rotation, interpolation, or the optional FPS benchmark. Rendering is capped at two million pixels. Hidden tabs stop drawing. The Python ticker sleeps when all joints, the chassis, and the hive are stationary and wakes on commands.

## Directory Contents

- assets/robot.glb - Rigged glTF 2.0 binary.
- assets/robot_rig.json - Motion links, axes, coupling ratios, and limits.
- kinematics.py - Pure-Python motion engine.
- server.py - Standard-library HTTP and WebSocket server.
- robot.py - Python controller.
- viewer/index.html - WebGL2 viewer and controls.
- demo_live_robot.py - Automatic and manual demo.
- smoke_test.py - Automated checks.

## Quick Start

Run the manual dashboard from the workspace root:

```powershell
.\.venv-web\Scripts\python.exe -m robot_live_animation.demo_live_robot --manual
```

Omit --manual for the automatic demonstration. Use the Field camera preset for a full-field view.

Run the automated smoke tests:

```powershell
.\.venv-web\Scripts\python.exe -m robot_live_animation.smoke_test
```

## Python Motion-Link API

```python
from robot_live_animation import LiveRobot

with LiveRobot() as robot:
    robot.turn_turret(45)
    robot.spin_shooter(2800)
    robot.set_hood(12)
    robot.spin_intake(450)
    robot.set_flower(65)
    robot.set_stopper(True)
    robot.drive(forward=0.6, strafe=0.2, turn=-0.2)
    robot.spin_wheel("fl", 250)
    robot.set_link("Hood_Axle_Pivot", 30)
    robot.wait(3.0)
```
