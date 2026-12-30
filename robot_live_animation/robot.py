"""Simple, low-CPU Python API to animate every joint of the virtual FTC 25070 robot."""

from __future__ import annotations

import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from .kinematics import DEFAULT_RIG_PATH, RobotKinematics
from .server import LiveViewerServer


class LiveRobot:
    """Interactive controller for the virtual robot with optional live 60 FPS WebGL viewer.

    Example:
        with LiveRobot() as robot:
            robot.turn_turret(45)
            robot.spin_shooter(2800)
            robot.set_hood(12)
            robot.wait(2.0)
    """

    def __init__(
        self,
        *,
        rig_path: Path = DEFAULT_RIG_PATH,
        host: str = "127.0.0.1",
        port: int = 0,
        open_browser: bool = True,
        tick_hz: float = 30.0,
        headless: bool = False,
    ) -> None:
        self.kinematics = RobotKinematics(rig_path=rig_path)
        self._lock = threading.Lock()
        self._open_browser = open_browser
        self._headless = headless
        self._tick_dt = 1.0 / max(1.0, float(tick_hz))
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._server: LiveViewerServer | None = (
            None
            if headless
            else LiveViewerServer(
                get_state=self.get_state,
                on_command=self._handle_remote_command,
                host=host,
                port=port,
            )
        )
        self._last_broadcast: dict[str, Any] | None = None
        self.last_remote_command_at: float = 0.0

    @property
    def url(self) -> str | None:
        return self._server.url if self._server is not None else None

    def start(self) -> str | None:
        """Start the kinematics ticker and (unless headless) the live viewer server."""
        url: str | None = None
        if self._server is not None:
            url = self._server.start()
        if self._worker is None or not self._worker.is_alive():
            self._stop_event.clear()
            self._worker = threading.Thread(target=self._run_ticker, name="RobotKinematicsTicker", daemon=True)
            self._worker.start()
        if url and self._open_browser:
            webbrowser.open(url)
        return url

    def stop(self) -> None:
        """Stop the kinematics ticker and viewer server cleanly."""
        self._stop_event.set()
        if self._worker is not None:
            self._worker.join(timeout=2.0)
        if self._server is not None:
            self._server.stop()

    def __enter__(self) -> LiveRobot:
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()

    # ------------------------------------------------------------------
    # Simple motion-link commands
    # ------------------------------------------------------------------

    def turn_turret(self, angle_deg: float, *, immediate: bool = False) -> float:
        with self._lock:
            return self.kinematics.turn_turret(angle_deg, immediate=immediate)

    def spin_shooter(self, rpm: float, *, immediate: bool = False) -> float:
        with self._lock:
            return self.kinematics.spin_shooter(rpm, immediate=immediate)

    def set_hood(self, angle_deg: float, *, immediate: bool = False) -> float:
        with self._lock:
            return self.kinematics.set_hood(angle_deg, immediate=immediate)

    def spin_intake(self, rpm: float, *, immediate: bool = False) -> float:
        with self._lock:
            return self.kinematics.spin_intake(rpm, immediate=immediate)

    def set_flower(self, angle_deg: float, *, immediate: bool = False) -> float:
        with self._lock:
            return self.kinematics.set_flower(angle_deg, immediate=immediate)

    def open_flower(self, *, immediate: bool = False) -> float:
        return self.set_flower(80.0, immediate=immediate)

    def close_flower(self, *, immediate: bool = False) -> float:
        return self.set_flower(0.0, immediate=immediate)

    def set_stopper(self, angle_or_open: float | bool, *, immediate: bool = False) -> float:
        with self._lock:
            return self.kinematics.set_stopper(angle_or_open, immediate=immediate)

    def open_stopper(self, *, immediate: bool = False) -> float:
        return self.set_stopper(True, immediate=immediate)

    def close_stopper(self, *, immediate: bool = False) -> float:
        return self.set_stopper(False, immediate=immediate)

    def spin_wheel(self, wheel: str, rpm: float, *, immediate: bool = False) -> float:
        with self._lock:
            return self.kinematics.spin_wheel(wheel, rpm, immediate=immediate)

    def spin_wheels(
        self,
        fl_rpm: float,
        fr_rpm: float,
        bl_rpm: float,
        br_rpm: float,
        *,
        immediate: bool = False,
    ) -> tuple[float, float, float, float]:
        with self._lock:
            return self.kinematics.spin_wheels(fl_rpm, fr_rpm, bl_rpm, br_rpm, immediate=immediate)

    def drive(
        self,
        forward: float = 0.0,
        strafe: float = 0.0,
        turn: float = 0.0,
        *,
        max_rpm: float = 300.0,
        move_chassis: bool = False,
        immediate: bool = False,
    ) -> tuple[float, float, float, float]:
        with self._lock:
            return self.kinematics.drive(
                forward,
                strafe,
                turn,
                max_rpm=max_rpm,
                move_chassis=move_chassis,
                immediate=immediate,
            )

    def set_pose(self, x: float = 0.0, z: float = 0.0, heading_deg: float = 0.0) -> None:
        with self._lock:
            self.kinematics.set_pose(x, z, heading_deg)

    def reset_pose(self) -> None:
        self.set_pose(0.0, 0.0, 0.0)

    def set_link(
        self,
        link_name: str,
        value: float,
        *,
        is_rpm: bool | None = None,
        immediate: bool = False,
    ) -> float:
        with self._lock:
            return self.kinematics.set_link(link_name, value, is_rpm=is_rpm, immediate=immediate)

    def clear_link_override(self, link_name: str | None = None) -> None:
        with self._lock:
            self.kinematics.clear_link_override(link_name)

    def apply_telemetry(self, packet: dict[str, Any], *, immediate: bool = False) -> None:
        with self._lock:
            self.kinematics.apply_telemetry(packet, immediate=immediate)

    def stop_all(self, *, immediate: bool = False) -> None:
        with self._lock:
            self.kinematics.stop_all(immediate=immediate)

    def reset(self, *, immediate: bool = False) -> None:
        with self._lock:
            self.kinematics.reset(immediate=immediate)

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            return self.kinematics.snapshot()

    def get_link_angle(self, link_name: str) -> float:
        with self._lock:
            return self.kinematics.angles_deg[link_name]

    def list_links(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "node": m.node,
                    "parent": m.parent,
                    "role": m.role,
                    "unit": m.unit,
                    "coupled_to": m.coupled_to,
                    "ratio": m.ratio,
                    "min_deg": m.min_deg,
                    "max_deg": m.max_deg,
                }
                for m in self.kinematics.links.values()
            ]

    @staticmethod
    def wait(seconds: float) -> None:
        """Sleep cleanly without consuming CPU."""
        if seconds > 0.0:
            time.sleep(seconds)

    # ------------------------------------------------------------------
    # Background low-CPU loop & remote command bridge
    # ------------------------------------------------------------------

    def _run_ticker(self) -> None:
        last = time.perf_counter()
        while not self._stop_event.is_set():
            now = time.perf_counter()
            dt = now - last
            last = now
            with self._lock:
                self.kinematics.step(dt)
                snap = self.kinematics.snapshot()
            if self._server is not None and snap != self._last_broadcast:
                self._server.broadcast_state(snap)
                self._last_broadcast = snap
            # Sleep remaining tick budget so CPU stays near 0%
            elapsed = time.perf_counter() - now
            sleep_for = self._tick_dt - elapsed
            if sleep_for > 0.001:
                self._stop_event.wait(sleep_for)

    def _handle_remote_command(self, cmd: dict[str, Any]) -> Any:
        self.last_remote_command_at = time.perf_counter()
        name = str(cmd.get("cmd", "")).strip()
        args = cmd.get("args", {}) or {}
        if name == "turn_turret":
            return self.turn_turret(float(args.get("angle", 0.0)))
        if name == "spin_shooter":
            return self.spin_shooter(float(args.get("rpm", 0.0)))
        if name == "set_hood":
            return self.set_hood(float(args.get("angle", 0.0)))
        if name == "spin_intake":
            return self.spin_intake(float(args.get("rpm", 0.0)))
        if name == "set_flower":
            return self.set_flower(float(args.get("angle", 0.0)))
        if name == "set_stopper":
            return self.set_stopper(args.get("value", 0.0))
        if name == "drive":
            return self.drive(
                float(args.get("forward", 0.0)),
                float(args.get("strafe", 0.0)),
                float(args.get("turn", 0.0)),
                max_rpm=float(args.get("max_rpm", 300.0)),
                move_chassis=bool(args.get("move_chassis", False)),
            )
        if name == "set_link":
            raw_is_rpm = args.get("is_rpm", None)
            return self.set_link(
                str(args["link"]),
                float(args.get("value", 0.0)),
                is_rpm=None if raw_is_rpm is None else bool(raw_is_rpm),
            )
        if name == "telemetry":
            self.apply_telemetry(args)
            return True
        if name == "stop_all":
            self.stop_all()
            return True
        if name == "reset":
            self.reset()
            return True
        raise ValueError(f"Unsupported command: {name}")
