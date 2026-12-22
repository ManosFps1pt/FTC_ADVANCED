from dataclasses import dataclass
import math
import numpy as np


@dataclass
class ShooterConfig:
    g_eff: float = 10.8            # Effective gravity (gravity + Magnus lift) [m/s^2]
    delta_z: float = 1.00          # Hive height minus shooter exit height [m]
    min_entry_deg: float = 25.0    # Minimum downward entry angle [deg]
    max_entry_deg: float = 50.0    # Maximum downward entry angle [deg]
    max_exit_vel: float = 14.5     # Max physical exit speed [m/s]
    k_slip: float = 0.65           # Bench-calibrated wheel-to-ball slip factor
    b_intercept: float = -0.35     # Bench-calibrated velocity offset [m/s]
    wheel_diameter_m: float = 0.096  # 96 mm shooter wheel

    def vel_to_rpm(self, v0: float) -> float:
        wheel_circ = math.pi * self.wheel_diameter_m
        return ((v0 - self.b_intercept) / (self.k_slip * wheel_circ)) * 60.0


@dataclass
class ShotSolution:
    valid: bool
    in_entry_window: bool
    theta_rad: float
    theta_deg: float
    v0: float
    rpm: float
    entry_angle_deg: float
    aim_height: float      # d * tan(theta)
    flight_time: float


def evaluate_stationary_shot(d: float, theta_rad: float, cfg: ShooterConfig) -> ShotSolution:
    """Evaluates trajectory parameters for a given horizontal distance d and hood angle theta."""
    tan_t = math.tan(theta_rad)
    cos_t = math.cos(theta_rad)
    aim_height = d * tan_t

    # Downward landing angle into the Hive (positive = descending)
    tan_entry = tan_t - (2.0 * cfg.delta_z / d)
    entry_deg = math.degrees(math.atan(tan_entry))
    in_window = cfg.min_entry_deg <= entry_deg <= cfg.max_entry_deg

    # Exit velocity required to hit (d, delta_z)
    denom = 2.0 * (cos_t ** 2) * (aim_height - cfg.delta_z)
    if denom <= 1e-6:
        return ShotSolution(
            valid=False,
            in_entry_window=False,
            theta_rad=theta_rad,
            theta_deg=math.degrees(theta_rad),
            v0=float("inf"),
            rpm=float("inf"),
            entry_angle_deg=entry_deg,
            aim_height=aim_height,
            flight_time=float("inf"),
        )

    v0 = math.sqrt((cfg.g_eff * d * d) / denom)
    rpm = cfg.vel_to_rpm(v0)
    flight_time = d / (v0 * cos_t)
    valid = in_window and (v0 <= cfg.max_exit_vel)

    return ShotSolution(
        valid=valid,
        in_entry_window=in_window,
        theta_rad=theta_rad,
        theta_deg=math.degrees(theta_rad),
        v0=v0,
        rpm=rpm,
        entry_angle_deg=entry_deg,
        aim_height=aim_height,
        flight_time=flight_time,
    )


def find_optimal_shot(
    d: float,
    cfg: ShooterConfig,
    min_hood_deg: float = 20.0,
    max_hood_deg: float = 72.0,
    step_deg: float = 0.25,
) -> ShotSolution:
    """Sweeps candidate hood angles to find the minimum-velocity valid shot."""
    best: ShotSolution | None = None
    deg = min_hood_deg
    while deg <= max_hood_deg + 1e-9:
        sol = evaluate_stationary_shot(d, math.radians(deg), cfg)
        if sol.valid and (best is None or sol.v0 < best.v0):
            best = sol
        deg += step_deg

    if best is None:
        return evaluate_stationary_shot(d, math.radians(45.0), cfg)
    return best


def sample_parabola(
    d: float, theta_rad: float, v0: float, g_eff: float, num_points: int = 70
) -> np.ndarray:
    """Returns (N, 2) array of (x, z) coordinates along the trajectory up to x = d."""
    xs = np.linspace(0.0, d, num_points)
    tan_t = math.tan(theta_rad)
    cos_t = math.cos(theta_rad)
    if not math.isfinite(v0) or v0 <= 0.1:
        zs = xs * tan_t
    else:
        zs = xs * tan_t - (g_eff * xs ** 2) / (2.0 * (v0 * cos_t) ** 2)
    return np.column_stack([xs, zs])


def solve_shoot_on_the_move(
    robot_xy: np.ndarray,
    robot_vel_xy: np.ndarray,
    hive_xy: np.ndarray,
    cfg: ShooterConfig,
) -> dict:
    """Computes variable-hood vector subtraction: v_shot = v_req - v_robot."""
    delta = hive_xy - robot_xy
    d = float(np.linalg.norm(delta))
    phi_target = math.atan2(delta[1], delta[0])

    stat = find_optimal_shot(d, cfg)
    v_req_horiz = stat.v0 * math.cos(stat.theta_rad)
    v_req_z = stat.v0 * math.sin(stat.theta_rad)

    v_req_xy = np.array([
        v_req_horiz * math.cos(phi_target),
        v_req_horiz * math.sin(phi_target),
    ])
    v_shot_xy = v_req_xy - robot_vel_xy

    turret_field_rad = math.atan2(v_shot_xy[1], v_shot_xy[0])
    lead_deg = math.degrees((turret_field_rad - phi_target + math.pi) % (2 * math.pi) - math.pi)

    comp_horiz_speed = float(np.linalg.norm(v_shot_xy))
    comp_v0 = math.hypot(comp_horiz_speed, v_req_z)
    comp_hood_rad = math.atan2(v_req_z, comp_horiz_speed)
    comp_rpm = cfg.vel_to_rpm(comp_v0)

    return {
        "distance": d,
        "phi_target": phi_target,
        "v_req_xy": v_req_xy,
        "v_robot_xy": robot_vel_xy,
        "v_shot_xy": v_shot_xy,
        "turret_field_rad": turret_field_rad,
        "lead_deg": lead_deg,
        "comp_v0": comp_v0,
        "comp_hood_deg": math.degrees(comp_hood_rad),
        "comp_rpm": comp_rpm,
        "flight_time": stat.flight_time,
    }