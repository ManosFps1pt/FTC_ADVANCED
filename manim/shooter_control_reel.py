from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Callable

import numpy as np
from manim import (
    Axes,
    BOLD,
    Circle,
    Create,
    DashedLine,
    Dot,
    DOWN,
    FadeIn,
    FadeOut,
    LEFT,
    Line,
    Mobject,
    Polygon,
    RIGHT,
    ReplacementTransform,
    RoundedRectangle,
    Scene,
    Text,
    UP,
    VGroup,
    VMobject,
    ValueTracker,
    config,
    linear,
)

try:
    import edge_tts
except ImportError:
    edge_tts = None

try:
    from mutagen.mp3 import MP3 as MutagenMP3
except ImportError:
    MutagenMP3 = None

# =============================================================================
# 1. VERTICAL REELS CANVAS, PALETTE & VOICE CONFIG
# =============================================================================
config.pixel_width = 1080
config.pixel_height = 1920
config.frame_width = 9.0
config.frame_height = 16.0

BG_DARK = "#0B1120"
PANEL_BG = "#111A2E"
PANEL_LIGHT = "#17233B"
GRID_SLATE = "#263552"
AXIS_GRAY = "#64748B"
TEXT_WHITE = "#F8FAFC"
TEXT_MUTED = "#94A3B8"

ROBOT_BLUE = "#38BDF8"
HIVE_AMBER = "#F59E0B"
POLLEN_YELLOW = "#FACC15"
VALID_TEAL = "#2DD4BF"
OPTIMAL_GOLD = "#FBBF24"
INVALID_CORAL = "#FB7185"
WHIP_PURPLE = "#A78BFA"

config.background_color = BG_DARK

SUBTITLE_Y = -3.62
PROGRESS_Y = 5.15

# Locked voice settings (natural pauses, no internal silence chopping)
TTS_VOICE = "en-US-ChristopherNeural"
TTS_RATE = "+0%"
TTS_PITCH = "+0Hz"
TRIM_SILENCE = False

AUDIO_CACHE = Path("audio_cache")
AUDIO_CACHE.mkdir(exist_ok=True)
SRT_OUTPUT = Path("shooter_control_reel.srt")


# =============================================================================
# 2. PHYSICAL MODEL: DC MOTOR + 96 mm FLYWHEEL + 4 POLLEN BURST + OLS FIT
# =============================================================================
R_OHM = 1.2                # Winding resistance (Ohms), typical FTC 1.04–1.30
K_V_TRUE = 0.0020          # True motor/drivetrain slope (V/RPM)
K_S_TRUE = 0.60            # True static/hood friction offset (V)
K_E_SI = K_V_TRUE * (60.0 / (2.0 * math.pi))  # V·s/rad
K_T_SI = K_E_SI            # N·m/A (consistent SI units)
TAU_FRIC = K_T_SI * (K_S_TRUE / R_OHM)

WHEEL_DIAM_M = 0.096       # 96 mm shooter wheel
WHEEL_CIRC_M = math.pi * WHEEL_DIAM_M
K_SLIP = 0.65              # Surface-speed transfer efficiency
B_EXIT = -0.35             # Compression/friction intercept (m/s)
G_EFF = 10.8               # Effective gravity incl. vertical Magnus (m/s^2)
LAUNCH_ANGLE_DEG = 32.0
LAUNCH_ANGLE_RAD = math.radians(LAUNCH_ANGLE_DEG)
HIVE_DIST_M = 5.0          # Long cross-field arc calibrated for 3000 RPM @ 32°
HIVE_DZ_M = 1.00

J_FLYWHEEL = 0.00035       # Equivalent flywheel + rotor inertia (kg·m^2)
TARGET_RPM = 3000.0
FIXED_DUTY = 0.55          # 0.55 * 12.0 V = 6.60 V -> 3000 RPM steady-state
KP_PURE = 0.020            # Pure P-loop gain (V/RPM) -> 300 RPM droop at 3000
KP_FF = 0.016              # Small corrective P term paired with feedforward

# 4-Pollen burst timing
SHOT_TIMES = [0.28, 0.68, 1.08, 1.48]
FEED_LEAD = 0.14           # Transfer advances 1 slot before ball enters nip
T_CONTACT = 0.050          # Wheel-ball nip contact duration (s)
T_SIM = 1.95               # Total burst window (s)
DT_SIM = 0.001

# Energy removed per launched Pollen ball (25 g KE + backspin + compression)
# Tuned via constant-energy impulse -> ~239 RPM drop at 3000 RPM (2.6–2.7 J)
DELTA_E_SHOT_J = 0.5 * J_FLYWHEEL * (
    (TARGET_RPM * 2.0 * math.pi / 60.0) ** 2
    - ((TARGET_RPM - 239.0) * 2.0 * math.pi / 60.0) ** 2
)

# 8 noisy bench voltage-vs-RPM test points for OLS linear regression
BENCH_POINTS: list[tuple[float, float]] = [
    (800.0,  2.48),
    (1300.0, 2.86),
    (1900.0, 4.72),
    (2500.0, 5.24),
    (3000.0, 6.88),
    (3600.0, 7.46),
    (4100.0, 9.14),
    (4700.0, 9.68),
]


def rpm_to_rad_s(rpm: float) -> float:
    return rpm * (2.0 * math.pi / 60.0)


def rad_s_to_rpm(omega: float) -> float:
    return omega * (60.0 / (2.0 * math.pi))


def rpm_to_exit_vel(rpm: float) -> float:
    v_wheel = (rpm / 60.0) * WHEEL_CIRC_M
    return max(0.0, K_SLIP * v_wheel + B_EXIT)


def fit_ols(points: list[tuple[float, float]]) -> tuple[float, float, float]:
    """Ordinary least squares linear fit: V = kV * RPM + kS, returns (kV, kS, R^2)."""
    xs = np.array([p[0] for p in points], dtype=float)
    ys = np.array([p[1] for p in points], dtype=float)
    mx, my = float(xs.mean()), float(ys.mean())
    dx = xs - mx
    dy = ys - my
    sxx = float(np.dot(dx, dx))
    sxy = float(np.dot(dx, dy))
    syy = float(np.dot(dy, dy))
    slope = sxy / sxx
    intercept = my - slope * mx
    y_hat = slope * xs + intercept
    r2 = 1.0 - float(np.sum((ys - y_hat) ** 2)) / syy
    return slope, intercept, r2


K_V_FIT, K_S_FIT, R2_FIT = fit_ols(BENCH_POINTS)
V_EXIT_TARGET = rpm_to_exit_vel(TARGET_RPM)


def _ball_load_power(t: float) -> float:
    """Half-sine instantaneous power drawn from flywheel during each ball launch."""
    for ts in SHOT_TIMES:
        if ts <= t < ts + T_CONTACT:
            u = (t - ts) / T_CONTACT
            # Integral of (pi/2)*sin(pi*u) over u in [0,1] == 1.0
            return (DELTA_E_SHOT_J / T_CONTACT) * (0.5 * math.pi * math.sin(math.pi * u))
    return 0.0


def simulate_controller(
    mode: str,
    batt_sag: bool = False,
    bump_time: float | None = None,
    bump_rpm: float = 3300.0,
) -> dict:
    """Integrate DC motor + flywheel ODE across the 4-Pollen burst."""
    n = int(round(T_SIM / DT_SIM)) + 1
    ts = np.linspace(0.0, T_SIM, n)
    rpm_arr = np.zeros(n)
    v_cmd_arr = np.zeros(n)
    curr_arr = np.zeros(n)
    pwr_arr = np.zeros(n)
    v_batt_arr = np.zeros(n)
    angle_arr = np.zeros(n)

    # Initial steady-state RPM for each controller at 12.0 V
    if mode == "pure_p":
        init_rpm = (KP_PURE * TARGET_RPM - K_S_TRUE) / (KP_PURE + K_V_TRUE)
    else:
        init_rpm = TARGET_RPM

    omega = rpm_to_rad_s(init_rpm)
    wheel_ang = 0.0
    bumped = False

    shots: list[dict] = []
    pre_rpm_cache: dict[int, float] = {}

    for i, t in enumerate(ts):
        if bump_time is not None and not bumped and t >= bump_time:
            omega = rpm_to_rad_s(bump_rpm)
            bumped = True

        # Optional battery sag (12.0 V -> 10.2 V smoothly after Shot 2)
        if batt_sag and t > 0.80:
            frac = min(1.0, (t - 0.80) / 0.22)
            v_batt = 12.0 - 1.8 * frac
        else:
            v_batt = 12.0

        rpm = rad_s_to_rpm(omega)
        err = TARGET_RPM - rpm

        if mode == "fixed":
            v_cmd = FIXED_DUTY * v_batt
        elif mode == "pure_p":
            v_cmd = KP_PURE * err
        elif mode == "ff_p":
            # Uses the OLS-fitted kS & kV from Beat 3 + voltage compensation
            v_target = K_S_FIT + K_V_FIT * TARGET_RPM + KP_FF * err
            duty = max(-1.0, min(1.0, v_target / v_batt))
            v_cmd = duty * v_batt
        else:
            raise ValueError(f"Unknown mode: {mode}")

        v_cmd = max(-v_batt, min(v_batt, v_cmd))
        v_bemf = K_E_SI * omega
        current = (v_cmd - v_bemf) / R_OHM
        # Brushed DC plugging pulls positive power from battery even when reversed
        power_w = abs(v_cmd * current)

        # Record pre/post shot RPM and exit speed
        for s_idx, t_hit in enumerate(SHOT_TIMES):
            if s_idx not in pre_rpm_cache and t >= t_hit:
                pre_rpm_cache[s_idx] = rpm
            if len(shots) == s_idx and t >= t_hit + T_CONTACT:
                r_pre = pre_rpm_cache.get(s_idx, rpm)
                r_post = rpm
                shots.append({
                    "idx": s_idx,
                    "t_hit": t_hit,
                    "t_exit": t_hit + T_CONTACT,
                    "rpm_pre": r_pre,
                    "rpm_post": r_post,
                    "rpm_drop": r_pre - r_post,
                    "v_exit": rpm_to_exit_vel(r_post),
                })

        rpm_arr[i] = rpm
        v_cmd_arr[i] = v_cmd
        curr_arr[i] = current
        pwr_arr[i] = power_w
        v_batt_arr[i] = v_batt
        angle_arr[i] = wheel_ang

        # ODE step (motor torque - friction torque - ball launch load torque)
        p_ball = _ball_load_power(t)
        tau_ball = p_ball / max(omega, 25.0)
        tau_motor = K_T_SI * current
        tau_f = TAU_FRIC if omega > 0.0 else 0.0
        domega = (tau_motor - tau_f - tau_ball) / J_FLYWHEEL
        omega = max(0.0, omega + domega * DT_SIM)
        # Visual spoke speed scaled down so motion reads cleanly without aliasing
        wheel_ang += omega * DT_SIM * 0.065

    return {
        "mode": mode,
        "t": ts,
        "rpm": rpm_arr,
        "v_cmd": v_cmd_arr,
        "current": curr_arr,
        "power_w": pwr_arr,
        "v_batt": v_batt_arr,
        "wheel_angle": angle_arr,
        "shots": shots,
    }


SIM_FIXED_NOM = simulate_controller("fixed", batt_sag=False)
SIM_P_BUMP = simulate_controller("pure_p", batt_sag=False, bump_time=1.62, bump_rpm=3300.0)
SIM_FIXED_SAG = simulate_controller("fixed", batt_sag=True)
SIM_P_SAG = simulate_controller("pure_p", batt_sag=True)
SIM_FF_SAG = simulate_controller("ff_p", batt_sag=True)

# Print exact simulation summary in console when running Manim
print("=== SHOOTER CONTROL REEL — COMPUTED PHYSICS ===")
print(f"OLS Fit (n={len(BENCH_POINTS)}): kV={K_V_FIT:.6f} V/RPM | kS={K_S_FIT:.3f} V | R^2={R2_FIT:.4f}")
print(f"Target: {TARGET_RPM:.0f} RPM -> v_exit={V_EXIT_TARGET:.2f} m/s")
for name, sim in [("Fixed (12V)", SIM_FIXED_NOM), ("Pure P (bump)", SIM_P_BUMP),
                  ("Fixed (sag)", SIM_FIXED_SAG), ("FF+P (sag)", SIM_FF_SAG)]:
    s0, s3 = sim["shots"][0], sim["shots"][-1]
    print(f"  {name:14s}: B1={s0['rpm_post']:.0f} RPM ({s0['v_exit']:.2f} m/s) "
          f"-> B4={s3['rpm_post']:.0f} RPM ({s3['v_exit']:.2f} m/s)")
bump_idx = int(round(1.62 / DT_SIM))
print(f"  Pure P @ 3300 bump: V={SIM_P_BUMP['v_cmd'][bump_idx]:.2f} V, "
      f"I={SIM_P_BUMP['current'][bump_idx]:.2f} A, P={SIM_P_BUMP['power_w'][bump_idx]:.1f} W")
print("===============================================")


# =============================================================================
# 3. UI & SAFE GEOMETRY HELPERS
# =============================================================================
def ui_text(
    text: str,
    font_size: int = 24,
    weight=BOLD,
    color: str = TEXT_WHITE,
    line_spacing: float = 0.95,
) -> Text:
    safe_str = text if text.strip() else " "
    return Text(
        safe_str,
        font_size=font_size,
        weight=weight,
        color=color,
        line_spacing=line_spacing,
    )


def make_progress_bar(total: int, active_idx: int) -> VGroup:
    bar_w = 6.4
    gap = 0.14
    seg_w = (bar_w - gap * (total - 1)) / total
    segs = VGroup()
    for i in range(total):
        c = HIVE_AMBER if i == active_idx else (VALID_TEAL if i < active_idx else GRID_SLATE)
        op = 1.0 if i <= active_idx else 0.70
        rect = RoundedRectangle(
            width=seg_w,
            height=0.085,
            corner_radius=0.04,
            fill_color=c,
            fill_opacity=op,
            stroke_width=0,
        )
        x = -bar_w / 2.0 + seg_w / 2.0 + i * (seg_w + gap)
        rect.move_to(np.array([x, PROGRESS_Y, 0.0]))
        segs.add(rect)
    return segs


def make_pill(
    label: str,
    width: float = 6.9,
    height: float = 0.56,
    stroke_color: str = ROBOT_BLUE,
    text_color: str = TEXT_WHITE,
    font_size: int = 20,
    center: np.ndarray | None = None,
) -> VGroup:
    bg = RoundedRectangle(
        width=width,
        height=height,
        corner_radius=0.14,
        fill_color=PANEL_BG,
        fill_opacity=0.96,
        stroke_color=stroke_color,
        stroke_width=2.2,
    )
    txt = ui_text(label, font_size=font_size, color=text_color)
    if txt.width > width - 0.36:
        txt.scale_to_fit_width(width - 0.36)
    grp = VGroup(bg, txt)
    if center is not None:
        grp.move_to(center)
    return grp


def build_pollen_ball(radius: float = 0.17) -> VGroup:
    """Stylized yellow perforated FTC Pollen ball."""
    outer = Circle(
        radius=radius,
        fill_color=POLLEN_YELLOW,
        fill_opacity=1.0,
        stroke_color="#CA8A04",
        stroke_width=2.0,
    )
    holes = VGroup()
    for ang_deg in (25, 145, 265):
        ang = math.radians(ang_deg)
        dot = Circle(
            radius=radius * 0.19,
            fill_color="#854D0E",
            fill_opacity=0.65,
            stroke_width=0,
        ).move_to(np.array([math.cos(ang) * radius * 0.48, math.sin(ang) * radius * 0.48, 0.0]))
        holes.add(dot)
    return VGroup(outer, holes)


def build_rpm_axes(
    width: float = 6.2,
    height: float = 1.60,
    y_min: float = 2000.0,
    y_max: float = 3500.0,
    y_step: float = 500.0,
    center: np.ndarray = np.array([0.15, -1.96, 0.0]),
) -> tuple[Axes, VGroup]:
    axes = Axes(
        x_range=[0.0, T_SIM, 0.5],
        y_range=[y_min, y_max, y_step],
        x_length=width,
        y_length=height,
        tips=False,
        axis_config={
            "color": AXIS_GRAY,
            "stroke_width": 2.0,
            "include_numbers": False,
        },
    ).move_to(center)

    labels = VGroup()
    # Y-axis labels
    y_val = y_min
    while y_val <= y_max + 1e-6:
        lbl = ui_text(f"{int(y_val)}", font_size=13, color=TEXT_MUTED)
        lbl.next_to(axes.c2p(0.0, y_val), LEFT, buff=0.09)
        labels.add(lbl)
        y_val += y_step

    # X-axis labels
    for xv in (0.0, 0.5, 1.0, 1.5):
        lbl = ui_text(f"{xv:.1f}s", font_size=13, color=TEXT_MUTED)
        lbl.next_to(axes.c2p(xv, y_min), DOWN, buff=0.07)
        labels.add(lbl)

    # Target RPM dashed line
    tgt_line = DashedLine(
        axes.c2p(0.0, TARGET_RPM),
        axes.c2p(T_SIM, TARGET_RPM),
        color=VALID_TEAL,
        stroke_width=1.6,
        dash_length=0.10,
        stroke_opacity=0.65,
    )
    tgt_tag = ui_text("3000", font_size=12, color=VALID_TEAL)
    tgt_tag.next_to(axes.c2p(T_SIM, TARGET_RPM), RIGHT, buff=0.06)
    labels.add(tgt_line, tgt_tag)

    # Shot event vertical ticks
    for idx, ts in enumerate(SHOT_TIMES):
        vl = DashedLine(
            axes.c2p(ts, y_min),
            axes.c2p(ts, y_max),
            color=HIVE_AMBER,
            stroke_width=1.0,
            dash_length=0.06,
            stroke_opacity=0.35,
        )
        b_lbl = ui_text(f"B{idx+1}", font_size=11, color=HIVE_AMBER)
        b_lbl.next_to(axes.c2p(ts, y_max), UP, buff=0.04)
        labels.add(vl, b_lbl)

    return axes, labels


def trace_curve_on_axes(axes: Axes, ts: np.ndarray, ys: np.ndarray, color: str, width: float = 3.2) -> VMobject:
    pts = [axes.c2p(float(x), float(y)) for x, y in zip(ts, ys)]
    curve = VMobject()
    curve.set_stroke(color=color, width=width)
    if len(pts) >= 2:
        curve.set_points_as_corners(pts)
    return curve


def make_dashed_segment_curve(
    axes: Axes,
    ts: np.ndarray,
    ys: np.ndarray,
    color: str,
    width: float = 2.6,
    dash_stride: int = 28,
) -> VGroup:
    """Crisp dashed curve built from short line segments (zero DashedLine crash risk)."""
    grp = VGroup()
    step = max(2, dash_stride)
    for i in range(0, len(ts) - 1, step * 2):
        j = min(len(ts) - 1, i + step)
        p0 = axes.c2p(float(ts[i]), float(ys[i]))
        p1 = axes.c2p(float(ts[j]), float(ys[j]))
        if float(np.linalg.norm(p1 - p0)) > 0.01:
            grp.add(Line(p0, p1, color=color, stroke_width=width))
    return grp


# =============================================================================
# 4. ANIMATED ROBOT RIG: TRANSFER TUNNEL + 4 POLLEN + FLYWHEEL + HOOD + HIVE
# =============================================================================
class ShooterRig:
    """Side-view vector rig synchronized to a simulate_controller() dict."""

    def __init__(self, center: np.ndarray, scale: float = 1.0, show_hive: bool = True):
        self.center = np.array(center, dtype=float)
        self.scale_f = scale

        # Local coordinates before scaling/shifting
        self.p_stage = np.array([-0.78, 0.02, 0.0])
        self.p_tail = np.array([-2.04, -0.35, 0.0])
        self.lane_dir = self.p_stage - self.p_tail
        self.lane_len = float(np.linalg.norm(self.lane_dir))
        self.lane_u = self.lane_dir / self.lane_len
        self.lane_n = np.array([-self.lane_u[1], self.lane_u[0], 0.0])
        self.slot_spacing = self.lane_len / 3.0  # 4 balls at indices 0,1,2,3

        self.launch_u = np.array([math.cos(LAUNCH_ANGLE_RAD), math.sin(LAUNCH_ANGLE_RAD), 0.0])
        self.launch_n = np.array([-self.launch_u[1], self.launch_u[0], 0.0])
        self.p_nip = np.array([-0.28, 0.20, 0.0])
        self.p_muzzle = self.p_nip + self.launch_u * 0.26
        self.p_wheel = self.p_nip + self.launch_n * 0.53
        self.r_wheel = 0.40
        self.r_ball = 0.165
        self.traj_scale = 0.56  # scene units per physical meter (5.0 m -> 2.80 u)
        self.floor_y_local = -0.96

        # Build panel container
        self.panel = RoundedRectangle(
            width=6.80,
            height=2.62,
            corner_radius=0.18,
            fill_color=PANEL_BG,
            fill_opacity=0.90,
            stroke_color=GRID_SLATE,
            stroke_width=1.8,
        )

        # Subtle floor line
        self.floor_line = Line(
            np.array([-3.20, self.floor_y_local, 0.0]),
            np.array([3.20, self.floor_y_local, 0.0]),
            color=GRID_SLATE,
            stroke_width=2.0,
        )

        # Chassis & wheels
        chassis = RoundedRectangle(
            width=3.20,
            height=0.34,
            corner_radius=0.06,
            fill_color="#1E293B",
            fill_opacity=1.0,
            stroke_color=ROBOT_BLUE,
            stroke_width=2.0,
        ).move_to(np.array([-1.28, -0.76, 0.0]))
        drive_wheels = VGroup(*[
            Circle(radius=0.13, fill_color="#0F172A", fill_opacity=1.0,
                   stroke_color=AXIS_GRAY, stroke_width=2.2)
            .move_to(np.array([wx, -0.89, 0.0]))
            for wx in (-2.42, -1.28, -0.14)
        ])

        # Transfer tunnel guide rails
        p_rail_a = self.p_tail - self.lane_u * 0.24
        p_rail_b = self.p_stage + self.lane_u * 0.22
        rail_top = Line(
            p_rail_a + self.lane_n * 0.20,
            p_rail_b + self.lane_n * 0.20,
            color=AXIS_GRAY,
            stroke_width=3.0,
        )
        rail_bot = Line(
            p_rail_a - self.lane_n * 0.21,
            self.p_nip - self.lane_n * 0.21,
            color=AXIS_GRAY,
            stroke_width=3.0,
        )
        transfer_lbl = ui_text("TRANSFER", font_size=13, color=ROBOT_BLUE)
        transfer_lbl.move_to(np.array([-1.58, -0.50, 0.0]))

        # 3 spinning transfer rollers
        self.roller_spokes: list[VGroup] = []
        self.roller_centers: list[np.ndarray] = []
        rollers_grp = VGroup()
        for frac in (0.14, 0.50, 0.86):
            rc = (self.p_tail + self.lane_dir * frac) - self.lane_n * 0.27
            rim = Circle(
                radius=0.085,
                fill_color="#0F172A",
                fill_opacity=1.0,
                stroke_color=ROBOT_BLUE,
                stroke_width=1.8,
            ).move_to(rc)
            sp = VGroup(
                Line(rc + LEFT * 0.068, rc + RIGHT * 0.068, color=ROBOT_BLUE, stroke_width=1.4),
                Line(rc + DOWN * 0.068, rc + UP * 0.068, color=ROBOT_BLUE, stroke_width=1.4),
            )
            self.roller_spokes.append(sp)
            self.roller_centers.append(rc)
            rollers_grp.add(rim, sp)

        # Curved hood arc underneath the nip zone (backspin shooter)
        hood_angles = np.linspace(math.radians(-118), math.radians(-52), 24)
        hood_r = 0.72
        hood_pts = [
            self.p_wheel + np.array([math.cos(a) * hood_r, math.sin(a) * hood_r, 0.0])
            for a in hood_angles
        ]
        hood_arc = VMobject().set_stroke(color=TEXT_MUTED, width=5.0)
        hood_arc.set_points_smoothly(hood_pts)

        # Shooter flywheel
        self.wheel_rim = Circle(
            radius=self.r_wheel,
            fill_color="#0F172A",
            fill_opacity=1.0,
            stroke_color=VALID_TEAL,
            stroke_width=4.0,
        ).move_to(self.p_wheel)
        self.wheel_spokes = VGroup(*[
            Line(
                self.p_wheel + np.array([math.cos(a), math.sin(a), 0.0]) * 0.08,
                self.p_wheel + np.array([math.cos(a), math.sin(a), 0.0]) * (self.r_wheel - 0.04),
                color=TEXT_WHITE,
                stroke_width=2.2,
            )
            for a in (0.0, math.pi / 2.0, math.pi, 1.5 * math.pi)
        ])
        wheel_hub = Circle(
            radius=0.075,
            fill_color=VALID_TEAL,
            fill_opacity=1.0,
            stroke_width=0,
        ).move_to(self.p_wheel)
        shooter_lbl = ui_text("FLYWHEEL", font_size=12, color=TEXT_MUTED).next_to(
            self.wheel_rim, UP, buff=0.06
        )

        # Mini Hive target pocket on the right
        self.hive_local = self.p_muzzle + np.array(
            [HIVE_DIST_M * self.traj_scale, HIVE_DZ_M * self.traj_scale, 0.0]
        )
        hive_grp = VGroup()
        if show_hive:
            pocket = RoundedRectangle(
                width=0.52,
                height=0.34,
                corner_radius=0.06,
                fill_color=HIVE_AMBER,
                fill_opacity=0.28,
                stroke_color=HIVE_AMBER,
                stroke_width=2.6,
            ).move_to(self.hive_local)
            pole = Line(
                self.hive_local + np.array([0.22, -0.17, 0.0]),
                np.array([self.hive_local[0] + 0.22, self.floor_y_local, 0.0]),
                color=AXIS_GRAY,
                stroke_width=2.5,
            )
            h_lbl = ui_text("HIVE", font_size=12, color=HIVE_AMBER).next_to(pocket, UP, buff=0.05)
            hive_grp.add(pole, pocket, h_lbl)

        # 4 trajectory trails + 4 Pollen balls
        self.trails: list[VMobject] = []
        self.balls: list[VGroup] = []
        trails_grp = VGroup()
        balls_grp = VGroup()
        for _ in range(4):
            tr = VMobject().set_stroke(color=HIVE_AMBER, width=2.2, opacity=0.72)
            self.trails.append(tr)
            trails_grp.add(tr)
            b = build_pollen_ball(radius=self.r_ball)
            self.balls.append(b)
            balls_grp.add(b)

        # Root VGroup positioned & scaled once
        self.root = VGroup(
            self.panel,
            self.floor_line,
            chassis,
            drive_wheels,
            rail_top,
            rail_bot,
            transfer_lbl,
            rollers_grp,
            hood_arc,
            trails_grp,
            balls_grp,
            self.wheel_rim,
            self.wheel_spokes,
            wheel_hub,
            shooter_lbl,
            hive_grp,
        )
        self.root.scale(self.scale_f).move_to(self.center)

        # Cache world-space anchors after scaling/shifting
        self.world_stage = self._to_world(self.p_stage)
        self.world_tail = self._to_world(self.p_tail)
        self.world_nip = self._to_world(self.p_nip)
        self.world_muzzle = self._to_world(self.p_muzzle)
        self.world_wheel = self._to_world(self.p_wheel)
        self.world_rollers = [self._to_world(rc) for rc in self.roller_centers]
        self.prev_wheel_ang = 0.0
        self.prev_roller_ang = 0.0
        self.update_at(0.0, SIM_FIXED_NOM, accent_mode="fixed")

    def _to_world(self, local_pt: np.ndarray) -> np.ndarray:
        return self.center + local_pt * self.scale_f

    def _slot_world(self, slot_idx_float: float) -> np.ndarray:
        # slot 0 = stage (near wheel), slot 3 = tail
        local = self.p_stage - self.lane_u * (slot_idx_float * self.slot_spacing)
        return self._to_world(local)

    def _ball_parabola_world(self, v_exit: float, tau: float) -> np.ndarray:
        vx = v_exit * math.cos(LAUNCH_ANGLE_RAD)
        vy = v_exit * math.sin(LAUNCH_ANGLE_RAD)
        dx = vx * tau
        dz = vy * tau - 0.5 * G_EFF * (tau ** 2)
        local = self.p_muzzle + np.array([dx * self.traj_scale, dz * self.traj_scale, 0.0])
        return self._to_world(local)

    def _clamp_flight_time(self, v_exit: float, tau: float) -> tuple[float, bool]:
        """Stop ball cleanly at floor, right border, or Hive pocket."""
        steps = 60
        if tau <= 0.0:
            return 0.0, False
        dt = tau / steps
        t_cur = 0.0
        vx = v_exit * math.cos(LAUNCH_ANGLE_RAD)
        vy = v_exit * math.sin(LAUNCH_ANGLE_RAD)
        for k in range(1, steps + 1):
            tk = k * dt
            dx = vx * tk
            dz = vy * tk - 0.5 * G_EFF * (tk ** 2)
            lx = self.p_muzzle[0] + dx * self.traj_scale
            ly = self.p_muzzle[1] + dz * self.traj_scale
            # Hit Hive pocket
            if (abs(lx - self.hive_local[0]) < 0.24
                    and abs(ly - self.hive_local[1]) < 0.22):
                return tk, True
            if ly <= self.floor_y_local + self.r_ball or lx >= 3.12:
                return tk, True
            t_cur = tk
        return t_cur, False

    def update_at(self, sim_t: float, sim: dict, accent_mode: str = "fixed") -> None:
        t = float(np.clip(sim_t, 0.0, T_SIM))
        ts = sim["t"]

        # 1. Spin flywheel strictly proportional to simulated angle
        w_ang = float(np.interp(t, ts, sim["wheel_angle"]))
        d_ang = w_ang - self.prev_wheel_ang
        if abs(d_ang) > 1e-6:
            # CCW rotation = positive angle -> backspin launching up-right
            self.wheel_spokes.rotate(d_ang, about_point=self.world_wheel)
            self.prev_wheel_ang = w_ang

        # Flash flywheel rim on contact
        in_contact = any(s_t <= t < s_t + T_CONTACT for s_t in SHOT_TIMES)
        if in_contact:
            self.wheel_rim.set_stroke(
                color=INVALID_CORAL if accent_mode == "fixed" else OPTIMAL_GOLD,
                width=5.4,
            )
        else:
            rpm_now = float(np.interp(t, ts, sim["rpm"]))
            if abs(TARGET_RPM - rpm_now) < 110:
                rim_col = VALID_TEAL
            elif abs(TARGET_RPM - rpm_now) < 320:
                rim_col = HIVE_AMBER
            else:
                rim_col = INVALID_CORAL
            self.wheel_rim.set_stroke(color=rim_col, width=4.0)

        # 2. Spin transfer rollers only while feeding a ball into the shooter
        feeding_active = any((s_t - FEED_LEAD) <= t <= s_t for s_t in SHOT_TIMES)
        if feeding_active:
            r_step = -0.18
            for sp, rc in zip(self.roller_spokes, self.world_rollers):
                sp.rotate(r_step, about_point=rc)

        # 3. Position all 4 Pollen balls smoothly across queue -> nip -> launch arc
        shots = sim["shots"]
        for i in range(4):
            t_feed = SHOT_TIMES[i] - FEED_LEAD
            t_hit = SHOT_TIMES[i]
            t_exit = t_hit + T_CONTACT
            ball = self.balls[i]
            trail = self.trails[i]

            if t < t_feed:
                # Queued in transfer tunnel; slide forward as prior balls fire
                shift = sum(
                    max(0.0, min(1.0, (t - (SHOT_TIMES[j] - FEED_LEAD)) / FEED_LEAD))
                    for j in range(i)
                )
                ball.move_to(self._slot_world(i - shift))
                ball.set_opacity(1.0)
                trail.set_points([])
                trail.set_stroke(opacity=0.0)
            elif t < t_hit:
                # Feeding from staging slot into flywheel nip point
                u = (t - t_feed) / FEED_LEAD
                pos = self.world_stage * (1.0 - u) + self.world_nip * u
                ball.move_to(pos)
                ball.set_opacity(1.0)
                trail.set_points([])
                trail.set_stroke(opacity=0.0)
            elif t < t_exit:
                # Accelerating through curved hood
                u = (t - t_hit) / T_CONTACT
                pos = self.world_nip * (1.0 - u) + self.world_muzzle * u
                ball.move_to(pos)
                ball.set_opacity(1.0)
                trail.set_points([])
                trail.set_stroke(opacity=0.0)
            else:
                # Launched along parabola using simulated post-contact exit velocity
                v_exit = shots[i]["v_exit"] if i < len(shots) else V_EXIT_TARGET
                tau_max, landed = self._clamp_flight_time(v_exit, t - t_exit)
                pos = self._ball_parabola_world(v_exit, tau_max)
                ball.move_to(pos)
                ball.set_opacity(0.45 if landed else 1.0)

                # Update arc trail left behind by ball i
                if tau_max > 0.015:
                    n_pts = 18
                    pts = [
                        self._ball_parabola_world(v_exit, tau_max * k / (n_pts - 1))
                        for k in range(n_pts)
                    ]
                    if accent_mode == "fixed":
                        t_cols = [VALID_TEAL, OPTIMAL_GOLD, HIVE_AMBER, INVALID_CORAL]
                        trail_col = t_cols[i]
                    else:
                        trail_col = VALID_TEAL
                    trail.set_points_as_corners(pts)
                    trail.set_stroke(color=trail_col, width=2.3, opacity=0.72)


# =============================================================================
# 5. SHARED FRAME-0 HELPER (EXACT MATCH FOR BEAT 1 & SEAMLESS LOOP)
# =============================================================================
def build_hook_start(total_beats: int = 4) -> dict:
    pbar = make_progress_bar(total_beats, 0)
    hook_tag = ui_text("FTC SHOOTER PHYSICS", font_size=21, color=HIVE_AMBER).move_to(UP * 4.55)
    hook_title = ui_text(
        "4 Balls. 1 Flywheel.\nWatch RPM Drop!",
        font_size=42,
        color=TEXT_WHITE,
        line_spacing=0.92,
    ).move_to(UP * 3.55)

    rig = ShooterRig(center=np.array([0.0, 1.15, 0.0]), scale=1.0, show_hive=True)
    telem_pill = make_pill(
        f"RPM: 3000  |  v₀: {V_EXIT_TARGET:.2f} m/s  |  Pollen: 4/4",
        width=7.0,
        height=0.56,
        stroke_color=INVALID_CORAL,
        text_color=TEXT_WHITE,
        font_size=19,
        center=np.array([0.0, -0.66, 0.0]),
    )
    rpm_axes, rpm_labels = build_rpm_axes(
        width=6.0,
        height=1.55,
        y_min=2000.0,
        y_max=3500.0,
        y_step=500.0,
        center=np.array([0.10, -1.96, 0.0]),
    )
    axes_grp = VGroup(rpm_axes, rpm_labels)
    return {
        "pbar": pbar,
        "hook_tag": hook_tag,
        "hook_title": hook_title,
        "rig": rig,
        "telem_pill": telem_pill,
        "rpm_axes": rpm_axes,
        "rpm_labels": rpm_labels,
        "axes_grp": axes_grp,
    }


# =============================================================================
# 6. EDGE-TTS SYNTHESIS + WORD-TIMED SUBTITLES (CACHE FIX INCLUDED)
# =============================================================================
async def _stream_tts_with_words(text: str, mp3_path: Path) -> list[dict]:
    words: list[dict] = []
    try:
        comm = edge_tts.Communicate(
            text=text,
            voice=TTS_VOICE,
            rate=TTS_RATE,
            pitch=TTS_PITCH,
            boundary="WordBoundary",
        )
    except TypeError:
        comm = edge_tts.Communicate(
            text=text,
            voice=TTS_VOICE,
            rate=TTS_RATE,
            pitch=TTS_PITCH,
        )

    with mp3_path.open("wb") as f:
        async for chunk in comm.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                f.write(chunk["data"])
            elif ctype == "WordBoundary":
                words.append({
                    "offset": float(chunk.get("offset", 0)) / 10_000_000.0,
                    "duration": float(chunk.get("duration", 0)) / 10_000_000.0,
                    "text": str(chunk.get("text", "")),
                })
    return words


def synthesize_tts(text: str) -> tuple[Path | None, float, list[dict]]:
    """Returns (audio_path_or_None, duration_s, word_events)."""
    key_raw = f"{TTS_VOICE}|{TTS_RATE}|{TTS_PITCH}|{TRIM_SILENCE}|{text}"
    digest = hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:16]
    mp3_path = AUDIO_CACHE / f"{digest}.mp3"
    words_path = AUDIO_CACHE / f"{digest}.words.json"

    word_events: list[dict] = []
    if edge_tts is not None:
        if not mp3_path.exists() or mp3_path.stat().st_size == 0:
            try:
                word_events = asyncio.run(_stream_tts_with_words(text, mp3_path))
                if word_events:
                    words_path.write_text(json.dumps(word_events), encoding="utf-8")
            except Exception as exc:
                print(f"[TTS] Could not generate audio ({exc}) -> silent fallback timing.")
                if mp3_path.exists():
                    mp3_path.unlink(missing_ok=True)

        # Bug fix: reload .words.json on cached .mp3 hits even when TRIM_SILENCE=False
        if not word_events and words_path.exists():
            try:
                word_events = json.loads(words_path.read_text(encoding="utf-8"))
            except Exception:
                word_events = []

    if mp3_path.exists() and mp3_path.stat().st_size > 0:
        dur = 0.0
        if MutagenMP3 is not None:
            try:
                dur = float(MutagenMP3(str(mp3_path)).info.length)
            except Exception:
                dur = 0.0
        if dur <= 0.1 and word_events:
            last = word_events[-1]
            dur = float(last["offset"] + last["duration"] + 0.22)
        if dur <= 0.1:
            dur = max(1.8, len(text.split()) / 2.6)
        return mp3_path, dur, word_events

    # Offline fallback pace (2.6 words/sec)
    est_dur = max(1.8, len(text.split()) / 2.6)
    return None, est_dur, []


def chunk_subtitles(
    text: str,
    total_dur: float,
    word_events: list[dict],
    words_per_chunk: int = 3,
) -> list[tuple[float, float, str]]:
    """Build (t_start, t_end, snippet) subtitle chunks aligned to speech."""
    tokens = re.findall(r"\S+", text)
    if not tokens:
        return []

    if word_events and len(word_events) >= max(2, int(len(tokens) * 0.6)):
        chunks: list[tuple[float, float, str]] = []
        for i in range(0, len(word_events), words_per_chunk):
            grp = word_events[i:i + words_per_chunk]
            t0 = max(0.0, float(grp[0]["offset"]))
            t1 = min(total_dur, float(grp[-1]["offset"] + max(0.14, grp[-1]["duration"])))
            label = " ".join(w["text"] for w in grp).strip()
            if label:
                chunks.append((t0, max(t0 + 0.12, t1), label))
        return chunks

    # Character-weighted fallback timing
    weights = [max(1, len(tok)) for tok in tokens]
    total_w = float(sum(weights))
    chunks = []
    cur = 0.0
    for i in range(0, len(tokens), words_per_chunk):
        grp = tokens[i:i + words_per_chunk]
        frac = sum(weights[i:i + words_per_chunk]) / total_w
        dt = max(0.18, total_dur * frac)
        t0 = cur
        t1 = min(total_dur, cur + dt)
        chunks.append((t0, t1, " ".join(grp)))
        cur = t1
    return chunks


def make_subtitle_pill(text: str, accent: str = HIVE_AMBER) -> VGroup:
    txt = ui_text(text, font_size=22, color=TEXT_WHITE)
    if txt.width > 6.4:
        txt.scale_to_fit_width(6.4)
    pad_w = max(1.8, txt.width + 0.54)
    bg = RoundedRectangle(
        width=pad_w,
        height=0.58,
        corner_radius=0.16,
        fill_color="#0F172A",
        fill_opacity=0.95,
        stroke_color=accent,
        stroke_width=2.0,
    )
    pill = VGroup(bg, txt).move_to(np.array([0.0, SUBTITLE_Y, 0.0]))
    return pill


# =============================================================================
# 7. MAIN 9:16 SCENE: ShooterControlReel
# =============================================================================
class ShooterControlReel(Scene):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._srt_entries: list[tuple[float, float, str]] = []
        self._elapsed: float = 0.0

    def _export_srt(self) -> None:
        lines: list[str] = []
        for idx, (t0, t1, txt) in enumerate(self._srt_entries, start=1):
            lines.append(str(idx))
            lines.append(f"{self._fmt_srt(t0)} --> {self._fmt_srt(t1)}")
            lines.append(txt)
            lines.append("")
        SRT_OUTPUT.write_text("\n".join(lines), encoding="utf-8")

    @staticmethod
    def _fmt_srt(sec: float) -> str:
        ms = int(round(max(0.0, sec) * 1000))
        h, ms = divmod(ms, 3_600_000)
        m, ms = divmod(ms, 60_000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    def _run_beat(
        self,
        speech_text: str,
        accent: str,
        prev_sub: Mobject | None = None,
        tail_pad: float = 0.08,
        visual_events: Callable[[float], list[tuple[float, list, float]]] | None = None,
    ) -> Mobject | None:
        """Play audio + word-synced subtitle pills + scheduled visual animations."""
        audio_path, audio_dur, word_events = synthesize_tts(speech_text)
        total_dur = audio_dur + tail_pad
        if audio_path is not None:
            self.add_sound(str(audio_path))

        subs = chunk_subtitles(speech_text, audio_dur, word_events, words_per_chunk=3)
        for t0, t1, label in subs:
            self._srt_entries.append((self._elapsed + t0, self._elapsed + t1, label))

        # Merge subtitle swap events and visual events into one sorted timeline
        timeline: list[tuple[float, int, str, object, float]] = []
        if visual_events is not None:
            for t_ev, anims, rt in visual_events(total_dur):
                timeline.append((max(0.0, min(t_ev, total_dur)), 0, "vis", anims, max(0.04, rt)))
        for t0, _, label in subs:
            timeline.append((max(0.0, min(t0, total_dur - 0.02)), 1, "sub", label, 0.0))
        timeline.sort(key=lambda item: (item[0], item[1]))

        cur_sub = prev_sub
        cur_t = 0.0
        for ev_t, _, kind, payload, rt in timeline:
            gap = ev_t - cur_t
            if gap > 0.015:
                self.wait(gap)
                cur_t = ev_t

            if kind == "sub":
                new_sub = make_subtitle_pill(str(payload), accent=accent)
                if cur_sub is not None:
                    self.remove(cur_sub)
                self.add(new_sub)
                cur_sub = new_sub
            else:
                anims = payload
                avail = max(0.04, total_dur - cur_t)
                use_rt = min(rt, avail)
                self.play(*anims, run_time=use_rt)
                cur_t += use_rt

        rem = total_dur - cur_t
        if rem > 0.015:
            self.wait(rem)
        self._elapsed += total_dur
        return cur_sub

    def construct(self) -> None:
        # =====================================================================
        # BEAT 1: HOOK — 4 POLLEN BURST UNDER FIXED 55% POWER
        # =====================================================================
        hook = build_hook_start(4)
        pbar = hook["pbar"]
        hook_tag = hook["hook_tag"]
        hook_title = hook["hook_title"]
        rig_1: ShooterRig = hook["rig"]
        telem_pill = hook["telem_pill"]
        rpm_axes_1: Axes = hook["rpm_axes"]
        rpm_labels_1 = hook["rpm_labels"]
        axes_grp_1 = hook["axes_grp"]

        self.add(pbar, hook_tag, hook_title, rig_1.root, telem_pill, axes_grp_1)

        # Live RPM trace & dynamic telemetry readout
        t_tr_1 = ValueTracker(0.0)
        trace_1 = VMobject().set_stroke(color=INVALID_CORAL, width=3.4)
        self.add(trace_1)

        def _upd_trace_1(mob: VMobject) -> None:
            now = t_tr_1.get_value()
            mask = SIM_FIXED_NOM["t"] <= now
            ts_sub = SIM_FIXED_NOM["t"][mask]
            ys_sub = SIM_FIXED_NOM["rpm"][mask]
            if len(ts_sub) >= 2:
                # Subsample lightly for fast rendering
                stride = max(1, len(ts_sub) // 140)
                pts = [rpm_axes_1.c2p(float(x), float(y))
                       for x, y in zip(ts_sub[::stride], ys_sub[::stride])]
                pts.append(rpm_axes_1.c2p(float(ts_sub[-1]), float(ys_sub[-1])))
                mob.set_points_as_corners(pts)

        def _upd_rig_1(mob: Mobject) -> None:
            rig_1.update_at(t_tr_1.get_value(), SIM_FIXED_NOM, accent_mode="fixed")

        last_telem = {"key": ""}

        def _upd_telem_1(mob: VGroup) -> None:
            now = t_tr_1.get_value()
            rpm_now = float(np.interp(now, SIM_FIXED_NOM["t"], SIM_FIXED_NOM["rpm"]))
            v_now = rpm_to_exit_vel(rpm_now)
            left = sum(1 for st in SHOT_TIMES if now < st)
            key = f"{int(round(rpm_now / 10) * 10)}|{v_now:.1f}|{left}"
            if key == last_telem["key"]:
                return
            last_telem["key"] = key
            col = VALID_TEAL if rpm_now > 2860 else (HIVE_AMBER if rpm_now > 2600 else INVALID_CORAL)
            new_txt = ui_text(
                f"RPM: {rpm_now:.0f}  |  v₀: {v_now:.2f} m/s  |  Pollen: {left}/4",
                font_size=19,
                color=TEXT_WHITE,
            )
            if new_txt.width > 6.64:
                new_txt.scale_to_fit_width(6.64)
            new_txt.move_to(mob[0].get_center())
            mob[0].set_stroke(color=col, width=2.2)
            mob[1].become(new_txt)

        trace_1.add_updater(_upd_trace_1)
        rig_1.root.add_updater(_upd_rig_1)
        telem_pill.add_updater(_upd_telem_1)

        s_f0 = SIM_FIXED_NOM["shots"][0]
        s_f3 = SIM_FIXED_NOM["shots"][-1]
        total_rpm_drop = TARGET_RPM - s_f3["rpm_post"]
        v_loss_pct = (1.0 - s_f3["v_exit"] / V_EXIT_TARGET) * 100.0

        def _beat1_events(d: float):
            anim_rt = max(2.2, d - 0.55)
            return [
                (0.25, [t_tr_1.animate(rate_func=linear).set_value(T_SIM)], anim_rt),
            ]

        sub = self._run_beat(
            speech_text=(
                f"Four Pollen, one flywheel. Every shot steals speed. "
                f"Under fixed power, all four drop {total_rpm_drop:.0f} RPM, "
                f"losing {v_loss_pct:.0f} percent exit speed."
            ),
            accent=INVALID_CORAL,
            prev_sub=None,
            tail_pad=0.10,
            visual_events=_beat1_events,
        )

        # Clear updaters before morphing to Beat 2
        trace_1.clear_updaters()
        rig_1.root.clear_updaters()
        telem_pill.clear_updaters()

        # =====================================================================
        # BEAT 2: VELOCITY DROP BAR CHART + PURE P-LOOP FLAW
        # =====================================================================
        pbar_2 = make_progress_bar(4, 1)
        title_2 = ui_text(
            "Exit Speed Drop &\nPure P-Loop Flaw",
            font_size=40,
            color=TEXT_WHITE,
            line_spacing=0.92,
        ).move_to(UP * 3.55)

        # Upper card: 4-ball exit velocity bar chart (Fixed Power)
        bar_panel = RoundedRectangle(
            width=6.80,
            height=2.22,
            corner_radius=0.16,
            fill_color=PANEL_BG,
            fill_opacity=0.92,
            stroke_color=GRID_SLATE,
            stroke_width=1.8,
        ).move_to(UP * 1.48)
        bar_hdr = ui_text("FIXED 55% POWER — EXIT VELOCITY (m/s)", font_size=14, color=TEXT_MUTED)
        bar_hdr.move_to(np.array([0.0, 2.34, 0.0]))

        v_min_bar, v_max_bar = 5.5, 10.5
        bar_base_y = 0.72
        bar_max_h = 1.32
        bar_w = 0.88
        bar_xs = [-2.05, -0.68, 0.68, 2.05]
        bar_cols = [VALID_TEAL, OPTIMAL_GOLD, HIVE_AMBER, INVALID_CORAL]

        def _v_to_h(v: float) -> float:
            return bar_max_h * max(0.05, min(1.0, (v - v_min_bar) / (v_max_bar - v_min_bar)))

        tgt_bar_y = bar_base_y + _v_to_h(V_EXIT_TARGET)
        tgt_bar_line = DashedLine(
            np.array([-2.85, tgt_bar_y, 0.0]),
            np.array([2.85, tgt_bar_y, 0.0]),
            color=VALID_TEAL,
            stroke_width=1.8,
            dash_length=0.10,
        )
        tgt_bar_lbl = ui_text(f"target {V_EXIT_TARGET:.2f}", font_size=12, color=VALID_TEAL)
        tgt_bar_lbl.move_to(np.array([2.15, tgt_bar_y + 0.14, 0.0]))

        bars_grp = VGroup()
        for i, shot in enumerate(SIM_FIXED_NOM["shots"]):
            bh = _v_to_h(shot["v_exit"])
            rect = RoundedRectangle(
                width=bar_w,
                height=bh,
                corner_radius=0.06,
                fill_color=bar_cols[i],
                fill_opacity=0.88,
                stroke_color=bar_cols[i],
                stroke_width=1.4,
            ).move_to(np.array([bar_xs[i], bar_base_y + bh / 2.0, 0.0]))
            val_lbl = ui_text(f"{shot['v_exit']:.2f}", font_size=16, color=TEXT_WHITE)
            val_lbl.next_to(rect, UP, buff=0.06)
            idx_lbl = ui_text(
                f"Ball {i+1}\n{shot['rpm_post']:.0f} RPM",
                font_size=12,
                color=TEXT_MUTED,
                line_spacing=0.9,
            ).move_to(np.array([bar_xs[i], bar_base_y - 0.19, 0.0]))
            bars_grp.add(rect, val_lbl, idx_lbl)

        bar_card = VGroup(bar_panel, bar_hdr, tgt_bar_line, tgt_bar_lbl, bars_grp)

        # Middle impact pill (swaps from Δv drop -> P-loop plugging watts)
        dv_total = V_EXIT_TARGET - s_f3["v_exit"]
        impact_pill = make_pill(
            f"Ball 1→4: {s_f0['v_exit']:.2f} → {s_f3['v_exit']:.2f} m/s  (Δ −{dv_total:.2f} m/s)",
            width=7.0,
            height=0.52,
            stroke_color=INVALID_CORAL,
            text_color=INVALID_CORAL,
            font_size=18,
            center=np.array([0.0, -0.05, 0.0]),
        )
        p_bump_idx = int(round(1.62 / DT_SIM))
        v_plug = SIM_P_BUMP["v_cmd"][p_bump_idx]
        i_plug = abs(SIM_P_BUMP["current"][p_bump_idx])
        w_plug = SIM_P_BUMP["power_w"][p_bump_idx]
        plug_pill = make_pill(
            f"Overshoot 3300 RPM → {v_plug:.1f} V  |  {i_plug:.1f} A  |  {w_plug:.0f} W Burned",
            width=7.0,
            height=0.52,
            stroke_color=WHIP_PURPLE,
            text_color=WHIP_PURPLE,
            font_size=18,
            center=np.array([0.0, -0.05, 0.0]),
        )

        # Lower card: Pure P-Loop RPM response + 3300 RPM bump
        p_card_bg = RoundedRectangle(
            width=6.80,
            height=2.18,
            corner_radius=0.16,
            fill_color=PANEL_BG,
            fill_opacity=0.92,
            stroke_color=GRID_SLATE,
            stroke_width=1.8,
        ).move_to(DOWN * 1.72)
        p_hdr = ui_text("PURE P-LOOP (kP = 0.020 V/RPM) — DROOPS & PLUGS", font_size=13, color=ROBOT_BLUE)
        p_hdr.move_to(np.array([0.0, -0.82, 0.0]))
        p_axes, p_labels = build_rpm_axes(
            width=5.75,
            height=1.35,
            y_min=2000.0,
            y_max=3500.0,
            y_step=500.0,
            center=np.array([0.12, -1.80, 0.0]),
        )
        stride_p = max(1, len(SIM_P_BUMP["t"]) // 220)
        p_curve = trace_curve_on_axes(
            p_axes,
            SIM_P_BUMP["t"][::stride_p],
            SIM_P_BUMP["rpm"][::stride_p],
            color=ROBOT_BLUE,
            width=3.2,
        )
        bump_dot = Dot(
            point=p_axes.c2p(1.62, 3300.0),
            radius=0.09,
            color=INVALID_CORAL,
        )
        bump_lbl = ui_text("3300 bump\n−6.0 V!", font_size=12, color=INVALID_CORAL, line_spacing=0.9)
        bump_lbl.next_to(bump_dot, LEFT, buff=0.12).shift(UP * 0.04)

        p_card_base = VGroup(p_card_bg, p_hdr, p_axes, p_labels)

        def _beat2_events(d: float):
            return [
                (
                    0.05,
                    [
                        ReplacementTransform(pbar, pbar_2),
                        ReplacementTransform(hook_title, title_2),
                        FadeOut(rig_1.root),
                        FadeOut(telem_pill),
                        FadeOut(axes_grp_1),
                        FadeOut(trace_1),
                        FadeIn(bar_card),
                        FadeIn(impact_pill),
                        FadeIn(p_card_base),
                    ],
                    0.48,
                ),
                (max(1.4, d * 0.36), [Create(p_curve)], 1.15),
                (
                    max(2.9, d * 0.62),
                    [
                        FadeIn(bump_dot),
                        FadeIn(bump_lbl),
                        ReplacementTransform(impact_pill, plug_pill),
                    ],
                    0.45,
                ),
            ]

        sub = self._run_beat(
            speech_text=(
                f"That drops ball speed from {s_f0['v_exit']:.1f} down to {s_f3['v_exit']:.1f} meters per second. "
                f"A pure P-loop recovers faster, yet droops 300 RPM low, "
                f"and burns {w_plug:.0f} watts reversing on overshoot."
            ),
            accent=ROBOT_BLUE,
            prev_sub=sub,
            tail_pad=0.10,
            visual_events=_beat2_events,
        )
        pbar = pbar_2

        # =====================================================================
        # BEAT 3: 8 BENCH POINTS + ORDINARY LEAST SQUARES LINEAR REGRESSION
        # =====================================================================
        pbar_3 = make_progress_bar(4, 2)
        title_3 = ui_text(
            "Fit kV & kS with\nLinear Regression",
            font_size=40,
            color=TEXT_WHITE,
            line_spacing=0.92,
        ).move_to(UP * 3.55)

        reg_panel = RoundedRectangle(
            width=6.90,
            height=3.65,
            corner_radius=0.16,
            fill_color=PANEL_BG,
            fill_opacity=0.92,
            stroke_color=GRID_SLATE,
            stroke_width=1.8,
        ).move_to(UP * 0.86)

        reg_axes = Axes(
            x_range=[0.0, 5000.0, 1000.0],
            y_range=[0.0, 12.0, 2.0],
            x_length=5.55,
            y_length=2.82,
            tips=False,
            axis_config={
                "color": AXIS_GRAY,
                "stroke_width": 2.2,
                "include_numbers": False,
            },
        ).move_to(np.array([0.22, 0.90, 0.0]))

        reg_labels = VGroup()
        for xv in (0, 1000, 2000, 3000, 4000, 5000):
            lbl = ui_text(f"{xv}", font_size=13, color=TEXT_MUTED)
            lbl.next_to(reg_axes.c2p(xv, 0.0), DOWN, buff=0.09)
            reg_labels.add(lbl)
        x_title = ui_text("Flywheel Speed (RPM)", font_size=14, color=TEXT_MUTED)
        x_title.next_to(reg_axes.c2p(2500.0, 0.0), DOWN, buff=0.33)
        for yv in (0, 2, 4, 6, 8, 10, 12):
            lbl = ui_text(f"{yv}V", font_size=13, color=TEXT_MUTED)
            lbl.next_to(reg_axes.c2p(0.0, yv), LEFT, buff=0.09)
            reg_labels.add(lbl)
        y_title = ui_text("Motor Voltage (V)", font_size=14, color=TEXT_MUTED).rotate(math.pi / 2)
        y_title.next_to(reg_axes.c2p(0.0, 6.0), LEFT, buff=0.52)
        reg_labels.add(x_title, y_title)

        # Light horizontal gridlines
        reg_grid = VGroup(*[
            Line(
                reg_axes.c2p(0.0, yv),
                reg_axes.c2p(5000.0, yv),
                color=GRID_SLATE,
                stroke_width=1.0,
                stroke_opacity=0.65,
            )
            for yv in (2, 4, 6, 8, 10, 12)
        ])

        # 8 bench data dots
        bench_dots = VGroup(*[
            Dot(point=reg_axes.c2p(rx, vy), radius=0.085, color=HIVE_AMBER)
            for rx, vy in BENCH_POINTS
        ])

        # OLS regression line (dashed extrapolation 0->800, solid 800->4850)
        extrap_line = DashedLine(
            reg_axes.c2p(0.0, K_S_FIT),
            reg_axes.c2p(800.0, K_S_FIT + K_V_FIT * 800.0),
            color=VALID_TEAL,
            stroke_width=3.0,
            dash_length=0.09,
        )
        fit_line = Line(
            reg_axes.c2p(800.0, K_S_FIT + K_V_FIT * 800.0),
            reg_axes.c2p(4850.0, K_S_FIT + K_V_FIT * 4850.0),
            color=VALID_TEAL,
            stroke_width=3.8,
        )
        ks_dot = Dot(point=reg_axes.c2p(0.0, K_S_FIT), radius=0.095, color=OPTIMAL_GOLD)
        ks_tag = ui_text(f"kS={K_S_FIT:.2f}V", font_size=14, color=OPTIMAL_GOLD)
        ks_tag.next_to(ks_dot, RIGHT, buff=0.14).shift(UP * 0.24)

        # Vertical residual bars from each data point to the OLS line
        residuals = VGroup()
        for rx, vy in BENCH_POINTS:
            y_hat = K_S_FIT + K_V_FIT * rx
            p0 = reg_axes.c2p(rx, vy)
            p1 = reg_axes.c2p(rx, y_hat)
            if float(np.linalg.norm(p1 - p0)) > 0.01:
                residuals.add(Line(p0, p1, color=INVALID_CORAL, stroke_width=2.4, stroke_opacity=0.9))

        # OLS formula & result card below graph
        eq_card = RoundedRectangle(
            width=6.90,
            height=1.52,
            corner_radius=0.16,
            fill_color=PANEL_LIGHT,
            fill_opacity=0.96,
            stroke_color=VALID_TEAL,
            stroke_width=2.2,
        ).move_to(DOWN * 1.92)
        eq_line1 = ui_text(f"OLS Linear Regression  (n = {len(BENCH_POINTS)} bench points)", font_size=16, color=HIVE_AMBER)
        eq_line2 = ui_text(
            f"kV = Σ(x−μx)(y−μy) / Σ(x−μx)² = {K_V_FIT:.5f} V/RPM",
            font_size=17,
            color=VALID_TEAL,
        )
        eq_line3 = ui_text(
            f"kS = μy − kV·μx = {K_S_FIT:.2f} V    |    R² = {R2_FIT:.3f}",
            font_size=17,
            color=OPTIMAL_GOLD,
        )
        for line in (eq_line1, eq_line2, eq_line3):
            if line.width > 6.45:
                line.scale_to_fit_width(6.45)
        eq_txt = VGroup(eq_line1, eq_line2, eq_line3).arrange(DOWN, buff=0.14).move_to(eq_card.get_center())

        reg_legend = ui_text(
            "● 8 Bench Tests    |    | Residual (e)    |    — OLS Best Fit",
            font_size=14,
            color=TEXT_MUTED,
        ).move_to(DOWN * 2.94)

        reg_base = VGroup(reg_panel, reg_grid, reg_axes, reg_labels)

        def _beat3_events(d: float):
            return [
                (
                    0.05,
                    [
                        ReplacementTransform(pbar, pbar_3),
                        ReplacementTransform(title_2, title_3),
                        FadeOut(bar_card),
                        FadeOut(plug_pill),
                        FadeOut(p_card_base),
                        FadeOut(p_curve),
                        FadeOut(bump_dot),
                        FadeOut(bump_lbl),
                        FadeIn(reg_base),
                        FadeIn(reg_legend),
                    ],
                    0.46,
                ),
                (0.56, [FadeIn(d_m, scale=1.4) for d_m in bench_dots], 0.55),
                (
                    max(1.3, d * 0.30),
                    [Create(fit_line), Create(extrap_line), FadeIn(ks_dot), FadeIn(ks_tag)],
                    0.85,
                ),
                (
                    max(2.3, d * 0.48),
                    [Create(r_l) for r_l in residuals] + [FadeIn(eq_card), FadeIn(eq_txt)],
                    0.65,
                ),
            ]

        sub = self._run_beat(
            speech_text=(
                f"Instead, measure eight bench speeds and run linear regression. "
                f"Least squares averages out noise to lock in slope kV at {K_V_FIT:.5f}, "
                f"friction offset kS at {K_S_FIT:.2f} volts, with R squared of {R2_FIT:.3f}."
            ),
            accent=VALID_TEAL,
            prev_sub=sub,
            tail_pad=0.10,
            visual_events=_beat3_events,
        )
        pbar = pbar_3

        # =====================================================================
        # BEAT 4: 4-POLLEN BURST RACE (FIXED vs PURE P vs FF+P+VCOMP)
        # =====================================================================
        pbar_4 = make_progress_bar(4, 3)
        title_4 = ui_text(
            "4-Pollen Burst:\nAll 3 Controllers",
            font_size=40,
            color=TEXT_WHITE,
            line_spacing=0.92,
        ).move_to(UP * 3.55)

        # Compact animated rig running the winning FF+P+Vcomp controller
        rig_4 = ShooterRig(center=np.array([0.0, 1.60, 0.0]), scale=0.80, show_hive=True)

        # Race Axes comparing all 3 controllers under burst + 12->10.2 V sag
        race_axes, race_labels = build_rpm_axes(
            width=6.0,
            height=1.95,
            y_min=1900.0,
            y_max=3300.0,
            y_step=350.0,
            center=np.array([0.10, -0.92, 0.0]),
        )
        # Shaded battery-sag band after t=0.80s
        sag_rect = Polygon(
            race_axes.c2p(0.80, 1900.0),
            race_axes.c2p(T_SIM, 1900.0),
            race_axes.c2p(T_SIM, 3300.0),
            race_axes.c2p(0.80, 3300.0),
            fill_color=INVALID_CORAL,
            fill_opacity=0.08,
            stroke_width=0,
        )
        sag_lbl = ui_text("Sag: 12→10.2V", font_size=12, color=INVALID_CORAL)
        sag_lbl.move_to(race_axes.c2p(1.42, 2000.0))
        race_grp = VGroup(sag_rect, race_axes, race_labels, sag_lbl)

        # Spread comparison pill
        dv_fixed_sag = V_EXIT_TARGET - SIM_FIXED_SAG["shots"][-1]["v_exit"]
        dv_ff_sag = V_EXIT_TARGET - SIM_FF_SAG["shots"][-1]["v_exit"]
        legend_pill = make_pill(
            f"— FF+P (Δv −{dv_ff_sag:.2f})   — P-Loop   -- Fixed (Δv −{dv_fixed_sag:.2f})",
            width=7.15,
            height=0.54,
            stroke_color=VALID_TEAL,
            text_color=TEXT_WHITE,
            font_size=17,
            center=np.array([0.0, -2.56, 0.0]),
        )

        # Live synced curves
        t_tr_4 = ValueTracker(0.0)
        c_fixed = VMobject().set_stroke(color=INVALID_CORAL, width=2.8, opacity=0.88)
        c_p = VMobject().set_stroke(color=ROBOT_BLUE, width=2.8, opacity=0.88)
        c_ff = VMobject().set_stroke(color=VALID_TEAL, width=3.8, opacity=1.0)

        def _make_race_upd(sim_data: dict):
            def _upd(mob: VMobject) -> None:
                now = t_tr_4.get_value()
                mask = sim_data["t"] <= now
                ts_s = sim_data["t"][mask]
                ys_s = sim_data["rpm"][mask]
                if len(ts_s) >= 2:
                    stride = max(1, len(ts_s) // 140)
                    pts = [
                        race_axes.c2p(float(x), float(np.clip(y, 1900.0, 3300.0)))
                        for x, y in zip(ts_s[::stride], ys_s[::stride])
                    ]
                    pts.append(race_axes.c2p(float(ts_s[-1]), float(np.clip(ys_s[-1], 1900.0, 3300.0))))
                    mob.set_points_as_corners(pts)
            return _upd

        def _upd_rig_4(mob: Mobject) -> None:
            rig_4.update_at(t_tr_4.get_value(), SIM_FF_SAG, accent_mode="ff_p")

        def _beat4_events(d: float):
            race_rt = max(2.2, d - 0.85)
            return [
                (
                    0.05,
                    [
                        ReplacementTransform(pbar, pbar_4),
                        ReplacementTransform(title_3, title_4),
                        FadeOut(reg_base),
                        FadeOut(reg_legend),
                        FadeOut(bench_dots),
                        FadeOut(fit_line),
                        FadeOut(extrap_line),
                        FadeOut(ks_dot),
                        FadeOut(ks_tag),
                        FadeOut(residuals),
                        FadeOut(eq_card),
                        FadeOut(eq_txt),
                        FadeIn(rig_4.root),
                        FadeIn(race_grp),
                        FadeIn(legend_pill),
                    ],
                    0.46,
                ),
                (0.55, [t_tr_4.animate(rate_func=linear).set_value(T_SIM)], race_rt),
            ]

        self.add(c_fixed, c_p, c_ff)
        c_fixed.add_updater(_make_race_upd(SIM_FIXED_SAG))
        c_p.add_updater(_make_race_upd(SIM_P_SAG))
        c_ff.add_updater(_make_race_upd(SIM_FF_SAG))
        rig_4.root.add_updater(_upd_rig_4)

        sub = self._run_beat(
            speech_text=(
                "Pair that feedforward with voltage compensation and a tiny P term. "
                "Even with battery sag, all four launches snap right back to 3000 RPM "
                "and fly along the exact same arc."
            ),
            accent=VALID_TEAL,
            prev_sub=sub,
            tail_pad=0.10,
            visual_events=_beat4_events,
        )

        # Clear updaters before seamless Frame-0 loop morph
        c_fixed.clear_updaters()
        c_p.clear_updaters()
        c_ff.clear_updaters()
        rig_4.root.clear_updaters()

        # =====================================================================
        # LOOP TRANSITION: MORPH DIRECTLY BACK TO BEAT 1 FRAME 0
        # =====================================================================
        rule_pill = make_pill(
            "V = kS + kV·RPM + kP·err   (÷ V_batt)",
            width=7.15,
            height=0.54,
            stroke_color=OPTIMAL_GOLD,
            text_color=OPTIMAL_GOLD,
            font_size=18,
            center=np.array([0.0, -2.56, 0.0]),
        )
        loop = build_hook_start(4)

        def _loop_events(d: float):
            swap_rt = 0.24
            morph_rt = 0.56
            t_swap = 0.05
            t_morph = max(t_swap + swap_rt + 0.14, d - morph_rt - 0.02)
            return [
                (t_swap, [ReplacementTransform(legend_pill, rule_pill)], swap_rt),
                (
                    t_morph,
                    [
                        ReplacementTransform(pbar_4, loop["pbar"]),
                        ReplacementTransform(title_4, loop["hook_title"]),
                        ReplacementTransform(rig_4.root, loop["rig"].root),
                        ReplacementTransform(race_grp, loop["axes_grp"]),
                        ReplacementTransform(rule_pill, loop["telem_pill"]),
                        FadeOut(c_fixed),
                        FadeOut(c_p),
                        FadeOut(c_ff),
                        FadeIn(loop["hook_tag"]),
                    ],
                    morph_rt,
                ),
            ]

        self._run_beat(
            speech_text="That's why feedforward wins when you fire:",
            accent=OPTIMAL_GOLD,
            prev_sub=sub,
            tail_pad=0.0,
            visual_events=_loop_events,
        )
        self._export_srt()