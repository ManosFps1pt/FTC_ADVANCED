"""Lightweight, zero-dependency kinematics engine for the FTC 25070 robot rig."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


ASSETS_DIR = Path(__file__).resolve().parent / "assets"
DEFAULT_RIG_PATH = ASSETS_DIR / "robot_rig.json"

# FTC field coordinate system (from official BIOBUZZ field diagram)
FIELD_SIZE_IN: float = 141.5
FIELD_HALF_IN: float = FIELD_SIZE_IN * 0.5  # 70.75 in
IN_TO_M: float = 0.0254
DEFAULT_TURRET_OFFSET_DEG: float = -120.0

# Role -> canonical primary node name in robot_rig.json
ROLE_TO_NODE: dict[str, str] = {
    "turret": "Turret_Pivot",
    "shooter": "Flywheel_Pivot",
    "hood": "Hood_Pivot",
    "intake": "Intake_Motor_Pivot",
    "wheel_fl": "Mecanum_FL",
    "wheel_fr": "Mecanum_FR",
    "wheel_bl": "Mecanum_BL",
    "wheel_br": "Mecanum_BR",
    "flower": "Flower_Pivot",
    "stopper": "Servo_Stop_Pivot",
}

DEFAULT_SLEW_RATES_DEG_S: dict[str, float] = {
    "Turret_Pivot": 360.0,
    "Hood_Pivot": 120.0,
    "Flower_Pivot": 240.0,
    "Servo_Stop_Pivot": 360.0,
}

DEFAULT_ACCEL_RPM_S: dict[str, float] = {
    "Flywheel_Pivot": 6000.0,
    "Intake_Motor_Pivot": 2400.0,
    "Mecanum_FL": 1800.0,
    "Mecanum_FR": 1800.0,
    "Mecanum_BL": 1800.0,
    "Mecanum_BR": 1800.0,
}


@dataclass(slots=True)
class LinkMeta:
    """Metadata for one articulated joint node from robot_rig.json."""

    node: str
    parent: str
    axis: tuple[float, float, float]
    role: str | None = None
    unit: str | None = None
    min_deg: float | None = None
    max_deg: float | None = None
    coupled_to: str | None = None
    ratio: float = 1.0


@dataclass(slots=True)
class Pose2D:
    """Robot chassis pose on the FTC field (inches, CCW heading where 0 deg = +X, 90 deg = +Y)."""

    x: float = FIELD_HALF_IN
    y: float = FIELD_HALF_IN
    heading_deg: float = 0.0

    @property
    def gltf_x(self) -> float:
        return (self.x - FIELD_HALF_IN) * IN_TO_M

    @property
    def gltf_z(self) -> float:
        return -(self.y - FIELD_HALF_IN) * IN_TO_M


@dataclass
class RobotKinematics:
    """Pure-Python kinematic state & smooth interpolator for all 31 robot motion links.

    Designed for minimal CPU overhead (<10 us per step) and deterministic testing.
    """

    rig_path: Path = DEFAULT_RIG_PATH
    turret_offset_deg: float = DEFAULT_TURRET_OFFSET_DEG
    links: dict[str, LinkMeta] = field(init=False)
    angles_deg: dict[str, float] = field(init=False)
    target_angles_deg: dict[str, float] = field(init=False)
    rpms: dict[str, float] = field(init=False)
    target_rpms: dict[str, float] = field(init=False)
    overrides: dict[str, tuple[str, float]] = field(default_factory=dict, init=False)
    pose: Pose2D = field(default_factory=Pose2D, init=False)
    move_chassis_from_drive: bool = field(default=False, init=False)
    _drive_vx: float = field(default=0.0, init=False)
    _drive_vy: float = field(default=0.0, init=False)
    _drive_omega_deg_s: float = field(default=0.0, init=False)

    def __post_init__(self) -> None:
        raw = json.loads(Path(self.rig_path).read_text(encoding="utf-8"))
        self.links = {}
        for name, item in raw["links"].items():
            ax = item["axis"]
            self.links[name] = LinkMeta(
                node=item["node"],
                parent=item["parent"],
                axis=(float(ax[0]), float(ax[1]), float(ax[2])),
                role=item.get("role"),
                unit=item.get("unit"),
                min_deg=item.get("min_deg"),
                max_deg=item.get("max_deg"),
                coupled_to=item.get("coupled_to"),
                ratio=float(item.get("ratio", 1.0)),
            )
        self.angles_deg = {name: 0.0 for name in self.links}
        self.target_angles_deg = {name: 0.0 for name in self.links}
        self.rpms = {name: 0.0 for name in self.links}
        self.target_rpms = {name: 0.0 for name in self.links}

    def _clamp_angle(self, node: str, angle_deg: float) -> float:
        meta = self.links[node]
        val = float(angle_deg)
        if meta.min_deg is not None:
            val = max(meta.min_deg, val)
        if meta.max_deg is not None:
            val = min(meta.max_deg, val)
        return val

    # ------------------------------------------------------------------
    # High-level subsystem commands
    # ------------------------------------------------------------------

    def turn_turret(self, angle_deg: float, *, immediate: bool = False) -> float:
        """Turn turret yaw to `angle_deg` (clamped to [-180, 180])."""
        return self.set_position_joint("Turret_Pivot", angle_deg, immediate=immediate)

    def set_hood(self, angle_deg: float, *, immediate: bool = False) -> float:
        """Tilt shooter hood to `angle_deg` relative to rest (clamped to [-25, 15])."""
        return self.set_position_joint("Hood_Pivot", angle_deg, immediate=immediate)

    def set_flower(self, angle_deg: float, *, immediate: bool = False) -> float:
        """Set front flower arm/flap angle in degrees (clamped to [0, 80])."""
        return self.set_position_joint("Flower_Pivot", angle_deg, immediate=immediate)

    def set_stopper(self, angle_or_open: float | bool, *, immediate: bool = False) -> float:
        """Set transfer stopper gate (`True`->50 deg open, `False`->0 deg closed, or degrees [0, 50])."""
        if isinstance(angle_or_open, bool):
            target = 50.0 if angle_or_open else 0.0
        else:
            target = float(angle_or_open)
        return self.set_position_joint("Servo_Stop_Pivot", target, immediate=immediate)

    def spin_shooter(self, rpm: float, *, immediate: bool = False) -> float:
        """Spin shooter flywheel (and coupled gears + counter-rollers) at `rpm`."""
        return self.set_velocity_joint("Flywheel_Pivot", rpm, immediate=immediate)

    def spin_intake(self, rpm: float, *, immediate: bool = False) -> float:
        """Spin intake motor shaft (and all 5 intake roller layers) at `rpm`."""
        return self.set_velocity_joint("Intake_Motor_Pivot", rpm, immediate=immediate)

    def spin_wheel(self, wheel: str, rpm: float, *, immediate: bool = False) -> float:
        """Spin a single mecanum wheel ('fl', 'fr', 'bl', or 'br') and its pulley at `rpm`."""
        key = wheel.strip().lower()
        node = {
            "fl": "Mecanum_FL",
            "fr": "Mecanum_FR",
            "bl": "Mecanum_BL",
            "br": "Mecanum_BR",
        }.get(key)
        if node is None:
            raise ValueError(f"Unknown wheel '{wheel}'. Expected one of: fl, fr, bl, br.")
        return self.set_velocity_joint(node, rpm, immediate=immediate)

    def spin_wheels(
        self,
        fl_rpm: float,
        fr_rpm: float,
        bl_rpm: float,
        br_rpm: float,
        *,
        immediate: bool = False,
    ) -> tuple[float, float, float, float]:
        """Set all four mecanum wheel RPMs independently."""
        self.move_chassis_from_drive = False
        return (
            self.spin_wheel("fl", fl_rpm, immediate=immediate),
            self.spin_wheel("fr", fr_rpm, immediate=immediate),
            self.spin_wheel("bl", bl_rpm, immediate=immediate),
            self.spin_wheel("br", br_rpm, immediate=immediate),
        )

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
        """Mecanum drivetrain mixing in [-1, 1] normalized sticks -> wheel RPMs."""
        fl = forward + strafe + turn
        fr = forward - strafe - turn
        bl = forward - strafe + turn
        br = forward + strafe - turn
        peak = max(1.0, abs(fl), abs(fr), abs(bl), abs(br))
        scale = max_rpm / peak
        fl_rpm, fr_rpm, bl_rpm, br_rpm = fl * scale, fr * scale, bl * scale, br * scale
        self.set_velocity_joint("Mecanum_FL", fl_rpm, immediate=immediate)
        self.set_velocity_joint("Mecanum_FR", fr_rpm, immediate=immediate)
        self.set_velocity_joint("Mecanum_BL", bl_rpm, immediate=immediate)
        self.set_velocity_joint("Mecanum_BR", br_rpm, immediate=immediate)
        self.move_chassis_from_drive = move_chassis
        if move_chassis:
            # Visual chassis velocity in inches/s (~55 in/s max forward, ~180 deg/s max turn)
            self._drive_vx = float(forward) * 55.0
            self._drive_vy = float(strafe) * 48.0
            self._drive_omega_deg_s = float(turn) * 180.0
        else:
            self._drive_vx = self._drive_vy = self._drive_omega_deg_s = 0.0
        return fl_rpm, fr_rpm, bl_rpm, br_rpm

    def set_pose(
        self,
        x: float = FIELD_HALF_IN,
        y: float = FIELD_HALF_IN,
        heading_deg: float = 0.0,
    ) -> None:
        """Set virtual chassis position in field inches [0, 141.5] and CCW heading (deg)."""
        self.pose.x = max(0.0, min(FIELD_SIZE_IN, float(x)))
        self.pose.y = max(0.0, min(FIELD_SIZE_IN, float(y)))
        self.pose.heading_deg = float(heading_deg) % 360.0

    def set_turret_offset(self, offset_deg: float) -> float:
        """Update the turret zero-angle mounting offset hyperparameter (degrees)."""
        self.turret_offset_deg = float(offset_deg)
        return self.turret_offset_deg

    # ------------------------------------------------------------------
    # Generic / low-level per-link commands (for ALL 31 motion links)
    # ------------------------------------------------------------------

    def set_position_joint(self, node: str, angle_deg: float, *, immediate: bool = False) -> float:
        if node not in self.links:
            raise KeyError(f"Unknown joint node '{node}'")
        clamped = self._clamp_angle(node, angle_deg)
        self.target_angles_deg[node] = clamped
        if immediate:
            self.angles_deg[node] = clamped
            self._sync_coupled()
        return clamped

    def set_velocity_joint(self, node: str, rpm: float, *, immediate: bool = False) -> float:
        if node not in self.links:
            raise KeyError(f"Unknown joint node '{node}'")
        val = float(rpm)
        self.target_rpms[node] = val
        if immediate:
            self.rpms[node] = val
        return val

    def set_link(
        self,
        link_name: str,
        value: float,
        *,
        is_rpm: bool | None = None,
        immediate: bool = False,
    ) -> float:
        """Directly command ANY of the 31 links by exact node name or role name."""
        node = ROLE_TO_NODE.get(link_name.lower(), link_name)
        if node not in self.links:
            raise KeyError(f"Unknown motion link '{link_name}'. Valid links: {list(self.links)}")
        meta = self.links[node]
        use_rpm = (meta.unit == "rpm") if is_rpm is None else bool(is_rpm)
        if meta.coupled_to is not None:
            # Explicit override on a normally coupled slave link
            mode = "rpm" if use_rpm else "deg"
            self.overrides[node] = (mode, float(value))
            if use_rpm:
                self.target_rpms[node] = float(value)
                if immediate:
                    self.rpms[node] = float(value)
            else:
                self.target_angles_deg[node] = float(value)
                if immediate:
                    self.angles_deg[node] = float(value)
            return float(value)
        if use_rpm:
            return self.set_velocity_joint(node, value, immediate=immediate)
        if is_rpm is False and meta.unit == "rpm":
            # Stop spinning when explicitly setting an angle on an RPM link
            self.target_rpms[node] = 0.0
            self.rpms[node] = 0.0
            self.target_angles_deg[node] = float(value)
            if immediate:
                self.angles_deg[node] = float(value)
                self._sync_coupled()
            return float(value)
        return self.set_position_joint(node, value, immediate=immediate)

    def clear_link_override(self, link_name: str | None = None) -> None:
        """Restore mechanical coupling for one slave link or all overridden links."""
        if link_name is None:
            self.overrides.clear()
        else:
            self.overrides.pop(link_name, None)
        self._sync_coupled()

    def apply_telemetry(self, packet: dict[str, Any], *, immediate: bool = False) -> None:
        """Apply a batch robot telemetry dictionary in one call."""
        if "turret_deg" in packet:
            self.turn_turret(packet["turret_deg"], immediate=immediate)
        if "shooter_rpm" in packet:
            self.spin_shooter(packet["shooter_rpm"], immediate=immediate)
        if "hood_deg" in packet:
            self.set_hood(packet["hood_deg"], immediate=immediate)
        if "intake_rpm" in packet:
            self.spin_intake(packet["intake_rpm"], immediate=immediate)
        if "flower_deg" in packet:
            self.set_flower(packet["flower_deg"], immediate=immediate)
        if "stopper_deg" in packet:
            self.set_stopper(packet["stopper_deg"], immediate=immediate)
        elif "stopper_open" in packet:
            self.set_stopper(bool(packet["stopper_open"]), immediate=immediate)
        if "wheels_rpm" in packet:
            fl, fr, bl, br = packet["wheels_rpm"]
            self.spin_wheels(fl, fr, bl, br, immediate=immediate)
        if "pose" in packet:
            x, y, h = packet["pose"]
            self.set_pose(x, y, h)
        if "turret_offset_deg" in packet:
            self.set_turret_offset(packet["turret_offset_deg"])

    def stop_all(self, *, immediate: bool = False) -> None:
        """Stop all spinning velocity links and drivetrain motion."""
        for node, meta in self.links.items():
            if meta.unit == "rpm" or node in self.overrides:
                self.target_rpms[node] = 0.0
                if immediate:
                    self.rpms[node] = 0.0
        self.move_chassis_from_drive = False
        self._drive_vx = self._drive_vy = self._drive_omega_deg_s = 0.0

    def reset(self, *, immediate: bool = False) -> None:
        """Return all joints to rest (0 deg, 0 RPM) and recenter chassis pose."""
        self.overrides.clear()
        self.stop_all(immediate=immediate)
        for node in self.links:
            self.target_angles_deg[node] = 0.0
            if immediate:
                self.angles_deg[node] = 0.0
                self.rpms[node] = 0.0
        self.set_pose(FIELD_HALF_IN, FIELD_HALF_IN, 0.0)
        self._sync_coupled()

    # ------------------------------------------------------------------
    # Time integration & snapshots
    # ------------------------------------------------------------------

    @staticmethod
    def _approach(current: float, target: float, max_delta: float) -> float:
        diff = target - current
        if abs(diff) <= max_delta:
            return target
        return current + math.copysign(max_delta, diff)

    def _sync_coupled(self) -> None:
        for node, meta in self.links.items():
            if meta.coupled_to is None or node in self.overrides:
                continue
            master = meta.coupled_to
            self.angles_deg[node] = self.angles_deg[master] * meta.ratio
            self.rpms[node] = self.rpms[master] * meta.ratio

    def step(self, dt: float) -> None:
        """Advance kinematics smoothly by `dt` seconds."""
        if dt <= 0.0:
            return
        # Cap dt to avoid jumps on debugger pauses
        dt = min(dt, 0.1)

        # 1. Position joints (rate-limited slewing)
        for node, meta in self.links.items():
            if meta.coupled_to is not None:
                continue
            if meta.unit == "deg":
                rate = DEFAULT_SLEW_RATES_DEG_S.get(node, 240.0)
                self.angles_deg[node] = self._approach(
                    self.angles_deg[node], self.target_angles_deg[node], rate * dt
                )

        # 2. Velocity joints (smooth RPM ramp + angle integration)
        for node, meta in self.links.items():
            if meta.coupled_to is not None:
                continue
            if meta.unit == "rpm":
                accel = DEFAULT_ACCEL_RPM_S.get(node, 2400.0)
                rpm = self._approach(self.rpms[node], self.target_rpms[node], accel * dt)
                self.rpms[node] = rpm
                # 1 RPM = 6 deg/s; wrap modulo 36000 to keep float precision crisp forever
                self.angles_deg[node] = (self.angles_deg[node] + rpm * 6.0 * dt) % 36000.0

        # 3. Coupled slave links
        self._sync_coupled()

        # 4. Any manually overridden slave links
        for node, (mode, _) in self.overrides.items():
            if mode == "deg":
                self.angles_deg[node] = self._approach(
                    self.angles_deg[node], self.target_angles_deg[node], 240.0 * dt
                )
            else:
                rpm = self._approach(self.rpms[node], self.target_rpms[node], 2400.0 * dt)
                self.rpms[node] = rpm
                self.angles_deg[node] = (self.angles_deg[node] + rpm * 6.0 * dt) % 36000.0

        # 5. Optional chassis odometry in FTC field inches (0 deg = +X, 90 deg = +Y, CCW)
        if self.move_chassis_from_drive:
            rad = math.radians(self.pose.heading_deg)
            cos_h, sin_h = math.cos(rad), math.sin(rad)
            vx_world = self._drive_vx * cos_h - self._drive_vy * sin_h
            vy_world = self._drive_vx * sin_h + self._drive_vy * cos_h
            self.pose.x = max(0.0, min(FIELD_SIZE_IN, self.pose.x + vx_world * dt))
            self.pose.y = max(0.0, min(FIELD_SIZE_IN, self.pose.y + vy_world * dt))
            self.pose.heading_deg = (self.pose.heading_deg + self._drive_omega_deg_s * dt) % 360.0

    def snapshot(self) -> dict[str, Any]:
        """Return a compact JSON-serializable state snapshot."""
        return {
            "turret_offset_deg": round(self.turret_offset_deg, 3),
            "targets": {
                "turret_deg": round(self.target_angles_deg["Turret_Pivot"], 3),
                "hood_deg": round(self.target_angles_deg["Hood_Pivot"], 3),
                "flower_deg": round(self.target_angles_deg["Flower_Pivot"], 3),
                "stopper_deg": round(self.target_angles_deg["Servo_Stop_Pivot"], 3),
                "shooter_rpm": round(self.target_rpms["Flywheel_Pivot"], 2),
                "intake_rpm": round(self.target_rpms["Intake_Motor_Pivot"], 2),
                "wheel_fl_rpm": round(self.target_rpms["Mecanum_FL"], 2),
                "wheel_fr_rpm": round(self.target_rpms["Mecanum_FR"], 2),
                "wheel_bl_rpm": round(self.target_rpms["Mecanum_BL"], 2),
                "wheel_br_rpm": round(self.target_rpms["Mecanum_BR"], 2),
            },
            "angles_deg": {k: round(v, 3) for k, v in self.angles_deg.items()},
            "rpms": {
                k: round(v, 2)
                for k, v in self.rpms.items()
                if self.links[k].unit == "rpm" or abs(v) > 0.01
            },
            "overrides": list(self.overrides.keys()),
            "pose": {
                "x": round(self.pose.x, 3),
                "y": round(self.pose.y, 3),
                "heading_deg": round(self.pose.heading_deg, 3),
                "gltf_x": round(self.pose.gltf_x, 5),
                "gltf_z": round(self.pose.gltf_z, 5),
            },
        }
