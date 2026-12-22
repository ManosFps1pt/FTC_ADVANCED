"""
feed_latency_explainer.py
-------------------------
Single-video, teammate-friendly Manim Community v0.22+ explainer for
Feed Latency Compensation (tau) + Shoot-on-the-Move, with optional
built-in AI text-to-speech via edge-tts (no API key required).

Requires:
    - physics.py in the same directory
    - manim (Community Edition) + ffmpeg
    - Optional AI voiceover:  python -m pip install edge-tts

Run:
    # 1. Quick static frame check (no audio):
    python -m manim -s -ql feed_latency_explainer.py FeedLatencyExplainer

    # 2. Fast preview (480p / 15 FPS, auto-generates AI voiceover MP3s):
    python -m manim -pql feed_latency_explainer.py FeedLatencyExplainer

    # 3. Final high-quality export (1080p / 60 FPS, single .mp4):
    python -m manim -pqh feed_latency_explainer.py FeedLatencyExplainer
"""

from __future__ import annotations

import hashlib
import math
import subprocess
from pathlib import Path

import numpy as np
from manim import *

from physics import ShooterConfig, solve_shoot_on_the_move


# =====================================================================
# VOICEOVER SETTINGS (easy to toggle or customize)
# =====================================================================
ENABLE_TTS = True                    # Set False to render silent with captions only
TTS_VOICE = "en-US-AndrewNeural"     # Try: en-US-AriaNeural, en-US-GuyNeural, en-US-JennyNeural
TTS_RATE = "+4%"                     # Slightly brisk explainer pace (e.g. "-5%", "+0%", "+10%")
AUDIO_CACHE_DIR = Path("audio_cache")


# =====================================================================
# COLOR PALETTE (matches main.py & turret_kinematics.py)
# =====================================================================
BG_COLOR = "#0E1117"
PANEL_BG = "#0F172A"
GRID_COLOR = "#1E293B"
ROBOT_BLUE = "#38BDF8"      # Robot pose when SHOOT is pressed (t = 0)
OPTIMAL_GOLD = "#FFD166"    # Predicted pose at launch (t = tau) & fixed shot
VALID_TEAL = "#00F5D4"      # Curved turret path / success state
WHIP_PURPLE = "#C084FC"     # Turret velocity v_t (robot drive + spin whip)
HIVE_AMBER = "#F59E0B"      # Hive target / feed delay tau
INVALID_CORAL = "#FF5A5F"   # Stale aim mistake / missed shot
MUTED_SLATE = "#94A3B8"
TEXT_WHITE = "#F8FAFC"


# =====================================================================
# PURE KINEMATICS & SAFETY HELPERS
# =====================================================================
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
    """Converts robot-center pose & velocity into field-frame turret pose & velocity."""
    c, s = math.cos(theta_r), math.sin(theta_r)
    r_x = x_off * c - y_off * s
    r_y = x_off * s + y_off * c
    t_x = x_r + r_x
    t_y = y_r + r_y
    v_tx = v_rx - omega_r * r_y
    v_ty = v_ry + omega_r * r_x
    return {
        "r": np.array([r_x, r_y]),
        "t": np.array([t_x, t_y]),
        "v_r": np.array([v_rx, v_ry]),
        "v_whip": np.array([-omega_r * r_y, omega_r * r_x]),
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
    """Returns an Arrow only when long enough to avoid Manim zero-length tip glitches."""
    if float(np.linalg.norm(end - start)) < min_len:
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
    fill_opacity: float = 0.78,
    stroke_opacity: float = 1.0,
    dashed: bool = False,
) -> VGroup:
    """Draws a scaled top-down FTC robot with wheels, front chevron, and turret ring."""
    side_sc = side_m * u_per_m
    chassis = RoundedRectangle(
        width=side_sc,
        height=side_sc,
        corner_radius=0.09 * side_sc,
        fill_color="#1E293B",
        fill_opacity=fill_opacity,
        stroke_color=stroke_color,
        stroke_width=2.5,
        stroke_opacity=stroke_opacity,
    )
    if dashed:
        chassis = DashedVMobject(chassis, num_dashes=26)

    parts: list[Mobject] = [chassis]

    w_len = 0.26 * side_sc
    w_thick = 0.10 * side_sc
    for sx in (-0.31, 0.31):
        for sy in (-0.43, 0.43):
            wheel = RoundedRectangle(
                width=w_len,
                height=w_thick,
                corner_radius=0.02 * side_sc,
                fill_color=PANEL_BG,
                fill_opacity=fill_opacity,
                stroke_color=stroke_color,
                stroke_width=1.4,
                stroke_opacity=stroke_opacity,
            ).move_to(np.array([sx * side_sc, sy * side_sc, 0.0]))
            parts.append(wheel)

    # Front bumper chevron pointing along robot-local +X
    fx = 0.47 * side_sc
    chevron = VMobject(stroke_color=stroke_color, stroke_width=2.8, stroke_opacity=stroke_opacity)
    chevron.set_points_as_corners([
        np.array([fx - 0.10 * side_sc, 0.10 * side_sc, 0.0]),
        np.array([fx, 0.0, 0.0]),
        np.array([fx - 0.10 * side_sc, -0.10 * side_sc, 0.0]),
    ])
    parts.append(chevron)

    # Turret ring at local offset (x_off, y_off)
    t_local = np.array([x_off_m * u_per_m, y_off_m * u_per_m, 0.0])
    ring = Circle(
        radius=0.14 * side_sc,
        fill_color=PANEL_BG,
        fill_opacity=fill_opacity,
        stroke_color=OPTIMAL_GOLD if dashed else stroke_color,
        stroke_width=2.0,
        stroke_opacity=stroke_opacity,
    ).move_to(t_local)
    parts.append(ring)

    rig = VGroup(*parts)
    rig.rotate(theta_r, about_point=ORIGIN)
    rig.shift(center_sc)
    return rig


def make_panel_card(
    heading: str,
    lines: list[str],
    accent: str,
    width: float = 4.30,
    font_size: int = 15,
    heading_size: int = 17,
    line_colors: list[str] | None = None,
) -> VGroup:
    """Creates a uniform-width sidebar card so swapped cards never jump visually."""
    hdr = Text(heading, font_size=heading_size, weight=BOLD, color=accent)
    body_items = []
    for i, line in enumerate(lines):
        col = line_colors[i] if (line_colors and i < len(line_colors)) else TEXT_WHITE
        body_items.append(Text(line, font_size=font_size, color=col))
    body = VGroup(*body_items).arrange(DOWN, aligned_edge=LEFT, buff=0.085)
    content = VGroup(hdr, body).arrange(DOWN, aligned_edge=LEFT, buff=0.11)

    max_inner = width - 0.36
    if content.width > max_inner:
        content.scale_to_fit_width(max_inner)

    box = RoundedRectangle(
        width=width,
        height=content.height + 0.30,
        corner_radius=0.09,
        fill_color=PANEL_BG,
        fill_opacity=0.92,
        stroke_color=accent,
        stroke_width=1.8,
    )
    content.move_to(box.get_left() + RIGHT * 0.18, aligned_edge=LEFT)
    return VGroup(box, content)


def make_caption_bar(text: str, accent: str, max_width: float = 12.6) -> VGroup:
    """Creates a centered subtitle bar at the bottom of the screen."""
    label = Text(text, font_size=18, color=TEXT_WHITE)
    if label.width > max_width - 0.50:
        label.scale_to_fit_width(max_width - 0.50)
    box = RoundedRectangle(
        width=min(max_width, max(6.0, label.width + 0.56)),
        height=max(0.56, label.height + 0.24),
        corner_radius=0.12,
        fill_color=PANEL_BG,
        fill_opacity=0.94,
        stroke_color=accent,
        stroke_width=1.8,
    )
    label.move_to(box.get_center())
    return VGroup(box, label).move_to(np.array([0.0, -3.52, 0.0]))


def make_step_dots(total: int, active_idx: int) -> VGroup:
    """Compact progress indicator dots in the top-right corner."""
    dots = VGroup()
    for i in range(total):
        is_active = i == active_idx
        is_done = i < active_idx
        d = Dot(
            radius=0.075 if is_active else 0.055,
            color=OPTIMAL_GOLD if is_active else (VALID_TEAL if is_done else "#334155"),
        )
        dots.add(d)
    dots.arrange(RIGHT, buff=0.12)
    return dots.move_to(np.array([6.20, 3.55, 0.0]))


# =====================================================================
# OPTIONAL AI TEXT-TO-SPEECH (edge-tts + ffprobe, with disk caching)
# =====================================================================
def get_audio_duration(path: Path) -> float | None:
    """Measures exact audio duration via PyAV (bundled with Manim), ffprobe, or pydub."""
    try:
        import av
        with av.open(str(path)) as container:
            if container.duration is not None:
                return float(container.duration) / av.time_base
            if container.streams.audio:
                st = container.streams.audio[0]
                if st.duration is not None and st.time_base is not None:
                    return float(st.duration * st.time_base)
    except Exception:
        pass
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            stderr=subprocess.DEVNULL, text=True, timeout=10,
        ).strip()
        val = float(out)
        if val > 0.1:
            return val
    except Exception:
        pass
    return None


def synthesize_tts(text: str) -> tuple[Path | None, float]:
    """Generates & caches an MP3 using edge-tts with retries on transient 1006 drops."""
    import time

    est_duration = max(2.2, len(text.split()) / 2.55)
    if not ENABLE_TTS:
        return None, est_duration

    try:
        import edge_tts  # type: ignore
    except ImportError:
        print("[TTS] edge-tts not installed -> rendering silent.")
        return None, est_duration

    AUDIO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(f"{TTS_VOICE}|{TTS_RATE}|{text}".encode("utf-8")).hexdigest()[:12]
    mp3_path = AUDIO_CACHE_DIR / f"{digest}.mp3"

    if not mp3_path.exists() or mp3_path.stat().st_size == 0:
        for attempt in range(1, 5):
            try:
                edge_tts.Communicate(text, TTS_VOICE, rate=TTS_RATE).save_sync(str(mp3_path))
                if mp3_path.exists() and mp3_path.stat().st_size > 0:
                    break
            except Exception as exc:
                if mp3_path.exists():
                    mp3_path.unlink(missing_ok=True)
                if attempt < 4:
                    print(f"[TTS] Drop on attempt {attempt}/4, retrying...")
                    time.sleep(1.5 * attempt)
                else:
                    print(f"[TTS] Failed after 4 attempts ({exc}) -> falling back to silent timing.")
                    return None, est_duration

    dur = get_audio_duration(mp3_path)
    return mp3_path, (dur if dur is not None else est_duration)


# =====================================================================
# SINGLE-VIDEO EXPLAINER SCENE
# =====================================================================
class FeedLatencyExplainer(Scene):
    """One self-contained video explaining feed latency lead & vector aiming."""

    def _speak_and_caption(
        self,
        speech_text: str,
        caption_text: str,
        accent: str,
        prev_caption: VGroup | None,
        run_anims: list | None = None,
        anim_time: float = 0.0,
        tail_pad: float = 0.40,
    ) -> VGroup:
        """Plays voiceover + caption + animations together and waits until speech finishes."""
        mp3_path, dur = synthesize_tts(speech_text)
        if mp3_path is not None:
            self.add_sound(str(mp3_path))

        new_cap = make_caption_bar(caption_text, accent)
        cap_anims = [FadeIn(new_cap, shift=UP * 0.08)]
        if prev_caption is not None:
            cap_anims.append(FadeOut(prev_caption, shift=DOWN * 0.05))

        self.play(*cap_anims, run_time=0.30)
        elapsed = 0.30

        if run_anims:
            self.play(*run_anims, run_time=anim_time)
            elapsed += anim_time

        remaining = max(0.15, (dur + tail_pad) - elapsed)
        self.wait(remaining)
        return new_cap

    def construct(self):
        self.camera.background_color = BG_COLOR
        cfg = ShooterConfig()

        # ----- Physics Scenario (verified: clean curve, crisp vector triangle, big miss!) -----
        X_OFF, Y_OFF = -0.20, 0.00           # Turret sits 20 cm behind robot center
        X0, Y0 = 0.95, 0.55                  # Robot center at t = 0 (button press)
        TH0 = math.radians(0.0)              # Facing straight right (+X)
        V_RX, V_RY = 0.45, 1.45              # Driving diagonally up-right [m/s]
        OMEGA_R = 3.5                        # Spinning CCW [rad/s]
        TAU_FINAL = 0.22                     # 220 ms delay (exaggerated so the gap is obvious)
        HIVE_XY = np.array([2.75, 1.35])     # Target Hive center [m]

        # Precompute key states directly from physics.py
        k0 = turret_kinematics(X0, Y0, TH0, V_RX, V_RY, OMEGA_R, X_OFF, Y_OFF)
        s0 = solve_shoot_on_the_move(k0["t"], k0["v_t"], HIVE_XY, cfg)

        xp_f = X0 + V_RX * TAU_FINAL
        yp_f = Y0 + V_RY * TAU_FINAL
        thp_f = TH0 + OMEGA_R * TAU_FINAL
        kp_f = turret_kinematics(xp_f, yp_f, thp_f, V_RX, V_RY, OMEGA_R, X_OFF, Y_OFF)
        sp_f = solve_shoot_on_the_move(kp_f["t"], kp_f["v_t"], HIVE_XY, cfg)

        # Compute exact landing point of the STALE (no-latency) shot launched at t = tau
        v_stale_ground = s0["v_shot_xy"] + kp_f["v_t"]
        vz_stale = math.sqrt(max(0.0, s0["comp_v0"] ** 2 - float(np.linalg.norm(s0["v_shot_xy"])) ** 2))
        disc = max(0.0, vz_stale ** 2 - 2.0 * cfg.g_eff * cfg.delta_z)
        t_land_stale = (vz_stale + math.sqrt(disc)) / cfg.g_eff
        stale_land_xy = kp_f["t"] + v_stale_ground * t_land_stale
        stale_err_cm = float(np.linalg.norm(stale_land_xy - HIVE_XY)) * 100.0
        shift_cm = float(np.linalg.norm(kp_f["t"] - k0["t"])) * 100.0

        # =================================================================
        # BEAT 1: INTRO — PLAIN-ENGLISH PROBLEM (NO FIELD MATH YET)
        # =================================================================
        dots = make_step_dots(6, 0)
        intro_title = Text(
            'Why Aiming "Right Now" Misses the Hive',
            font_size=34, weight=BOLD, color=TEXT_WHITE,
        ).move_to(UP * 2.05)

        intro_sub = Text(
            "Feed Latency Lead (tau)  |  FTC Shooter Explainer",
            font_size=20, color=HIVE_AMBER,
        ).next_to(intro_title, DOWN, buff=0.20)

        # Clean horizontal timeline diagram
        line_y = 0.05
        tl_left = np.array([-4.4, line_y, 0.0])
        tl_right = np.array([4.4, line_y, 0.0])
        tl_base = Line(tl_left, tl_right, stroke_color="#334155", stroke_width=6)
        tl_progress = Arrow(tl_left, tl_right, buff=0, color=HIVE_AMBER, stroke_width=6, tip_length=0.28)

        n1 = Dot(tl_left, radius=0.18, color=ROBOT_BLUE)
        n2 = Dot(tl_right, radius=0.18, color=OPTIMAL_GOLD)
        n1_lbl = VGroup(
            Text("t = 0 ms", font_size=19, weight=BOLD, color=ROBOT_BLUE),
            Text("Press SHOOT", font_size=17, color=TEXT_WHITE),
            Text("(ball enters feeder)", font_size=14, color=MUTED_SLATE),
        ).arrange(DOWN, buff=0.06).next_to(n1, DOWN, buff=0.25)

        n2_lbl = VGroup(
            Text("t = 220 ms*", font_size=19, weight=BOLD, color=OPTIMAL_GOLD),
            Text("Ball Launches", font_size=17, color=TEXT_WHITE),
            Text("(leaves flywheel)", font_size=14, color=MUTED_SLATE),
        ).arrange(DOWN, buff=0.06).next_to(n2, DOWN, buff=0.25)

        mid_badge = VGroup(
            Text("Feeder Delay  tau", font_size=20, weight=BOLD, color=HIVE_AMBER),
            Text("Robot drives & spins during this gap!", font_size=16, color=INVALID_CORAL),
        ).arrange(DOWN, buff=0.08).move_to(UP * 0.95)

        foot_note = Text(
            "*Real robots usually have ~80-150 ms delay. We use 220 ms here so the gap is easy to see.",
            font_size=14, color=MUTED_SLATE,
        ).move_to(DOWN * 2.35)

        self.add(dots)
        self.play(FadeIn(intro_title, shift=DOWN * 0.15), FadeIn(intro_sub), run_time=0.7)
        self.play(Create(tl_base), FadeIn(n1), FadeIn(n1_lbl), run_time=0.6)

        cap = self._speak_and_caption(
            speech_text=(
                "When you press shoot on a moving robot, the ball does not launch instantly. "
                "It spends a fraction of a second traveling through the feeder, "
                "and while it waits, your robot keeps driving and spinning."
            ),
            caption_text="Pressing SHOOT is not instant. While the ball travels through the feeder, our robot keeps moving.",
            accent=HIVE_AMBER,
            prev_caption=None,
            run_anims=[
                GrowArrow(tl_progress),
                FadeIn(mid_badge, shift=UP * 0.10),
                FadeIn(n2),
                FadeIn(n2_lbl),
                FadeIn(foot_note),
            ],
            anim_time=2.2,
            tail_pad=0.35,
        )

        # Transition cleanly into the top-down FTC field layout
        intro_group = VGroup(
            intro_title, intro_sub, tl_base, tl_progress,
            n1, n2, n1_lbl, n2_lbl, mid_badge, foot_note,
        )
        self.play(FadeOut(intro_group), run_time=0.55)

        # =================================================================
        # BUILD FIELD CANVAS & SIDEBAR (EXACT 1:1 METER SCALE)
        # =================================================================
        U_PER_M = 2.35
        VEC_SCALE = 0.28  # drawn meters per (m/s)
        plane = NumberPlane(
            x_range=[0.0, 3.66, 0.61],
            y_range=[-0.05, 2.35, 0.60],
            x_length=3.66 * U_PER_M,
            y_length=2.40 * U_PER_M,
            background_line_style={"stroke_color": GRID_COLOR, "stroke_width": 1.1, "stroke_opacity": 0.75},
            axis_config={"stroke_opacity": 0},
        ).move_to(np.array([2.40, 0.12, 0.0]))
        field_border = SurroundingRectangle(plane, buff=0.0, stroke_color="#475569", stroke_width=2.2)

        top_title = Text("Feed Latency Lead: Predicting Where We Will Launch", font_size=23, weight=BOLD, color=TEXT_WHITE)
        top_title.move_to(np.array([-0.35, 3.55, 0.0]))

        # Hive target
        hive_sc = plane.c2p(*HIVE_XY)
        hive_box = RoundedRectangle(
            width=0.34, height=0.64, corner_radius=0.06,
            fill_color=HIVE_AMBER, fill_opacity=0.28, stroke_color=HIVE_AMBER, stroke_width=3.0,
        ).move_to(hive_sc)
        hive_lbl = Text("Hive", font_size=16, weight=BOLD, color=HIVE_AMBER).next_to(hive_box, DOWN, buff=0.10)
        hive_dot = Dot(hive_sc, radius=0.05, color=HIVE_AMBER)
        hive = VGroup(hive_box, hive_lbl, hive_dot)

        # Sidebar anchor positions (guaranteed non-overlapping)
        LEFT_X = -6.70
        CARD_W = 4.30

        def place_card(card: VGroup, top_y: float) -> VGroup:
            return card.move_to(np.array([LEFT_X, top_y, 0.0]), aligned_edge=UL)

        legend_card = place_card(
            make_panel_card(
                "Color Guide",
                [
                    "Blue Robot  : Where SHOOT is pressed",
                    "Gold Ghost  : Where ball launches",
                    "Coral Ball  : Stale aim (no delay fix)",
                    "Gold Ball   : Predicted aim (with fix)",
                ],
                accent="#475569",
                width=CARD_W,
                font_size=14,
                heading_size=16,
                line_colors=[ROBOT_BLUE, OPTIMAL_GOLD, INVALID_CORAL, OPTIMAL_GOLD],
            ),
            top_y=-1.02,
        )

        # =================================================================
        # BEAT 2: SETUP AT t = 0 ms (TRIGGER TIME)
        # =================================================================
        dots_2 = make_step_dots(6, 1)
        ch_card = place_card(
            make_panel_card(
                "1 · Button Press (t = 0 ms)",
                [
                    "Robot is moving AND spinning CCW.",
                    "If we aim from here, we measure",
                    f"distance = {s0['distance']:.2f} m and {s0['comp_rpm']:.0f} RPM.",
                ],
                accent=ROBOT_BLUE,
                width=CARD_W,
            ),
            top_y=2.94,
        )

        tau_tracker = ValueTracker(0.0)
        blue_opacity = ValueTracker(1.0)

        def draw_stats_card():
            tau = tau_tracker.get_value()
            xp = X0 + V_RX * tau
            yp = Y0 + V_RY * tau
            thp = TH0 + OMEGA_R * tau
            kp = turret_kinematics(xp, yp, thp, V_RX, V_RY, OMEGA_R, X_OFF, Y_OFF)
            sol = solve_shoot_on_the_move(kp["t"], kp["v_t"], HIVE_XY, cfg)
            sh_cm = float(np.linalg.norm(kp["t"] - k0["t"])) * 100.0
            accent = ROBOT_BLUE if tau < 0.01 else OPTIMAL_GOLD
            return place_card(
                make_panel_card(
                    "Live Robot Numbers",
                    [
                        f"Delay tau    : {tau * 1000:5.0f} ms",
                        f"Turret Shift : {sh_cm:5.1f} cm",
                        f"Range to Hive: {sol['distance']:5.2f} m",
                        f"Required RPM : {sol['comp_rpm']:5.0f} RPM",
                        f"Aim Lead     : {sol['lead_deg']:+5.1f} deg",
                    ],
                    accent=accent,
                    width=CARD_W,
                    font_size=15,
                    line_colors=[HIVE_AMBER, INVALID_CORAL, TEXT_WHITE, ROBOT_BLUE, OPTIMAL_GOLD],
                ),
                top_y=1.18,
            )

        last_tau_ms = [0]
        stats_card = draw_stats_card()

        def update_stats_card(mob):
            ms = round(tau_tracker.get_value() * 1000)
            if ms != last_tau_ms[0]:
                last_tau_ms[0] = ms
                mob.become(draw_stats_card())

        stats_card.add_updater(update_stats_card)
        robot_t0 = always_redraw(
            lambda: build_topdown_robot(
                plane.c2p(X0, Y0), TH0, X_OFF, Y_OFF, U_PER_M,
                stroke_color=ROBOT_BLUE,
                fill_opacity=0.72 * blue_opacity.get_value(),
                stroke_opacity=max(0.28, blue_opacity.get_value()),
            )
        )
        t0_badge = Text("t = 0 ms", font_size=15, weight=BOLD, color=ROBOT_BLUE).next_to(
            plane.c2p(X0, Y0), DOWN, buff=0.68
        )
        t0_dot = Dot(plane.c2p(*k0["t"]), radius=0.065, color=ROBOT_BLUE)
        stale_sight = DashedLine(plane.c2p(*k0["t"]), hive_sc, color=INVALID_CORAL, stroke_width=2.2, dash_length=0.09)
        spin_note = Text("Spinning CCW (+3.5 rad/s)", font_size=14, color=WHIP_PURPLE).move_to(
            plane.c2p(0.85, 1.56)
        )
        vel_note = Text("Driving up-right\n(0.45, 1.45) m/s", font_size=14, color=ROBOT_BLUE).move_to(
            plane.c2p(0.75, 1.98)
        )
        drive_arr_0 = safe_arrow(
            plane.c2p(X0, Y0),
            plane.c2p(X0 + V_RX * 0.35, Y0 + V_RY * 0.35),
            ROBOT_BLUE,
            stroke_width=3.2,
            tip_length=0.16,
        )

        self.play(
            ReplacementTransform(dots, dots_2),
            FadeIn(plane), FadeIn(field_border), FadeIn(hive),
            FadeIn(top_title), FadeIn(ch_card), FadeIn(stats_card), FadeIn(legend_card),
            run_time=0.65,
        )
        self.add(robot_t0, t0_dot, stale_sight, t0_badge, drive_arr_0)

        cap = self._speak_and_caption(
            speech_text=(
                "Here is our robot the moment we press shoot, shown in blue. "
                "It is driving up and to the right while spinning counterclockwise. "
                "From this spot, the Hive is two point one five meters away."
            ),
            caption_text=f"At t = 0 ms, the Hive is {s0['distance']:.2f} m away and the solver thinks we need {s0['comp_rpm']:.0f} RPM.",
            accent=ROBOT_BLUE,
            prev_caption=cap,
            run_anims=[FadeIn(spin_note), FadeIn(vel_note)],
            anim_time=1.0,
        )

        # =================================================================
        # BEAT 3: FAST-FORWARD BY tau (PREDICT CENTER FIRST, THEN TURRET!)
        # =================================================================
        dots_3 = make_step_dots(6, 2)
        ch_card_3 = place_card(
            make_panel_card(
                "2 · Fast-Forward by tau",
                [
                    "Move & rotate the robot CENTER",
                    "first, then find the new turret.",
                    "Because it spins, the turret curves!",
                ],
                accent=OPTIMAL_GOLD,
                width=CARD_W,
            ),
            top_y=2.94,
        )

        # Curved turret path from t = 0 to t = tau
        curve_pts = [
            plane.c2p(
                *turret_kinematics(
                    X0 + V_RX * t, Y0 + V_RY * t, TH0 + OMEGA_R * t,
                    V_RX, V_RY, OMEGA_R, X_OFF, Y_OFF,
                )["t"]
            )
            for t in np.linspace(0.0, TAU_FINAL, 40)
        ]

        def draw_ghost_and_arc():
            tau = tau_tracker.get_value()
            if tau <= 0.002:
                return VGroup()
            xp = X0 + V_RX * tau
            yp = Y0 + V_RY * tau
            thp = TH0 + OMEGA_R * tau
            kp = turret_kinematics(xp, yp, thp, V_RX, V_RY, OMEGA_R, X_OFF, Y_OFF)
            c_sc = plane.c2p(xp, yp)
            t_sc = plane.c2p(*kp["t"])

            ghost = build_topdown_robot(
                c_sc, thp, X_OFF, Y_OFF, U_PER_M,
                stroke_color=OPTIMAL_GOLD, fill_opacity=0.22, dashed=True,
            )
            c_arrow = safe_arrow(plane.c2p(X0, Y0), c_sc, HIVE_AMBER, stroke_width=3.2, tip_length=0.14)

            n_pts = max(2, int((tau / TAU_FINAL) * len(curve_pts)))
            t_arc = VMobject(stroke_color=VALID_TEAL, stroke_width=3.5)
            t_arc.set_points_as_corners(curve_pts[:n_pts])

            g_dot = Dot(t_sc, radius=0.075, color=OPTIMAL_GOLD)
            g_lbl = Text(f"t = {tau * 1000:.0f} ms", font_size=15, weight=BOLD, color=OPTIMAL_GOLD).next_to(
                c_sc, UP, buff=0.78
            )
            return VGroup(ghost, c_arrow, t_arc, g_dot, g_lbl)

        ghost_group = always_redraw(draw_ghost_and_arc)
        self.add(ghost_group)

        self.play(
            ReplacementTransform(dots_2, dots_3),
            FadeOut(ch_card), FadeIn(ch_card_3),
            FadeOut(drive_arr_0), FadeOut(spin_note), FadeOut(vel_note),
            blue_opacity.animate.set_value(0.32),
            run_time=0.45,
        )
        ch_card = ch_card_3

        cap = self._speak_and_caption(
            speech_text=(
                "Instead of aiming from that old blue pose, we fast forward the robot center "
                "by two hundred twenty milliseconds. "
                "Then we recompute the turret dot on the rotated robot. "
                "Watch the teal curve: spinning swings the turret nearly twenty four centimeters, "
                "and our range drops so the required speed falls by over one hundred RPM."
            ),
            caption_text=(
                f"In 220 ms the turret curves {shift_cm:.1f} cm closer: "
                f"range {s0['distance']:.2f} -> {sp_f['distance']:.2f} m, "
                f"RPM {s0['comp_rpm']:.0f} -> {sp_f['comp_rpm']:.0f}."
            ),
            accent=OPTIMAL_GOLD,
            prev_caption=cap,
            run_anims=[tau_tracker.animate.set_value(TAU_FINAL)],
            anim_time=3.2,
        )
        ghost_group.clear_updaters()
        stats_card.clear_updaters()

        # =================================================================
        # BEAT 4: HEAD-TO-HEAD SHOT RACE (STALE MISS vs PREDICTED HIT!)
        # =================================================================
        dots_4 = make_step_dots(6, 3)
        ch_card_4 = place_card(
            make_panel_card(
                "3 · Side-by-Side Shot Test",
                [
                    "Both balls leave the GOLD turret",
                    "at t = 220 ms with real physics:",
                    "Coral = old aim  |  Gold = new aim",
                ],
                accent=INVALID_CORAL,
                width=CARD_W,
                line_colors=[TEXT_WHITE, TEXT_WHITE, OPTIMAL_GOLD],
            ),
            top_y=2.94,
        )

        self.play(
            ReplacementTransform(dots_3, dots_4),
            FadeOut(ch_card), FadeIn(ch_card_4),
            stale_sight.animate.set_stroke(opacity=0.35),
            run_time=0.40,
        )
        ch_card = ch_card_4

        launch_sc = plane.c2p(*kp_f["t"])
        stale_end_sc = plane.c2p(*stale_land_xy)

        ball_gold = Dot(launch_sc, radius=0.095, color=OPTIMAL_GOLD)
        ball_coral = Dot(launch_sc, radius=0.095, color=INVALID_CORAL)
        trail_gold = TracedPath(
                    ball_gold.get_center,
                    stroke_color=OPTIMAL_GOLD,
                    stroke_width=4.0,
                    stroke_opacity=0.85,
                )
        trail_coral = TracedPath(
            ball_coral.get_center,
            stroke_color=INVALID_CORAL,
            stroke_width=4.0,
            stroke_opacity=0.85,
        )

        miss_x = Cross(Square(side_length=0.34), stroke_color=INVALID_CORAL, stroke_width=4.0).move_to(stale_end_sc)
        miss_lbl = Text(f"MISS!\n+{stale_err_cm:.0f} cm", font_size=15, weight=BOLD, color=INVALID_CORAL).next_to(
            miss_x, UP, buff=0.14
        )
        hit_lbl = Text("SCORE!", font_size=16, weight=BOLD, color=VALID_TEAL).next_to(hive_box, UP, buff=0.12)

        self.add(trail_gold, trail_coral, ball_gold, ball_coral)
        cap = self._speak_and_caption(
            speech_text=(
                "Now let us fire both shots from where the robot actually launches. "
                "The coral ball uses the stale aim from when we pressed shoot, "
                "so it sails fifty seven centimeters past the Hive. "
                "The gold ball uses the predicted pose, and drops right into the center."
            ),
            caption_text=f"Coral (no latency fix) misses by {stale_err_cm:.0f} cm!  Gold (predicted pose) hits dead center.",
            accent=VALID_TEAL,
            prev_caption=cap,
            run_anims=[
                Succession(
                    AnimationGroup(
                        ball_gold.animate.move_to(hive_sc),
                        ball_coral.animate.move_to(stale_end_sc),
                        run_time=1.35,
                        rate_func=linear,
                    ),
                    AnimationGroup(
                        Indicate(hive_box, color=VALID_TEAL, scale_factor=1.18),
                        FadeIn(hit_lbl, scale=0.85),
                        FadeIn(miss_x),
                        FadeIn(miss_lbl, shift=UP * 0.08),
                        run_time=0.55,
                    ),
                )
            ],
            anim_time=1.90,
        )

        # =================================================================
        # BEAT 5: WHY THE BARREL POINTS "OFF TARGET" (VECTOR TRIANGLE!)
        # =================================================================
        dots_5 = make_step_dots(6, 4)
        ch_card_5 = place_card(
            make_panel_card(
                "4 · Why Aim Off-Target?",
                [
                    "The ball inherits the robot's speed:",
                    "v_shot + v_t = v_req",
                    "Barrel aim + motion = straight hit!",
                ],
                accent=WHIP_PURPLE,
                width=CARD_W,
                line_colors=[TEXT_WHITE, OPTIMAL_GOLD, VALID_TEAL],
            ),
            top_y=2.94,
        )

        self.play(
            ReplacementTransform(dots_4, dots_5),
            FadeOut(ch_card), FadeIn(ch_card_5),
            FadeOut(ball_gold), FadeOut(ball_coral), FadeOut(trail_gold), FadeOut(trail_coral),
            FadeOut(miss_x), FadeOut(miss_lbl), FadeOut(hit_lbl),
            FadeOut(stale_sight), FadeOut(t0_dot), FadeOut(t0_badge),
            blue_opacity.animate.set_value(0.14),
            run_time=0.50,
        )
        ch_card = ch_card_5
        robot_t0.clear_updaters()

        # Crisp tip-to-tail triangle at launch_sc
        sc_factor = VEC_SCALE * U_PER_M
        v_shot_end = launch_sc + np.array([sp_f["v_shot_xy"][0], sp_f["v_shot_xy"][1], 0.0]) * sc_factor
        v_req_end = v_shot_end + np.array([kp_f["v_t"][0], kp_f["v_t"][1], 0.0]) * sc_factor

        arr_shot = safe_arrow(launch_sc, v_shot_end, OPTIMAL_GOLD, stroke_width=4.8, tip_length=0.22)
        arr_vt = safe_arrow(v_shot_end, v_req_end, WHIP_PURPLE, stroke_width=4.4, tip_length=0.22)
        arr_req = safe_arrow(launch_sc, v_req_end, VALID_TEAL, stroke_width=4.4, tip_length=0.22)
        guide_to_hive = DashedLine(v_req_end, hive_sc, color=VALID_TEAL, stroke_width=2.0, dash_length=0.08)

        lbl_shot = Text("v_shot (barrel)", font_size=14, weight=BOLD, color=OPTIMAL_GOLD).next_to(
            (launch_sc + v_shot_end) * 0.5, DOWN, buff=0.16
        )
        lbl_vt = Text("v_t (robot\n+ spin)", font_size=14, weight=BOLD, color=WHIP_PURPLE).next_to(
            (v_shot_end + v_req_end) * 0.5, RIGHT, buff=0.16
        )
        lbl_req = Text("v_req\n(true path)", font_size=14, weight=BOLD, color=VALID_TEAL).next_to(
            (launch_sc + v_req_end) * 0.5 + UP * 0.30, UP, buff=0.16
        )
        eq_pill = VGroup(
            Text("v_shot", font_size=18, weight=BOLD, color=OPTIMAL_GOLD),
            Text("+", font_size=18, color=TEXT_WHITE),
            Text("v_t", font_size=18, weight=BOLD, color=WHIP_PURPLE),
            Text("=", font_size=18, color=TEXT_WHITE),
            Text("v_req", font_size=18, weight=BOLD, color=VALID_TEAL),
        ).arrange(RIGHT, buff=0.12)
        eq_box = SurroundingRectangle(
            eq_pill, buff=0.14, corner_radius=0.08,
            fill_color=PANEL_BG, fill_opacity=0.95, stroke_color="#475569", stroke_width=1.5,
        )
        eq_badge = VGroup(eq_box, eq_pill).move_to(plane.c2p(2.62, 0.25))

        cap = self._speak_and_caption(
            speech_text=(
                "One neat detail: notice why the gold barrel points nearly flat to the right, "
                "below the Hive. "
                "When the ball exits, it adds our robot and spin velocity tip to tail. "
                "Gold plus purple equals teal, aiming the ball straight into the Hive."
            ),
            caption_text="Gold (barrel) + Purple (robot + spin velocity) = Teal (ball path straight into Hive).",
            accent=WHIP_PURPLE,
            prev_caption=cap,
            run_anims=[
                Succession(
                    AnimationGroup(GrowArrow(arr_shot), FadeIn(lbl_shot), run_time=0.75),
                    AnimationGroup(GrowArrow(arr_vt), FadeIn(lbl_vt), run_time=0.75),
                    AnimationGroup(GrowArrow(arr_req), FadeIn(lbl_req), Create(guide_to_hive), FadeIn(eq_badge), run_time=0.85),
                )
            ],
            anim_time=2.35,
        )

        # =================================================================
        # BEAT 6: CLEAN 3-STEP SUMMARY CARD FOR TEAMMATES
        # =================================================================
        dots_6 = make_step_dots(6, 5)
        overlay = Rectangle(width=14.4, height=8.2, fill_color=BG_COLOR, fill_opacity=0.88, stroke_width=0)

        sum_title = Text("How Our Robot Code Does This (3 Lines of Math)", font_size=28, weight=BOLD, color=TEXT_WHITE)
        sum_title.move_to(UP * 2.25)

        step_cards = VGroup(
            make_panel_card(
                "Step 1 · Measure Delay Once",
                ["Time from feeder command", "to ball exit = tau (~0.10 s)"],
                accent=HIVE_AMBER, width=4.05, font_size=15, heading_size=17,
            ),
            make_panel_card(
                "Step 2 · Predict Robot Center",
                ["x_p = x + v_x * tau", "y_p = y + v_y * tau", "theta_p = theta + omega * tau"],
                accent=ROBOT_BLUE, width=4.05, font_size=15, heading_size=17,
            ),
            make_panel_card(
                "Step 3 · Solve From Future Pose",
                ["Recompute turret T and v_t,", "then solve v_shot = v_req - v_t", "and spin to that target RPM."],
                accent=OPTIMAL_GOLD, width=4.05, font_size=15, heading_size=17,
            ),
        ).arrange(RIGHT, buff=0.35).move_to(UP * 0.25)

        tip_line = Text(
            "Takeaway: Always predict the robot center first — never just slide the turret in a straight line!",
            font_size=17, weight=BOLD, color=VALID_TEAL,
        ).move_to(DOWN * 1.65)

        self.play(
            ReplacementTransform(dots_5, dots_6),
            FadeIn(overlay),
            FadeIn(sum_title, shift=DOWN * 0.12),
            run_time=0.50,
        )

        cap = self._speak_and_caption(
            speech_text=(
                "So here is the entire idea in three steps. "
                "Measure your feeder delay once. "
                "Fast forward the robot center pose by that delay. "
                "And recompute the turret position, aim angle, and flywheel RPM from that future pose. "
                "Simple, exact, and built straight into our shooter solver."
            ),
            caption_text="Measure tau once -> predict robot center -> solve turret aim & RPM from that future pose.",
            accent=VALID_TEAL,
            prev_caption=cap,
            run_anims=[
                LaggedStart(*[FadeIn(c, shift=UP * 0.18) for c in step_cards], lag_ratio=0.30, run_time=1.4),
                FadeIn(tip_line),
            ],
            anim_time=1.55,
            tail_pad=0.70,
        )
        self.wait(0.8)
