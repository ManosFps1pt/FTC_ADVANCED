r"""Smooth, low-CPU live robot animation demo exercising every motion link.

Run from workspace root:
    .\.venv-web\Scripts\python.exe -m robot_live_animation.demo_live_robot
"""

from __future__ import annotations

import argparse
import math
import time

from .robot import LiveRobot


def run_demo(
    *,
    open_browser: bool = True,
    duration: float | None = None,
    port: int = 0,
    manual: bool = False,
) -> None:
    """Animate all robot joints smoothly at 30 Hz telemetry / 60 FPS WebGL with minimal CPU."""
    with LiveRobot(open_browser=open_browser, port=port, tick_hz=30.0) as robot:
        print(f"Live Robot 3D Dashboard running at: {robot.url}")
        if manual:
            print("Manual mode: use the sliders in the browser UI. Press Ctrl+C to stop.")
        else:
            print("Animating all motion links smoothly (moving any slider pauses auto-demo for 5s). Press Ctrl+C to stop.")
            robot.spin_shooter(2400)
            robot.spin_intake(420)

        t0 = time.perf_counter()
        cpu_t0 = time.process_time()
        next_wake = t0

        try:
            while True:
                now = time.perf_counter()
                elapsed = now - t0
                if duration is not None and elapsed >= duration:
                    break

                if manual:
                    # The server and ticker handle controls independently.
                    time.sleep(min(0.5, max(0.0, duration - elapsed)) if duration is not None else 0.5)
                    continue

                # Let manual slider controls take over without fighting the demo loop
                user_active = (now - robot.last_remote_command_at) < 5.0
                if not manual and not user_active:
                    turret_deg = 110.0 * math.sin(elapsed * 0.7)
                    hood_deg = -3.0 + 15.0 * math.sin(elapsed * 1.1)
                    flower_deg = 37.5 * (1.0 - math.cos(elapsed * 0.9))
                    stopper_open = math.sin(elapsed * 1.4) > 0.25
                    shooter_rpm = 2400.0 + 600.0 * math.sin(elapsed * 0.5)
                    intake_rpm = 380.0 + 120.0 * math.cos(elapsed * 0.8)
                    fwd = 0.55 * math.sin(elapsed * 0.6)
                    strafe = 0.45 * math.cos(elapsed * 0.6)
                    turn = 0.25 * math.sin(elapsed * 0.4)

                    robot.turn_turret(turret_deg)
                    robot.set_hood(hood_deg)
                    robot.set_flower(flower_deg)
                    robot.set_stopper(stopper_open)
                    robot.spin_shooter(shooter_rpm)
                    robot.spin_intake(intake_rpm)
                    robot.drive(forward=fwd, strafe=strafe, turn=turn, max_rpm=280.0, move_chassis=False)

                # Update at ~30 Hz (WebGL viewer interpolates to locked 60 FPS on GPU)
                next_wake += 1.0 / 30.0
                sleep_s = next_wake - time.perf_counter()
                if sleep_s > 0.0:
                    time.sleep(sleep_s)
                else:
                    next_wake = time.perf_counter()
        except KeyboardInterrupt:
            print("\nStopping demo...")
        finally:
            wall = max(1e-6, time.perf_counter() - t0)
            cpu = time.process_time() - cpu_t0
            print(f"Ran {wall:.2f}s | Python process CPU utilization: {(cpu / wall) * 100.0:.2f}%")
            robot.reset(immediate=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Live 60 FPS robot joint animation demo")
    parser.add_argument("--no-browser", action="store_true", help="Start server without opening a browser tab")
    parser.add_argument("--manual", action="store_true", help="Start idle so you can control all joints via the HUD sliders")
    parser.add_argument("--port", type=int, default=0, help="HTTP/WebSocket port (default: ephemeral free port)")
    parser.add_argument("--duration", type=float, default=None, help="Optional demo duration in seconds")
    args = parser.parse_args()
    run_demo(open_browser=not args.no_browser, duration=args.duration, port=args.port, manual=args.manual)


if __name__ == "__main__":
    main()
