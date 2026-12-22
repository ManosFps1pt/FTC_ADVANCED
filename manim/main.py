import math
import numpy as np
from manim import *
from physics import (
    ShooterConfig,
    evaluate_stationary_shot,
    find_optimal_shot,
    sample_parabola,
    solve_shoot_on_the_move,
)

# 3Blue1Brown-inspired dark engineering palette
BG_COLOR = "#0E1117"
GRID_COLOR = "#1E293B"
ROBOT_BLUE = "#38BDF8"
HIVE_AMBER = "#F59E0B"
VALID_TEAL = "#00F5D4"
OPTIMAL_GOLD = "#FFD166"
INVALID_CORAL = "#FF5A5F"
LASER_SLATE = "#94A3B8"
TEXT_WHITE = "#F8FAFC"


def build_side_robot(hood_angle_rad: float) -> VGroup:
    """Vector side-profile of an FTC robot with an adjustable shooter hood."""
    chassis = RoundedRectangle(
        width=0.95, height=0.28, corner_radius=0.05,
        fill_color="#1E293B", fill_opacity=1.0, stroke_color=ROBOT_BLUE, stroke_width=2.5
    )
    w1 = Circle(radius=0.11, fill_color="#0F172A", fill_opacity=1.0, stroke_color=ROBOT_BLUE, stroke_width=2.5)
    w2 = w1.copy()
    w1.move_to(chassis.get_bottom() + LEFT * 0.30 + UP * 0.03)
    w2.move_to(chassis.get_bottom() + RIGHT * 0.30 + UP * 0.03)

    # Turret base + rotating shooter barrel aligned so muzzle sits at local origin (0, 0)
    turret = RoundedRectangle(
        width=0.38, height=0.20, corner_radius=0.04,
        fill_color="#0F172A", fill_opacity=1.0, stroke_color=ROBOT_BLUE, stroke_width=2
    )
    turret.next_to(chassis, UP, buff=0.0)

    barrel = RoundedRectangle(
        width=0.44, height=0.14, corner_radius=0.03,
        fill_color=ROBOT_BLUE, fill_opacity=0.25, stroke_color=ROBOT_BLUE, stroke_width=2.5
    )
    # Pivot around right tip of barrel (the exit muzzle)
    barrel.move_to(LEFT * 0.22)
    barrel.rotate(hood_angle_rad, about_point=ORIGIN)

    pivot_dot = Dot(ORIGIN, radius=0.045, color=OPTIMAL_GOLD)
    rig = VGroup(chassis, w1, w2, turret)
    rig.move_to(DOWN * 0.22 + LEFT * 0.18)

    return VGroup(rig, barrel, pivot_dot)


def build_hive_target(cfg: ShooterConfig) -> VGroup:
    """Vector side-profile of the tilted BIOBUZZ Hive Cell and valid entry cone."""
    # Tilted U-shaped pocket facing left toward the robot
    pocket = VMobject(stroke_color=HIVE_AMBER, stroke_width=4)
    pocket.set_points_as_corners([
        np.array([-0.24, 0.22, 0.0]),
        np.array([-0.10, -0.22, 0.0]),
        np.array([0.24, -0.14, 0.0]),
        np.array([0.16, 0.28, 0.0]),
    ])
    pole = Line(np.array([0.12, -0.17, 0.0]), np.array([0.12, -1.65, 0.0]), stroke_color="#475569", stroke_width=4)

    # Translucent acceptance cone showing [min_entry_deg, max_entry_deg]
# Translucent acceptance cone showing [min_entry_deg, max_entry_deg]
# Translucent acceptance cone showing [min_entry_deg, max_entry_deg]
    cone = Sector(
        radius=0.85,
        start_angle=math.radians(180 - cfg.max_entry_deg),
        angle=math.radians(cfg.max_entry_deg - cfg.min_entry_deg),
        fill_color=VALID_TEAL,
        fill_opacity=0.16,
        stroke_color=VALID_TEAL,
        stroke_width=1.2,
    )
    label = Text("Hive Cell", font_size=18, color=HIVE_AMBER).next_to(pocket, UP, buff=0.12)
    return VGroup(pole, cone, pocket, label)


class SideTrajectoryScene(Scene):
    """Scene 1: Visualizes d*tan(theta) > delta_z, landing angle cone, and min-RPM sweep."""

    def construct(self):
        self.camera.background_color = BG_COLOR
        cfg = ShooterConfig(g_eff=10.8, delta_z=1.00, min_entry_deg=25.0, max_entry_deg=50.0)
        dist_m = 2.45
        opt_sol = find_optimal_shot(dist_m, cfg)

        # Coordinate axes shifted lower-right so top-left HUD never collides with curves
        axes = Axes(
            x_range=[0, 3.0, 0.5],
            y_range=[-0.4, 2.5, 0.5],
            x_length=8.8,
            y_length=5.3,
            axis_config={"color": "#475569", "stroke_width": 2, "include_tip": False},
        ).to_corner(DR, buff=0.45)

        grid = NumberPlane(
            x_range=[0, 3.0, 0.5],
            y_range=[-0.4, 2.5, 0.5],
            x_length=8.8,
            y_length=5.3,
            background_line_style={"stroke_color": GRID_COLOR, "stroke_width": 1, "stroke_opacity": 0.7},
            axis_config={"stroke_opacity": 0},
        ).move_to(axes.get_center())

        floor_line = Line(
            axes.c2p(-0.35, -0.35), axes.c2p(3.0, -0.35),
            stroke_color="#334155", stroke_width=3
        )

        # Target Hive positioned at (dist_m, delta_z)
        hive_pt = axes.c2p(dist_m, cfg.delta_z)
        hive = build_hive_target(cfg).shift(hive_pt)    
        # Distance & height dimension callouts
        dz_line = DashedLine(axes.c2p(dist_m, 0), hive_pt, color=HIVE_AMBER, stroke_width=2)
        dz_lbl = Text(f"Δz = {cfg.delta_z:.2f} m", font_size=18, color=HIVE_AMBER).next_to(dz_line, RIGHT, buff=0.12)
        d_lbl = Text(f"d = {dist_m:.2f} m", font_size=18, color=LASER_SLATE).move_to(axes.c2p(dist_m * 0.5, -0.22))

        # Title header
        title = Text("FTC Shooter Ballistics: Angle Sweep & Entry Window", font_size=24, weight=BOLD, color=TEXT_WHITE)
        title.to_edge(UP, buff=0.25)

        self.add(grid, floor_line, axes, hive, dz_line, dz_lbl, d_lbl, title)

        # ValueTracker controlling live hood launch angle (degrees)
        theta_tracker = ValueTracker(25.0)

        # Dynamic robot rig rotating its barrel with theta_tracker
        robot_mob = always_redraw(
            lambda: build_side_robot(math.radians(theta_tracker.get_value())).shift(axes.c2p(0, 0))
        )

        # Dynamic straight-line laser pointer: z_aim = d * tan(theta)
        def make_laser_group():
            th = math.radians(theta_tracker.get_value())
            z_aim = min(dist_m * math.tan(th), 2.45)
            p0 = axes.c2p(0, 0)
            p1 = axes.c2p(dist_m, z_aim)
            laser = DashedLine(p0, p1, color=LASER_SLATE, stroke_width=2, dash_length=0.09)
            aim_dot = Dot(p1, radius=0.05, color=LASER_SLATE)

            # Vertical gravity-drop arrow from d*tan(theta) down to delta_z
            if dist_m * math.tan(th) > cfg.delta_z + 0.08:
                drop_arrow = Arrow(
                    p1, hive_pt, buff=0.04, stroke_width=2.5, max_tip_length_to_length_ratio=0.18, color="#64748B"
                )
                drop_lbl = Text("d·tan(θ) - Δz", font_size=15, color="#94A3B8").next_to(drop_arrow, RIGHT, buff=0.08)
                return VGroup(laser, aim_dot, drop_arrow, drop_lbl)
            return VGroup(laser, aim_dot)

        laser_group = always_redraw(make_laser_group)

        # Dynamic parabolic trajectory curve + entry tangent arrow
        def make_trajectory_group():
            th_deg = theta_tracker.get_value()
            th_rad = math.radians(th_deg)
            sol = evaluate_stationary_shot(dist_m, th_rad, cfg)

            is_opt = abs(th_deg - opt_sol.theta_deg) < 0.35
            if is_opt:
                color = OPTIMAL_GOLD
            elif sol.valid:
                color = VALID_TEAL
            else:
                color = INVALID_CORAL

            pts_phys = sample_parabola(dist_m, th_rad, sol.v0, cfg.g_eff, num_points=75)
            # Clip points inside visual canvas bounds
            pts_scene = [axes.c2p(x, np.clip(z, -0.35, 2.45)) for x, z in pts_phys]
            curve = VMobject(stroke_color=color, stroke_width=4.5)
            curve.set_points_as_corners(pts_scene)

            # Tangent velocity arrow at Hive entry
            if len(pts_scene) >= 3 and math.isfinite(sol.v0):
                tangent_dir = pts_scene[-1] - pts_scene[-3]
                norm = np.linalg.norm(tangent_dir)
                if norm > 1e-4:
                    tangent_dir = tangent_dir / norm
                    entry_arrow = Arrow(
                        hive_pt - tangent_dir * 0.42,
                        hive_pt,
                        buff=0.0,
                        color=color,
                        stroke_width=4,
                        max_tip_length_to_length_ratio=0.32,
                    )
                    return VGroup(curve, entry_arrow)
            return VGroup(curve)

        traj_group = always_redraw(make_trajectory_group)

        # Live Telemetry HUD Panel (Top-Left)
        def make_hud():
            th_deg = theta_tracker.get_value()
            sol = evaluate_stationary_shot(dist_m, math.radians(th_deg), cfg)
            is_opt = abs(th_deg - opt_sol.theta_deg) < 0.35

            if is_opt:
                status_text = "OPTIMAL (MIN ENERGY)"
                status_color = OPTIMAL_GOLD
            elif sol.valid:
                status_text = "VALID ENTRY WINDOW"
                status_color = VALID_TEAL
            elif sol.entry_angle_deg < cfg.min_entry_deg:
                status_text = "TOO SHALLOW (FRONT LIP)"
                status_color = INVALID_CORAL
            else:
                status_text = "TOO STEEP (HIGH LOB)"
                status_color = INVALID_CORAL

            v_str = f"{sol.v0:5.2f} m/s" if math.isfinite(sol.v0) else "  ∞ m/s"
            rpm_str = f"{sol.rpm:5.0f} RPM" if math.isfinite(sol.rpm) else "  ∞ RPM"

            lines = VGroup(
                Text(f"Hood Angle θ : {th_deg:5.1f}°", font_size=18, color=TEXT_WHITE),
                Text(f"Entry θ_entry: {sol.entry_angle_deg:5.1f}°", font_size=18, color=status_color),
                Text(f"Exit Speed v₀: {v_str}", font_size=18, color=TEXT_WHITE),
                Text(f"Flywheel     : {rpm_str}", font_size=18, color=ROBOT_BLUE),
                Text(status_text, font_size=17, weight=BOLD, color=status_color),
            ).arrange(DOWN, aligned_edge=LEFT, buff=0.11)

            box = SurroundingRectangle(
                lines, buff=0.18, corner_radius=0.08,
                fill_color="#0F172A", fill_opacity=0.90, stroke_color=status_color, stroke_width=2
            )
            panel = VGroup(box, lines).to_corner(UL, buff=0.35).shift(DOWN * 0.42)
            return panel

        hud = always_redraw(make_hud)

        self.add(laser_group, traj_group, robot_mob, hud)
        self.wait(0.8)

        # 1. Sweep up from shallow invalid angle through valid cone to steep angle
        self.play(theta_tracker.animate.set_value(61.0), run_time=4.5, rate_func=smooth)
        self.wait(0.4)

        # 2. Lock onto the exact minimum-velocity optimal angle
        self.play(theta_tracker.animate.set_value(opt_sol.theta_deg), run_time=1.8, rate_func=smooth)
        self.wait(0.4)

        # 3. Fire an animated Pollen ball along the optimal trajectory into the Hive
        opt_pts = sample_parabola(dist_m, opt_sol.theta_rad, opt_sol.v0, cfg.g_eff, num_points=80)
        ball_path = VMobject()
        ball_path.set_points_as_corners([axes.c2p(x, z) for x, z in opt_pts])

        pollen = Dot(axes.c2p(0, 0), radius=0.085, color=OPTIMAL_GOLD)
        self.add(pollen)
        self.play(MoveAlongPath(pollen, ball_path), run_time=0.85, rate_func=linear)
        self.play(Indicate(hive[2], color=OPTIMAL_GOLD, scale_factor=1.12), FadeOut(pollen), run_time=0.5)
        self.wait(1.0)


class ShootOnTheMoveScene(Scene):
    """Scene 2: Top-down FTC field showing live vector subtraction v_shot = v_req - v_robot."""

    def construct(self):
        self.camera.background_color = BG_COLOR
        cfg = ShooterConfig()

        # Top-down FTC field plane (3.66 m x 3.66 m)
        field_plane = NumberPlane(
            x_range=[0, 3.66, 0.61],
            y_range=[0, 3.66, 0.61],
            x_length=5.6,
            y_length=5.6,
            background_line_style={"stroke_color": GRID_COLOR, "stroke_width": 1.2},
            axis_config={"stroke_opacity": 0},
        ).to_edge(RIGHT, buff=0.65).shift(DOWN * 0.15)

        field_border = Square(side_length=5.6, stroke_color="#475569", stroke_width=3).move_to(field_plane)
        title = Text("Shoot-on-the-Move: Live Vector Subtraction", font_size=24, weight=BOLD, color=TEXT_WHITE)
        title.to_edge(UP, buff=0.25)

        # Hive target near right-center wall
        hive_field = np.array([3.35, 1.83])
        hive_pos_scene = field_plane.c2p(*hive_field)
        hive_top = VGroup(
            RoundedRectangle(
                width=0.36, height=0.65, corner_radius=0.06,
                fill_color=HIVE_AMBER, fill_opacity=0.28, stroke_color=HIVE_AMBER, stroke_width=3
            ),
            Text("Hive", font_size=16, color=HIVE_AMBER),
        )
        hive_top[0].move_to(hive_pos_scene)
        hive_top[1].next_to(hive_top[0], UP, buff=0.08)

        # Legend on left side
        legend_items = VGroup(
            Text("v_req   : Stationary target vector", font_size=17, color=ROBOT_BLUE),
            Text("v_robot : Chassis velocity vector", font_size=17, color=INVALID_CORAL),
            Text("v_shot  : Compensated turret aim", font_size=17, color=OPTIMAL_GOLD),
        ).arrange(DOWN, aligned_edge=LEFT, buff=0.12)
        legend_box = SurroundingRectangle(
            legend_items, buff=0.16, corner_radius=0.08,
            fill_color="#0F172A", fill_opacity=0.9, stroke_color="#334155", stroke_width=1.5
        )
        legend = VGroup(legend_box, legend_items).to_corner(DL, buff=0.40)

        self.add(field_plane, field_border, hive_top, title, legend)

        # Smooth driving path u in [0, 1]
        u_tracker = ValueTracker(0.0)

        def robot_state(u: float):
            # Robot drives diagonally across the field while strafing
            x = 0.85 + 0.95 * math.sin(math.pi * u)
            y = 0.55 + 2.55 * u
            pos = np.array([x, y])

            # Analytical derivative d(pos)/dt for smooth velocity vector (m/s)
            speed_scale = 0.65
            vx = (0.95 * math.pi * math.cos(math.pi * u)) * speed_scale
            vy = 2.55 * speed_scale
            vel = np.array([vx, vy])
            return pos, vel

        # Draw faint dashed path preview
        path_pts = [field_plane.c2p(*robot_state(u)[0]) for u in np.linspace(0, 1, 60)]
        path_preview = DashedVMobject(VMobject(stroke_color="#334155", stroke_width=2).set_points_as_corners(path_pts), num_dashes=35)
        self.add(path_preview)

        VEC_SCALE = 0.22  # Visual scale factor from m/s to scene units

        def make_sotm_rig():
            u = u_tracker.get_value()
            pos, vel = robot_state(u)
            sol = solve_shoot_on_the_move(pos, vel, hive_field, cfg)
            r_scene = field_plane.c2p(*pos)

            # Top-down square chassis + rotating turret barrel
            chassis = RoundedRectangle(
                width=0.56, height=0.56, corner_radius=0.07,
                fill_color="#1E293B", fill_opacity=0.95, stroke_color=ROBOT_BLUE, stroke_width=2.5
            ).move_to(r_scene)

            barrel = Line(
                r_scene,
                r_scene + np.array([math.cos(sol["turret_field_rad"]), math.sin(sol["turret_field_rad"]), 0.0]) * 0.42,
                color=OPTIMAL_GOLD,
                stroke_width=6,
            )
            turret_hub = Dot(r_scene, radius=0.07, color=OPTIMAL_GOLD)

            # Vector endpoints in scene space
            v_req_end = r_scene + np.array([sol["v_req_xy"][0], sol["v_req_xy"][1], 0.0]) * VEC_SCALE
            v_rob_end = r_scene + np.array([sol["v_robot_xy"][0], sol["v_robot_xy"][1], 0.0]) * VEC_SCALE
            v_shot_end = r_scene + np.array([sol["v_shot_xy"][0], sol["v_shot_xy"][1], 0.0]) * VEC_SCALE

            arr_req = Arrow(r_scene, v_req_end, buff=0, color=ROBOT_BLUE, stroke_width=3.5, max_tip_length_to_length_ratio=0.18)
            arr_rob = Arrow(r_scene, v_rob_end, buff=0, color=INVALID_CORAL, stroke_width=3.5, max_tip_length_to_length_ratio=0.25)
            arr_shot = Arrow(r_scene, v_shot_end, buff=0, color=OPTIMAL_GOLD, stroke_width=4.5, max_tip_length_to_length_ratio=0.18)

            # Dashed subtraction leg (-v_robot) completing the vector triangle
            sub_leg = DashedLine(v_req_end, v_shot_end, color=INVALID_CORAL, stroke_width=2, dash_length=0.07)

            return VGroup(chassis, barrel, turret_hub, sub_leg, arr_req, arr_rob, arr_shot)

        def make_sotm_hud():
            u = u_tracker.get_value()
            pos, vel = robot_state(u)
            sol = solve_shoot_on_the_move(pos, vel, hive_field, cfg)
            spd = float(np.linalg.norm(vel))

            lines = VGroup(
                Text(f"Range to Hive : {sol['distance']:4.2f} m", font_size=18, color=TEXT_WHITE),
                Text(f"Robot Speed   : {spd:4.2f} m/s", font_size=18, color=INVALID_CORAL),
                Text(f"Turret Lead   : {sol['lead_deg']:+5.1f}°", font_size=18, color=OPTIMAL_GOLD),
                Text(f"Comp. Hood θ  : {sol['comp_hood_deg']:4.1f}°", font_size=18, color=TEXT_WHITE),
                Text(f"Comp. Speed v₀: {sol['comp_v0']:4.2f} m/s", font_size=18, color=VALID_TEAL),
                Text(f"Target RPM    : {sol['comp_rpm']:4.0f} RPM", font_size=18, color=ROBOT_BLUE),
            ).arrange(DOWN, aligned_edge=LEFT, buff=0.11)

            box = SurroundingRectangle(
                lines, buff=0.18, corner_radius=0.08,
                fill_color="#0F172A", fill_opacity=0.92, stroke_color=OPTIMAL_GOLD, stroke_width=2
            )
            return VGroup(box, lines).to_corner(UL, buff=0.40).shift(DOWN * 0.45)

        sotm_rig = always_redraw(make_sotm_rig)
        sotm_hud = always_redraw(make_sotm_hud)

        self.add(sotm_rig, sotm_hud)
        self.wait(0.6)

        # Drive smoothly across the field while turret auto-leads the Hive
        self.play(u_tracker.animate.set_value(1.0), run_time=6.0, rate_func=smooth)
        self.wait(1.0)