"""Simple, low-CPU Python API to animate every joint of the virtual FTC 25070 robot."""

from __future__ import annotations

from contextlib import contextmanager
import math
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from .kinematics import DEFAULT_RIG_PATH, DEFAULT_TURRET_OFFSET_DEG, FIELD_HALF_IN, RobotKinematics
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
        turret_offset_deg: float = DEFAULT_TURRET_OFFSET_DEG,
        host: str = "127.0.0.1",
        port: int = 0,
        open_browser: bool = True,
        tick_hz: float = 30.0,
        headless: bool = False,
    ) -> None:
        self.kinematics = RobotKinematics(rig_path=rig_path, turret_offset_deg=turret_offset_deg)
        self._lock = threading.Lock()
        self._open_browser = open_browser
        self._headless = headless
        self._tick_dt = 1.0 / max(1.0, float(tick_hz))
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._hive_angles = {"red": 30.0, "blue": -30.0}
        self._hive_animate = {"red": False, "blue": False}
        self._hive_start = {"red": 0.0, "blue": 0.0}
        self._hive_phase = {"red": 0.0, "blue": 0.0}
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
        self._wake_event.set()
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
        with self._change():
            return self.kinematics.turn_turret(angle_deg, immediate=immediate)

    def spin_shooter(self, rpm: float, *, immediate: bool = False) -> float:
        with self._change():
            return self.kinematics.spin_shooter(rpm, immediate=immediate)

    def set_hood(self, angle_deg: float, *, immediate: bool = False) -> float:
        with self._change():
            return self.kinematics.set_hood(angle_deg, immediate=immediate)

    def spin_intake(self, rpm: float, *, immediate: bool = False) -> float:
        with self._change():
            return self.kinematics.spin_intake(rpm, immediate=immediate)

    def set_flower(self, angle_deg: float, *, immediate: bool = False) -> float:
        with self._change():
            return self.kinematics.set_flower(angle_deg, immediate=immediate)

    def open_flower(self, *, immediate: bool = False) -> float:
        return self.set_flower(80.0, immediate=immediate)

    def close_flower(self, *, immediate: bool = False) -> float:
        return self.set_flower(0.0, immediate=immediate)

    def set_stopper(self, angle_or_open: float | bool, *, immediate: bool = False) -> float:
        with self._change():
            return self.kinematics.set_stopper(angle_or_open, immediate=immediate)

    def open_stopper(self, *, immediate: bool = False) -> float:
        return self.set_stopper(True, immediate=immediate)

    def close_stopper(self, *, immediate: bool = False) -> float:
        return self.set_stopper(False, immediate=immediate)

    def spin_wheel(self, wheel: str, rpm: float, *, immediate: bool = False) -> float:
        with self._change():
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
        with self._change():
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
        with self._change():
            return self.kinematics.drive(
                forward,
                strafe,
                turn,
                max_rpm=max_rpm,
                move_chassis=move_chassis,
                immediate=immediate,
            )

    def set_pose(
        self,
        x: float = FIELD_HALF_IN,
        y: float = FIELD_HALF_IN,
        heading_deg: float = 0.0,
    ) -> None:
        with self._change():
            self.kinematics.set_pose(x, y, heading_deg)

    def reset_pose(self) -> None:
        self.set_pose(FIELD_HALF_IN, FIELD_HALF_IN, 0.0)

    def set_turret_offset(self, offset_deg: float) -> float:
        with self._change():
            return self.kinematics.set_turret_offset(offset_deg)

    def set_link(
        self,
        link_name: str,
        value: float,
        *,
        is_rpm: bool | None = None,
        immediate: bool = False,
    ) -> float:
        with self._change():
            return self.kinematics.set_link(link_name, value, is_rpm=is_rpm, immediate=immediate)

    def clear_link_override(self, link_name: str | None = None) -> None:
        with self._change():
            self.kinematics.clear_link_override(link_name)

    def apply_telemetry(self, packet: dict[str, Any], *, immediate: bool = False) -> None:
        with self._change():
            self.kinematics.apply_telemetry(packet, immediate=immediate)

    def stop_all(self, *, immediate: bool = False) -> None:
        with self._change():
            self._hive_animate = {"red": False, "blue": False}
            self.kinematics.stop_all(immediate=immediate)

    def reset(self, *, immediate: bool = False) -> None:
        with self._change():
            self._hive_animate = {"red": False, "blue": False}
            self._hive_angles = {"red": 30.0, "blue": -30.0}
            self.kinematics.reset(immediate=immediate)

    @contextmanager
    def _change(self):
        """Wake the ticker after any command, including immediate changes."""
        with self._lock:
            try:
                yield
            finally:
                self._wake_event.set()

    @staticmethod
    def _hive_sides(alliance: str) -> tuple[str, ...]:
        if alliance == "both":
            return ("red", "blue")
        if alliance in ("red", "blue"):
            return (alliance,)
        raise ValueError("alliance must be red, blue, or both")

    def set_hive_tilt(self, angle_deg: float, alliance: str = "both") -> float:
        """Set the selected HIVE angle and pause its animation."""
        sides = self._hive_sides(alliance)
        with self._change():
            angle = max(-30.0, min(30.0, float(angle_deg)))
            for side in sides:
                self._hive_animate[side] = False
                self._hive_angles[side] = angle
            return angle

    def animate_hive(self, enabled: bool = True, alliance: str = "both") -> bool:
        """Play or pause each selected HIVE independently."""
        sides = self._hive_sides(alliance)
        with self._change():
            for side in sides:
                if enabled and not self._hive_animate[side]:
                    self._hive_start[side] = time.perf_counter()
                    self._hive_phase[side] = math.acos(max(-1.0, min(1.0, self._hive_angles[side] / 30.0)))
                self._hive_animate[side] = bool(enabled)
            return bool(enabled)

    def _snapshot(self) -> dict[str, Any]:
        snap = self.kinematics.snapshot()
        for side in ("red", "blue"):
            snap[f"hive_{side}_deg"] = round(self._hive_angles[side], 3)
            snap[f"hive_{side}_animate"] = self._hive_animate[side]
        snap["hive_tilt_deg"] = snap["hive_red_deg"]
        snap["hive_animate"] = any(self._hive_animate.values())
        return snap

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot()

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
                self._wake_event.clear()
                kin = self.kinematics
                kin.step(dt)
                for side, period in (("red", 4.0), ("blue", 6.0)):
                    if self._hive_animate[side]:
                        phase = self._hive_phase[side] + (now - self._hive_start[side]) * math.tau / period
                        self._hive_angles[side] = 30.0 * math.cos(phase)
                snap = self._snapshot()
                active = (
                    any(self._hive_animate.values()) or
                    (kin.move_chassis_from_drive and
                     any(abs(v) > 0.000001 for v in
                         (kin._drive_vx, kin._drive_vy, kin._drive_omega_deg_s)))
                    or any(abs(v) > 0.000001 for v in kin.rpms.values())
                    or any(abs(v) > 0.000001 for v in kin.target_rpms.values())
                    or any(abs(v - kin.target_angles_deg[k]) > 0.000001
                           for k, v in kin.angles_deg.items()
                           if kin.links[k].unit == "deg" and
                           (kin.links[k].coupled_to is None or k in kin.overrides))
                )
            if self._server is not None and snap != self._last_broadcast:
                self._server.broadcast_state(snap)
                self._last_broadcast = snap
            if not active:
                if self._stop_event.is_set():
                    break
                self._wake_event.wait()
                last = time.perf_counter()
            else:
                self._stop_event.wait(max(0.0, self._tick_dt - (time.perf_counter() - now)))

    def _handle_remote_command(self, cmd: dict[str, Any]) -> Any:
        self.last_remote_command_at = time.perf_counter()
        name = str(cmd.get("cmd", "")).strip()
        args = cmd.get("args", {}) or {}
        if name == "set_hive_tilt":
            return self.set_hive_tilt(float(args.get("angle", 0.0)), str(args.get("alliance", "both")))
        if name == "set_hive_animation":
            return self.animate_hive(bool(args.get("enabled", False)), str(args.get("alliance", "both")))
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
        if name == "set_pose":
            self.set_pose(
                float(args.get("x", FIELD_HALF_IN)),
                float(args.get("y", FIELD_HALF_IN)),
                float(args.get("heading_deg", 0.0)),
            )
            return True
        if name == "set_turret_offset":
            return self.set_turret_offset(float(args.get("offset_deg", DEFAULT_TURRET_OFFSET_DEG)))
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
