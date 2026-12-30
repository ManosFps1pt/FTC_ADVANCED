# Robot Live Animation (FTC 25070)

Lightweight, 60 FPS virtual robot twin exported from Blender (`8.76M` -> `74,276` triangles, `2,292` -> `32` draw-group meshes) with a zero-dependency Python joint-control API and WebGL2 dashboard viewer.

## Directory Contents

- `assets/robot.glb` — Optimized, rigged glTF 2.0 binary (`5.5 MB`, `74,276` triangles).
- `assets/robot_rig.json` — Rig manifest defining all 31 motion links, local axes, gear coupling ratios, and joint limits.
- `assets/robot_lowpoly.blend` — Low-poly Blender backup (original source `.blend` untouched).
- `kinematics.py` — Pure-Python joint interpolator & gear-coupling engine (`RobotKinematics`).
- `server.py` — Stdlib `asyncio` HTTP + WebSocket live telemetry server (`LiveViewerServer`).
- `robot.py` — Simple Python controller (`LiveRobot`) with commands for every motion link.
- `viewer/index.html` — Self-contained 60 FPS WebGL2 renderer & interactive HUD (zero external CDN dependencies).
- `demo_live_robot.py` — Smooth full-robot choreography script running with `< 1%` Python CPU usage.
- `smoke_test.py` — Automated verification suite for GLB, rig coupling, CPU usage, and live HTTP/WebSocket streaming.

## Quick Start

Run the live 3D robot demo (opens your browser automatically):

```powershell
D:\projects\FTC_ADVANCED\.venv-web\Scripts\python.exe -m robot_live_animation.demo_live_robot
```

Run the automated smoke tests:

```powershell
D:\projects\FTC_ADVANCED\.venv-web\Scripts\python.exe -m robot_live_animation.smoke_test
```

## Python Motion-Link API

```python
from robot_live_animation import LiveRobot

with LiveRobot() as robot:
    robot.turn_turret(45)                  # Turret yaw [-180, 180] deg (+ coupled drive shaft & servo gears)
    robot.spin_shooter(2800)               # Flywheel RPM (+ interm gear, motor shafts, counter rollers)
    robot.set_hood(10)                     # Shooter hood tilt [-25, 15] deg (+ hood axle & servo gear)
    robot.spin_intake(450)                 # Intake motor RPM (+ all 5 roller layers & lower axle)
    robot.set_flower(65)                   # Front flower arm [0, 80] deg (+ servo gear)
    robot.set_stopper(True)                # Gate stopper servo (True=50 deg, False=0 deg)
    robot.drive(forward=0.6, strafe=0.2, turn=-0.2)  # Mecanum wheels + pulleys
    robot.spin_wheel("fl", 250)            # Individual wheel control ("fl", "fr", "bl", "br")
    robot.set_link("Hood_Axle_Pivot", 30)  # Direct override of any of the 31 links by name
    robot.wait(3.0)
```
