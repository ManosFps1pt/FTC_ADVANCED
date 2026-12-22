import math
import numpy as np
from manim import *
from physics import ShooterConfig, solve_shoot_on_the_move

# Consistent dark engineering palette (matches main.py)
BG_COLOR = "#0E1117"
GRID_COLOR = "#1E293B"
ROBOT_BLUE = "#38BDF8"      # Chassis drift velocity v_r
WHIP_PURPLE = "#C084FC"     # Rotational whip (omega_r x r)
OPTIMAL_GOLD = "#FFD166"    # True turret velocity v_t / aim solution
VALID_TEAL = "#00F5D4"      # Offset arm r = (r_x, r_y)
HIVE_AMBER = "#F59E0B"      # Hive target / latency lead tau
INVALID_CORAL = "#FF5A5F"   # Drift error / stale position warning
LASER_SLATE = "#94A3B8"
TEXT_WHITE = "#F8FAFC"


def turret_kinematics(
    x_r: float,
    y_r: float,
    theta_r: float,
    v_rx: float,
    v_ry: float,
    omega_r: float,
    x_off: float,
    y_off: float,
) -> dict:
    """Computes field-frame turret offset, position, whip velocity, and total velocity."""
    c, s = math.cos(theta_r), math.sin(theta_r)
    r_x = x_off * c - y_off * s
    r_y = x_off * s + y_off * c

    t_x = x_r + r_x
    t_y = y_r + r_y

    # Time derivative of (r_x, r_y): 2D cross product omega_r x r
    v_whip_x = -omega_r * r_y
    v_whip_y = omega_r * r_x

    v_tx = v_rx + v_whip_x
    v_ty = v_ry + v_whip_y

    return {
        "r": np.array([r_x, r_y]),
        "t": np.array([t_x, t_y]),
        "v_r": np.array([v_rx, v_ry]),
        "v_whip": np.array([v_whip_x, v_whip_y]),
        "v_t": np.array([v_tx, v_ty]),
    }


def safe_arrow(
    start: np.ndarray,
    end: np.ndarray,
    color: str,
    stroke_width: float = 4.0,
    tip_length: float = 0.20,
    min_len: float = 0.05,
) -> Mobject:
    """Creates an Arrow only if its length exceeds min_len (prevents Manim tip artifacts)."""
    vec = end - start
    if np.linalg.norm(vec) < min_len:
        return VGroup()
    return Arrow(
        start,
        end,
        buff=0.0,
        color=color,
        stroke_width=stroke_width,
        tip_length=tip_length,
        max_tip_length_to_length_ratio=0.35,
    )


def build_topdown_robot(
    center_sc: np.ndarray,
    theta_r: float,
    x_off_m: float,
    y_off_m: float,
    u_per_m: float,
    side_m: float = 0.46,
    stroke_color: str = ROBOT_BLUE,
    fill_opacity: float = 0.85,
    dashed: bool = False,
    show_local_axes: bool = True,
) -> VGroup:
    """Builds a properly scaled top-down FTC chassis centered at center_sc."""
    side_sc = side_m * u_per_m
    chassis = RoundedRectangle(
        width=side_sc,
        height=side_sc,
        corner_radius=0.09 * side_sc,
        fill_color="#1E293B",
        fill_opacity=fill_opacity,
        stroke_color=stroke_color,
        stroke_width=2.5,
    )
    if dashed:
        chassis = DashedVMobject(chassis, num_dashes=28)

    parts = [chassis]

    # Four omni/mecanum corner wheels
    w_len = 0.26 * side_sc
    w_thick = 0.10 * side_sc
    for sx in (-0.31, 0.31):
        for sy in (-0.43, 0.43):
            wheel = RoundedRectangle(
                width=w_len,
                height=w_thick,
                corner_radius=0.02 * side_sc,
                fill_color="#0F172A",
                fill_opacity=fill_opacity,
                stroke_color=stroke_color,
                stroke_width=1.5,
            ).move_to(np.array([sx * side_sc, sy * side_sc, 0.0]))
            parts.append(wheel)

    # Front bumper chevron pointing along local +X
    front_x = 0.48 * side_sc
    chevron = VMobject(stroke_color=stroke_color, stroke_width=3.0)
    chevron.set_points_as_corners([
        np.array([front_x - 0.10 * side_sc, 0.10 * side_sc, 0.0]),
        np.array([front_x, 0.0, 0.0]),
        np.array([front_x - 0.10 * side_sc, -0.10 * side_sc, 0.0]),
    ])
    parts.append(chevron)

    # Subtle local +X (forward) and +Y (left) guide lines
    if show_local_axes:
        ax_len = 0.36 * side_sc
        fwd = DashedLine(ORIGIN, RIGHT * ax_len, color="#475569", stroke_width=1.5, dash_length=0.06)
        lft = DashedLine(ORIGIN, UP * ax_len, color="#475569", stroke_width=1.5, dash_length=0.06)
        parts.extend([fwd, lft])

    # Turret ring at robot-local (x_off, y_off)
    t_local = np.array([x_off_m * u_per_m, y_off_m * u_per_m, 0.0])
    ring = Circle(
        radius=0.14 * side_sc,
        fill_color="#0F172A",
        fill_opacity=fill_opacity,
        stroke_color=OPTIMAL_GOLD,
        stroke_width=2.0,
    ).move_to(t_local)
    parts.append(ring)

    rig = VGroup(*parts)
    rig.rotate(theta_r, about_point=ORIGIN)
    rig.shift(center_sc)
    return rig


def make_equation_card(step_title: str, eq_lines: list[str], accent: str) -> VGroup:
    """Builds a crisp top-left equation card anchored at a fixed position."""
    header = Text(step_title, font_size=17, weight=BOLD, color=accent)
    body = VGroup(*[Text(line, font_size=16, color=TEXT_WHITE) for line in eq_lines])
    body.arrange(DOWN, aligned_edge=LEFT, buff=0.09)
    content = VGroup(header, body).arrange(DOWN, aligned_edge=LEFT, buff=0.12)
    box = SurroundingRectangle(
        content,
        buff=0.16,
        corner_radius=0.08,
        fill_color="#0F172A",
        fill_opacity=0.92,
        stroke_color=accent,
        stroke_width=1.8,
    )
    card = VGroup(box, content)
    # Match fixed inner width so transitions stay visually stable
    return card.move_to(np.array([-6.65, 2.75, 0.0]), aligned_edge=UL)


def make_right_angle_mark(pivot: np.ndarray, u_r: np.ndarray, u_w: np.ndarray, size: float = 0.14) -> VMobject:
    """Draws a tiny perpendicularity corner between offset r and whip velocity."""
    p1 = pivot - u_r * size
    p2 = p1 + u_w * size
    p3 = pivot + u_w * size
    mark = VMobject(stroke_color=WHIP_PURPLE, stroke_width=1.8)
    mark.set_points_as_corners([p1, p2, p3])
    return mark


def make_spin_badge(center_sc: np.ndarray, radius: float, omega_r: float) -> VGroup:
    """Draws a curved rotational velocity indicator around the robot center."""
    if abs(omega_r) < 0.05:
        return VGroup()
    sweep = math.radians(78) * (1.0 if omega_r > 0 else -1.0)
    start = math.radians(32)
    arc = Arc(
        radius=radius,
        start_angle=start,
        angle=sweep,
        arc_center=center_sc,
        stroke_color=WHIP_PURPLE,
        stroke_width=3.0,
    )
    end_ang = start + sweep
    tip_pt = center_sc + np.array([math.cos(end_ang), math.sin(end_ang), 0.0]) * radius
    tang = np.array([-math.sin(end_ang), math.cos(end_ang), 0.0]) * (1.0 if omega_r > 0 else -1.0)
    norm_r = np.array([math.cos(end_ang), math.sin(end_ang), 0.0])
    head = VMobject(stroke_color=WHIP_PURPLE, stroke_width=3.0)
    head.set_points_as_corners([
        tip_pt - tang * 0.12 + norm_r * 0.07,
        tip_pt,
        tip_pt - tang * 0.12 - norm_r * 0.07,
    ])
    lbl = Text(f"ω_r = {omega_r:+.1f} rad/s", font_size=14, color=WHIP_PURPLE)
    lbl.move_to(center_sc + UP * (radius + 0.22))
    return VGroup(arc, head, lbl)


class TurretKinematicsScene(Scene):
    """Scene 1: Offset rotation, pure-spin whip sanity check, and combined moving kinematics."""

    def construct(self):
        self.camera.background_color = BG_COLOR

        # Robot offset: 0.20 m behind center of rotation (matches sanity check)
        X_OFF, Y_OFF = -0.20, 0.00
        U_PER_M = 3.4  # Exact 1:1 scale -> 1 meter = 3.4 scene units
        VEL_SCALE = 0.45  # Drawn meters per (m/s) of velocity

        plane = NumberPlane(
            x_range=[-1.0, 1.2, 0.25],
            y_range=[-0.85, 0.85, 0.25],
            x_length=2.2 * U_PER_M,
            y_length=1.7 * U_PER_M,
            background_line_style={"stroke_color": GRID_COLOR, "stroke_width": 1.1, "stroke_opacity": 0.75},
            axis_config={"stroke_color": "#334155", "stroke_width": 1.8},
        ).move_to(np.array([2.85, -0.25, 0.0]))

        border = SurroundingRectangle(plane, buff=0.0, stroke_color="#475569", stroke_width=2.0)
        x_lbl = Text("Field +X", font_size=14, color=LASER_SLATE).next_to(plane.get_right(), LEFT, buff=0.12).shift(DOWN * 0.22)
        y_lbl = Text("Field +Y", font_size=14, color=LASER_SLATE).next_to(plane.get_top(), DOWN, buff=0.12).shift(RIGHT * 0.45)

        title = Text("Moving Turret Kinematics: Offset + Spin + Drift", font_size=24, weight=BOLD, color=TEXT_WHITE)
        title.to_edge(UP, buff=0.22)

        # Static legend card (bottom-left)
        legend_items = VGroup(
            Text("—  r = (r_x, r_y) : Offset arm", font_size=15, color=VALID_TEAL),
            Text("→  v_r            : Chassis drift", font_size=15, color=ROBOT_BLUE),
            Text("→  ω_r × r        : Rotational whip", font_size=15, color=WHIP_PURPLE),
            Text("→  v_t            : Total turret vel.", font_size=15, color=OPTIMAL_GOLD),
        ).arrange(DOWN, aligned_edge=LEFT, buff=0.09)
        legend_box = SurroundingRectangle(
            legend_items,
            buff=0.15,
            corner_radius=0.08,
            fill_color="#0F172A",
            fill_opacity=0.92,
            stroke_color="#334155",
            stroke_width=1.5,
        )
        legend = VGroup(legend_box, legend_items).move_to(np.array([-6.65, -3.45, 0.0]), aligned_edge=DL)

        self.add(plane, border, x_lbl, y_lbl, title, legend)

        # Trackers driving the whole scene from one source of truth
        xr = ValueTracker(0.0)
        yr = ValueTracker(0.0)
        th = ValueTracker(0.0)
        vrx = ValueTracker(0.0)
        vry = ValueTracker(0.0)
        omega = ValueTracker(0.0)
        show_proj = ValueTracker(1.0)    # Show dashed (r_x, r_y) triangle
        show_circle = ValueTracker(0.0)  # Show merry-go-round path circle
        show_tip2tail = ValueTracker(0.0)  # Show v_r + whip tip-to-tail at turret

        def get_kin():
            return turret_kinematics(
                xr.get_value(), yr.get_value(), th.get_value(),
                vrx.get_value(), vry.get_value(), omega.get_value(),
                X_OFF, Y_OFF,
            )

        def draw_rig():
            k = get_kin()
            c_sc = plane.c2p(xr.get_value(), yr.get_value())
            t_sc = plane.c2p(*k["t"])
            r_sc = t_sc - c_sc

            group = VGroup()

            # Optional merry-go-round circle showing turret path around center
            if show_circle.get_value() > 0.5:
                circ = DashedVMobject(
                    Circle(
                        radius=abs(math.hypot(X_OFF, Y_OFF)) * U_PER_M,
                        arc_center=c_sc,
                        stroke_color=WHIP_PURPLE,
                        stroke_width=1.8,
                        stroke_opacity=0.65,
                    ),
                    num_dashes=28,
                )
                group.add(circ)

            # Robot chassis
            rig = build_topdown_robot(c_sc, th.get_value(), X_OFF, Y_OFF, U_PER_M)
            group.add(rig)

            # Heading arc at center when rotated
            heading = th.get_value()
            if abs(heading) > 0.06 and show_proj.get_value() > 0.5:
                h_arc = Arc(radius=0.45, start_angle=0.0, angle=heading, arc_center=c_sc, color=ROBOT_BLUE, stroke_width=2.0)
                group.add(h_arc)

            # Dashed (r_x, r_y) projection legs
            if show_proj.get_value() > 0.5:
                corner_pt = plane.c2p(k["t"][0], yr.get_value())
                if abs(k["r"][0]) > 0.015:
                    group.add(DashedLine(c_sc, corner_pt, color=VALID_TEAL, stroke_width=1.8, dash_length=0.06))
                if abs(k["r"][1]) > 0.015:
                    group.add(DashedLine(corner_pt, t_sc, color=VALID_TEAL, stroke_width=1.8, dash_length=0.06))

            # Offset vector r from robot center O to turret pivot T
            r_arm = Line(c_sc, t_sc, stroke_color=VALID_TEAL, stroke_width=3.8)
            o_dot = Dot(c_sc, radius=0.06, color=ROBOT_BLUE)
            t_dot = Dot(t_sc, radius=0.07, color=OPTIMAL_GOLD)
            o_lbl = Text("O", font_size=14, color=ROBOT_BLUE).next_to(o_dot, UR, buff=0.05)
            t_lbl = Text("T", font_size=14, color=OPTIMAL_GOLD).next_to(t_dot, UL, buff=0.05)
            group.add(r_arm, o_dot, t_dot, o_lbl, t_lbl)

            # Spin badge
            group.add(make_spin_badge(c_sc, 0.56, omega.get_value()))

            # Velocity vectors
            v_r = k["v_r"]
            v_w = k["v_whip"]
            v_t = k["v_t"]
            v_r_sc = np.array([v_r[0], v_r[1], 0.0]) * (VEL_SCALE * U_PER_M)
            v_w_sc = np.array([v_w[0], v_w[1], 0.0]) * (VEL_SCALE * U_PER_M)
            v_t_sc = np.array([v_t[0], v_t[1], 0.0]) * (VEL_SCALE * U_PER_M)

            # Chassis drift arrow at center O
            if np.linalg.norm(v_r_sc) > 0.05:
                group.add(safe_arrow(c_sc, c_sc + v_r_sc, ROBOT_BLUE, stroke_width=3.5))

            if show_tip2tail.get_value() > 0.5 and np.linalg.norm(v_r_sc) > 0.05:
                # Tip-to-tail at turret T: v_r (blue) + whip (purple) = v_t (gold)
                mid_pt = t_sc + v_r_sc
                group.add(safe_arrow(t_sc, mid_pt, ROBOT_BLUE, stroke_width=3.0))
                group.add(safe_arrow(mid_pt, mid_pt + v_w_sc, WHIP_PURPLE, stroke_width=3.5))
                group.add(safe_arrow(t_sc, t_sc + v_t_sc, OPTIMAL_GOLD, stroke_width=4.6))
                # Faint whip anchored at T too so 90 deg perp is visible
                if np.linalg.norm(v_w_sc) > 0.05 and np.linalg.norm(r_sc) > 0.05:
                    group.add(DashedLine(t_sc, t_sc + v_w_sc, color=WHIP_PURPLE, stroke_width=1.6, dash_length=0.06))
                    group.add(make_right_angle_mark(t_sc, r_sc / np.linalg.norm(r_sc), v_w_sc / np.linalg.norm(v_w_sc)))
            else:
                # Pure spin mode: whip anchored directly at turret T
                if np.linalg.norm(v_w_sc) > 0.05:
                    group.add(safe_arrow(t_sc, t_sc + v_w_sc, WHIP_PURPLE, stroke_width=4.5))
                    if np.linalg.norm(r_sc) > 0.05:
                        group.add(make_right_angle_mark(t_sc, r_sc / np.linalg.norm(r_sc), v_w_sc / np.linalg.norm(v_w_sc)))

            return group

        def draw_hud():
            k = get_kin()
            th_deg = math.degrees(th.get_value())
            v_t_mag = float(np.linalg.norm(k["v_t"]))
            lines = VGroup(
                Text(f"Heading θ_r : {th_deg:+6.1f}°", font_size=15, color=TEXT_WHITE),
                Text(f"r (field)   : ({k['r'][0]:+.2f}, {k['r'][1]:+.2f}) m", font_size=15, color=VALID_TEAL),
                Text(f"v_r (drift) : ({k['v_r'][0]:+.2f}, {k['v_r'][1]:+.2f}) m/s", font_size=15, color=ROBOT_BLUE),
                Text(f"ω_r × r     : ({k['v_whip'][0]:+.2f}, {k['v_whip'][1]:+.2f}) m/s", font_size=15, color=WHIP_PURPLE),
                Text(f"v_t (total) : ({k['v_t'][0]:+.2f}, {k['v_t'][1]:+.2f}) m/s", font_size=15, color=OPTIMAL_GOLD),
                Text(f"|v_t| speed :  {v_t_mag:4.2f} m/s", font_size=15, weight=BOLD, color=OPTIMAL_GOLD),
            ).arrange(DOWN, aligned_edge=LEFT, buff=0.09)
            box = SurroundingRectangle(
                lines,
                buff=0.16,
                corner_radius=0.08,
                fill_color="#0F172A",
                fill_opacity=0.92,
                stroke_color="#334155",
                stroke_width=1.6,
            )
            return VGroup(box, lines).move_to(np.array([-6.65, 0.55, 0.0]), aligned_edge=UL)

        rig_mob = always_redraw(draw_rig)
        hud_mob = always_redraw(draw_hud)

        # ---- BEAT 1: Offset position rotates with heading theta_r ----
        eq_card = make_equation_card(
            "Step 1 · Turret Field Position",
            [
                "r_x = x_off·cos(θ_r) − y_off·sin(θ_r)",
                "r_y = x_off·sin(θ_r) + y_off·cos(θ_r)",
                "T   = (x_r + r_x,  y_r + r_y)",
            ],
            VALID_TEAL,
        )
        self.add(rig_mob, hud_mob, eq_card)
        self.wait(0.6)

        self.play(th.animate.set_value(math.radians(55.0)), run_time=2.4, rate_func=smooth)
        self.wait(0.5)
        self.play(th.animate.set_value(math.radians(-35.0)), run_time=2.0, rate_func=smooth)

        # ---- BEAT 2: Pure spin sanity check (CCW omega_r = +3.0 rad/s through 0 deg) ----
        eq_card_2 = make_equation_card(
            "Step 2 · Spin Whip (d/dt of r)",
            [
                "v_whip = (−ω_r·r_y,  +ω_r·r_x)",
                "At θ_r=0°, x_off=−0.20, ω_r=+3.0:",
                "v_t = (0.00, −0.60) m/s  (downward)",
            ],
            WHIP_PURPLE,
        )
        show_proj.set_value(0.0)
        show_circle.set_value(1.0)
        omega.set_value(3.0)
        self.play(Transform(eq_card, eq_card_2), run_time=0.45)

        # Rotate strictly CCW (-35° -> 0°) so rotation direction matches +omega_r
        self.play(th.animate.set_value(0.0), run_time=2.2, rate_func=linear)
        self.wait(0.3)

        # Annotate 0.5 s flight miss = 0.60 * 0.5 = 0.30 m
        p_top = plane.c2p(-0.56, 0.0)
        p_bot = plane.c2p(-0.56, -0.60 * VEL_SCALE)
        miss_brace = VGroup(
            DashedLine(plane.c2p(-0.20, 0.0), p_top, color=INVALID_CORAL, stroke_width=1.6, dash_length=0.06),
            DashedLine(plane.c2p(-0.20, -0.60 * VEL_SCALE), p_bot, color=INVALID_CORAL, stroke_width=1.6, dash_length=0.06),
            Arrow(p_top, p_bot, buff=0.0, color=INVALID_CORAL, stroke_width=3.2, tip_length=0.14),
            Text("0.5 s flight\ndrift = 30 cm", font_size=14, weight=BOLD, color=INVALID_CORAL).next_to(
                (p_top + p_bot) * 0.5, LEFT, buff=0.10
            ),
        )
        self.play(FadeIn(miss_brace), run_time=0.6)
        self.wait(1.8)
        self.play(FadeOut(miss_brace), run_time=0.4)

        # ---- BEAT 3: Combine drift + spin live (v_t = v_r + omega_r x r) ----
        eq_card_3 = make_equation_card(
            "Step 3 · Total Turret Velocity",
            [
                "v_tx = v_rx − ω_r·r_y",
                "v_ty = v_ry + ω_r·r_x",
                "v_t  = v_r  +  (ω_r × r)",
            ],
            OPTIMAL_GOLD,
        )
        show_circle.set_value(0.0)
        show_tip2tail.set_value(1.0)
        self.play(
            Transform(eq_card, eq_card_3),
            xr.animate.set_value(-0.28),
            yr.animate.set_value(-0.18),
            vrx.animate.set_value(0.58),
            vry.animate.set_value(0.32),
            run_time=1.0,
            rate_func=smooth,
        )
        self.wait(0.6)

        # Physically exact motion: dx/dt = v_r, d(theta)/dt = omega_r over t_sim in [0, 0.80 s]
        t_sim = ValueTracker(0.0)
        path_preview = DashedLine(
            plane.c2p(-0.28, -0.18),
            plane.c2p(-0.28 + 0.58 * 0.80, -0.18 + 0.32 * 0.80),
            color="#475569",
            stroke_width=2.0,
            dash_length=0.07,
        )
        self.add(path_preview)

        def sync_motion(mob):
            ts = t_sim.get_value()
            xr.set_value(-0.28 + 0.58 * ts)
            yr.set_value(-0.18 + 0.32 * ts)
            th.set_value(3.0 * ts)

        sync_dummy = VMobject()
        sync_dummy.add_updater(sync_motion)
        self.add(sync_dummy)

        self.play(t_sim.animate.set_value(0.80), run_time=5.0, rate_func=linear)
        sync_dummy.clear_updaters()
        self.remove(sync_dummy)
        self.wait(1.4)


class LatencyLeadScene(Scene):
    """Scene 2: Predicts robot center pose at t + tau before applying offset, using physics.py."""

    def construct(self):
        self.camera.background_color = BG_COLOR
        cfg = ShooterConfig()

        X_OFF, Y_OFF = -0.20, 0.00
        U_PER_M = 2.2
        VEC_SCALE = 0.22

        # Initial robot pose & velocities at trigger time t = 0
        x0, y0, th0 = 0.85, 0.65, math.radians(10.0)
        vrx, vry, omega_r = 1.10, 0.90, 3.5  # m/s, rad/s
        hive_xy = np.array([2.85, 1.35])

        plane = NumberPlane(
            x_range=[0.0, 3.2, 0.5],
            y_range=[-0.2, 2.4, 0.5],
            x_length=3.2 * U_PER_M,
            y_length=2.6 * U_PER_M,
            background_line_style={"stroke_color": GRID_COLOR, "stroke_width": 1.1, "stroke_opacity": 0.75},
            axis_config={"stroke_color": "#334155", "stroke_width": 1.6},
        ).move_to(np.array([3.10, -0.25, 0.0]))
        border = SurroundingRectangle(plane, buff=0.0, stroke_color="#475569", stroke_width=2.0)

        hive_sc = plane.c2p(*hive_xy)
        hive = VGroup(
            RoundedRectangle(
                width=0.34, height=0.62, corner_radius=0.06,
                fill_color=HIVE_AMBER, fill_opacity=0.28, stroke_color=HIVE_AMBER, stroke_width=3.0
            ).move_to(hive_sc),
            Text("Hive", font_size=16, color=HIVE_AMBER).next_to(hive_sc, UP, buff=0.38),
        )

        title = Text("Feed Latency Lead (τ): Predict Center First, Then Turret", font_size=23, weight=BOLD, color=TEXT_WHITE)
        title.to_edge(UP, buff=0.22)

        eq_card = make_equation_card(
            "Predict Robot Center at t + τ",
            [
                "x_pred = x_r + v_rx·τ",
                "y_pred = y_r + v_ry·τ",
                "θ_pred = θ_r + ω_r·τ  →  recompute T",
            ],
            HIVE_AMBER,
        )

        legend_items = VGroup(
            Text("Solid Blue  : Pose at trigger (t = 0)", font_size=15, color=ROBOT_BLUE),
            Text("Dashed Gold : Predicted pose (t = τ)", font_size=15, color=OPTIMAL_GOLD),
            Text("Gold Arrow  : physics.py v_shot", font_size=15, color=OPTIMAL_GOLD),
            Text("Coral Line  : Stale t = 0 aim line", font_size=15, color=INVALID_CORAL),
        ).arrange(DOWN, aligned_edge=LEFT, buff=0.09)
        legend_box = SurroundingRectangle(
            legend_items, buff=0.15, corner_radius=0.08,
            fill_color="#0F172A", fill_opacity=0.92, stroke_color="#334155", stroke_width=1.5
        )
        legend = VGroup(legend_box, legend_items).move_to(np.array([-6.65, -3.45, 0.0]), aligned_edge=DL)

        self.add(plane, border, hive, title, eq_card, legend)

        # Static robot at trigger time t = 0
        k_now = turret_kinematics(x0, y0, th0, vrx, vry, omega_r, X_OFF, Y_OFF)
        robot_now = build_topdown_robot(
            plane.c2p(x0, y0), th0, X_OFF, Y_OFF, U_PER_M, stroke_color=ROBOT_BLUE, fill_opacity=0.55
        )
        stale_line = DashedLine(plane.c2p(*k_now["t"]), hive_sc, color=INVALID_CORAL, stroke_width=2.0, dash_length=0.08)
        self.add(robot_now, stale_line)

        tau_tracker = ValueTracker(0.0)

        def draw_predicted():
            tau = tau_tracker.get_value()
            xp = x0 + vrx * tau
            yp = y0 + vry * tau
            thp = th0 + omega_r * tau

            kp = turret_kinematics(xp, yp, thp, vrx, vry, omega_r, X_OFF, Y_OFF)
            sotm = solve_shoot_on_the_move(kp["t"], kp["v_t"], hive_xy, cfg)

            c_pred_sc = plane.c2p(xp, yp)
            t_pred_sc = plane.c2p(*kp["t"])

            ghost = build_topdown_robot(
                c_pred_sc, thp, X_OFF, Y_OFF, U_PER_M,
                stroke_color=OPTIMAL_GOLD, fill_opacity=0.18, dashed=True, show_local_axes=False
            )
            center_shift = Arrow(plane.c2p(x0, y0), c_pred_sc, buff=0, color=HIVE_AMBER, stroke_width=2.5, tip_length=0.14) if tau > 0.02 else VGroup()
            t_dot = Dot(t_pred_sc, radius=0.075, color=OPTIMAL_GOLD)

            v_shot_end = t_pred_sc + np.array([sotm["v_shot_xy"][0], sotm["v_shot_xy"][1], 0.0]) * (VEC_SCALE * U_PER_M)
            v_shot_arr = safe_arrow(t_pred_sc, v_shot_end, OPTIMAL_GOLD, stroke_width=4.2, tip_length=0.18)

            v_t_end = v_shot_end + np.array([kp["v_t"][0], kp["v_t"][1], 0.0]) * (VEC_SCALE * U_PER_M)
            v_t_leg = DashedLine(v_shot_end, v_t_end, color=WHIP_PURPLE, stroke_width=2.0, dash_length=0.06)

            return VGroup(ghost, center_shift, t_dot, v_t_leg, v_shot_arr)

        def draw_lead_hud():
            tau = tau_tracker.get_value()
            xp = x0 + vrx * tau
            yp = y0 + vry * tau
            thp = th0 + omega_r * tau
            kp = turret_kinematics(xp, yp, thp, vrx, vry, omega_r, X_OFF, Y_OFF)
            sotm = solve_shoot_on_the_move(kp["t"], kp["v_t"], hive_xy, cfg)
            shift_cm = float(np.linalg.norm(kp["t"] - k_now["t"])) * 100.0

            lines = VGroup(
                Text(f"Feed Delay τ  : {tau * 1000:5.0f} ms", font_size=15, color=HIVE_AMBER),
                Text(f"Turret Shift  : {shift_cm:5.1f} cm", font_size=15, color=INVALID_CORAL),
                Text(f"Pred. Range d : {sotm['distance']:5.2f} m", font_size=15, color=TEXT_WHITE),
                Text(f"Turret Lead   : {sotm['lead_deg']:+5.1f}°", font_size=15, color=OPTIMAL_GOLD),
                Text(f"Target RPM    : {sotm['comp_rpm']:5.0f} RPM", font_size=15, color=ROBOT_BLUE),
            ).arrange(DOWN, aligned_edge=LEFT, buff=0.09)
            box = SurroundingRectangle(
                lines, buff=0.16, corner_radius=0.08,
                fill_color="#0F172A", fill_opacity=0.92, stroke_color=HIVE_AMBER, stroke_width=1.6
            )
            return VGroup(box, lines).move_to(np.array([-6.65, 0.55, 0.0]), aligned_edge=UL)

        pred_mob = always_redraw(draw_predicted)
        hud_mob = always_redraw(draw_lead_hud)
        self.add(pred_mob, hud_mob)

        self.wait(0.6)
        self.play(tau_tracker.animate.set_value(0.22), run_time=2.5, rate_func=smooth)
        self.wait(0.6)

        # Fire a Pollen ball from the predicted t = 0.22 s pose directly into the Hive
        tau_f = 0.22
        kp_f = turret_kinematics(x0 + vrx * tau_f, y0 + vry * tau_f, th0 + omega_r * tau_f, vrx, vry, omega_r, X_OFF, Y_OFF)
        pollen = Dot(plane.c2p(*kp_f["t"]), radius=0.09, color=OPTIMAL_GOLD)
        self.add(pollen)
        self.play(pollen.animate.move_to(hive_sc), run_time=0.85, rate_func=linear)
        self.play(Indicate(hive[0], color=OPTIMAL_GOLD, scale_factor=1.15), FadeOut(pollen), run_time=0.5)
        self.wait(1.0)