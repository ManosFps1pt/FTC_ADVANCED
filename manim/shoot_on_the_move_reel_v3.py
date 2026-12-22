"""
shoot_on_the_move_reel_v3.py
----------------------------
Seamless-looping 9:16 Instagram Reels / Shorts (1080 x 1920) Manim Community v0.22+ explainer:
"Why Moving Sideways (Without Turning) Changes Your Aim"

Key configuration (current build):
  VOICE & PACING:
    - TTS_VOICE = "en-US-ChristopherNeural" (calm, clear baritone explainer)
    - TTS_RATE = "+0%", TTS_PITCH = "+0Hz" (configurable; included in cache key)
    - TRIM_SILENCE = False (preserves natural punctuation pauses; optional trimmer kept)
    - Reloads cached .words.json even when TRIM_SILENCE = False so subtitle sync
      survives preview -> 1080p re-renders
    - Punchy 2-3 word kinetic subtitle pills (max_words=3, bold sans-serif)
    - Overlapping 0.22s cross-cuts (zero blank black gaps) + Flash() / Indicate()

  SEAMLESS 4-BEAT LOOP:
    - Removed the dark Beat 5 outro summary card
    - Progress bar updated to 4 segments
    - Beat 4 swaps into a compact "Aim = Target − Robot" pill, then morphs
      straight back into Beat 1's exact Frame-0 layout via build_hook_start(4)
      as the narrator bridges with "Which answers:"

  VISUAL BUGS FIXED (preserved from v3):
    1. Beat 1: "HIVE" label separated cleanly from "Still Misses!"
    2. Beat 1: "driving ->" shifted clear + live mini miss shot
    3. Beat 2 & 4: Empty VGroup + set_submobjects([DashedLine(...)]) prevents
       zero-length DashedLine explosion and copy.deepcopy RecursionError
    4. Beat 2 & 4: robot_2_grp / robot_4_grp added directly and updaters attached
       after FadeIn() so the robot slides in lockstep anchored at the turret ring
    5. Beat 2, 3, 4: Bottom pills moved cleanly below field_border above SUBTITLE_Y
    6. Beat 3 & 4: Vector labels cleared from dashed lines with dark bg plates
    7. Beat 2, 3, 4: Expanded FY_MAX = 3.12 so MISS!/SCORE! stay inside field_border

Install once (if not already installed):
    python -m pip install edge-tts

Run (use -r instead of -ql/-qh so CLI keeps 9:16 vertical aspect ratio):
    # 1. Fast vertical preview (540x960, 15 FPS):
    python -m manim -p --fps 15 -r 540,960 shoot_on_the_move_reel_v3.py ShootOnTheMoveReel

    # 2. Final Instagram Reels export (1080x1920, 30 FPS):
    python -m manim -p --fps 30 -r 1080,1920 shoot_on_the_move_reel_v3.py ShootOnTheMoveReel

    # Optional ultra-smooth 60 FPS export:
    python -m manim -p --fps 60 -r 1080,1920 shoot_on_the_move_reel_v3.py ShootOnTheMoveReel
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import subprocess
import time
import wave
from pathlib import Path

import numpy as np
from manim import *


# =====================================================================
# 9:16 VERTICAL INSTAGRAM REELS CONFIG
# =====================================================================
config.pixel_width = 1080
config.pixel_height = 1920
config.frame_width = 9.0
config.frame_height = 16.0
config.frame_rate = 30


# =====================================================================
# VOICEOVER, PACING & SUBTITLE SETTINGS
# =====================================================================
ENABLE_TTS = True                        # False -> silent preview with subtitles
TTS_VOICE = "en-US-ChristopherNeural"    # Selected calm, grounded explainer voice
TTS_RATE = "+0%"                         # Natural pace (try "+4%" or "+6%" if slightly slow)
TTS_PITCH = "+0Hz"                       # Optional subtle pitch tweak (e.g. "-6Hz")
TRIM_SILENCE = False                     # False -> keeps natural Edge-TTS punctuation pauses
SILENCE_MAX_MS = 250                     # Only used if TRIM_SILENCE = True
SILENCE_KEEP_MS = 80                     # Only used if TRIM_SILENCE = True
SILENCE_EDGE_MS = 40                     # Only used if TRIM_SILENCE = True
AUDIO_CACHE_DIR = Path("audio_cache")
EXPORT_SRT = True
SRT_OUTPUT_PATH = Path("ShootOnTheMoveReel_v3.srt")
FONT_NAME = "sans-serif"                 # Clean modern Reels typography (swap to "Inter" / "Segoe UI" if desired)


# =====================================================================
# COLOR PALETTE
# =====================================================================
BG_COLOR = "#0E1117"
PANEL_BG = "#0F172A"
GRID_COLOR = "#1E293B"
ROBOT_BLUE = "#38BDF8"      # Robot body & heading cue
OPTIMAL_GOLD = "#FFD166"    # Corrected barrel aim & winning shot
VALID_TEAL = "#00F5D4"      # True straight ball path / SCORE state
WHIP_PURPLE = "#C084FC"     # Robot sideways velocity v_robot
HIVE_AMBER = "#F59E0B"      # Hive target
INVALID_CORAL = "#FF5A5F"   # Naive aim mistake / missed shot
MUTED_SLATE = "#94A3B8"
TEXT_WHITE = "#F8FAFC"


# =====================================================================
# INSTAGRAM REELS SAFE-ZONE LAYOUT (frame: x in [-4.5, 4.5], y in [-8, 8])
#   Top UI danger zone:    y > +5.85   (camera / header / status bar)
#   Bottom UI danger zone: y < -4.40   (username / caption / audio bar)
#   Right icon danger:     x > +3.25   (like / comment / share buttons)
# =====================================================================
PROGRESS_Y = 5.56
TITLE_Y = 4.98
SUBTITLE_Y = -3.62
SUBTITLE_MAX_W = 6.95
DEMO_START = np.array([-1.55, -0.58, 0.0])


# =====================================================================
# PURE 2D PHYSICS CONSTANTS (exact 7-24-25 triangle, NO turning)
# =====================================================================
V_SHOT_SPEED = 5.0                  # Constant horizontal ball exit speed [m/s]
V_ROBOT_X = 1.4                     # Pure sideways robot drive right [m/s]
V_ROBOT_Y = 0.0
DIST_Y = 2.40                       # Straight distance to Hive center [m]

# Naive shot: barrel aims straight UP toward Hive -> ball drifts right
V_NAIVE_REL = np.array([0.0, V_SHOT_SPEED])
V_NAIVE_WORLD = V_NAIVE_REL + np.array([V_ROBOT_X, V_ROBOT_Y])
T_NAIVE = DIST_Y / V_NAIVE_WORLD[1]                 # 0.48 s
MISS_X = float(V_NAIVE_WORLD[0] * T_NAIVE)          # +0.672 m (+67.2 cm)
NAIVE_TILT_DEG = math.degrees(math.atan2(V_NAIVE_WORLD[0], V_NAIVE_WORLD[1]))  # 15.6 deg

# Corrected shot: aim LEFT so x-velocity cancels robot drift (same 5.0 m/s!)
V_FIX_X = -V_ROBOT_X                                # -1.4 m/s
V_FIX_Y = math.sqrt(V_SHOT_SPEED ** 2 - V_FIX_X ** 2)  # exact 4.8 m/s
V_FIX_REL = np.array([V_FIX_X, V_FIX_Y])
V_FIX_WORLD = V_FIX_REL + np.array([V_ROBOT_X, V_ROBOT_Y])  # (0.0, 4.8) m/s
T_FIX = DIST_Y / V_FIX_WORLD[1]                     # 0.50 s
AIM_LEFT_DEG = math.degrees(math.atan2(-V_FIX_X, V_FIX_Y))  # 16.3 deg left


# =====================================================================
# VISUAL HELPERS
# =====================================================================
def ui_text(
    text: str,
    font_size: int = 24,
    color: str = TEXT_WHITE,
    weight=NORMAL,
    line_spacing: float = 0.96,
) -> Text:
    return Text(
        text,
        font=FONT_NAME,
        font_size=font_size,
        weight=weight,
        color=color,
        line_spacing=line_spacing,
    )


def safe_arrow(
    start: np.ndarray,
    end: np.ndarray,
    color: str,
    stroke_width: float = 5.0,
    tip_length: float = 0.22,
    min_len: float = 0.06,
) -> Mobject:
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


def make_vertical_link_updater(
    tracker: ValueTracker,
    point_fn,
    bot_xy_fn,
    top_xy_fn,
    color: str = WHIP_PURPLE,
    stroke_width: float = 2.0,
    dash_length: float = 0.09,
    min_len: float = 0.12,
):
    """
    Safe DashedLine updater using VGroup.set_submobjects() instead of .become().
    Avoids both degenerate zero-length DashedLines and copy.deepcopy() recursion
    from push_self_into_submobjects() duplicating updaters onto child dashes.
    """
    def _upd(mob: Mobject):
        t = tracker.get_value()
        bot = point_fn(*bot_xy_fn(t))
        top = point_fn(*top_xy_fn(t))
        dist = float(np.linalg.norm(top - bot))
        if dist < min_len:
            mob.set_submobjects([])
        else:
            dl = DashedLine(
                bot,
                top,
                color=color,
                stroke_width=stroke_width,
                dash_length=dash_length,
                dashed_ratio=0.55,
            )
            dl.set_z_index(mob.z_index)
            mob.set_submobjects([dl])
    return _upd


def build_robot(
    center_sc: np.ndarray,
    side_sc: float = 0.88,
    barrel_angle_rad: float = math.pi / 2,
    stroke_color: str = ROBOT_BLUE,
    barrel_color: str = OPTIMAL_GOLD,
    fill_opacity: float = 0.85,
    show_barrel: bool = True,
) -> tuple[VGroup, VGroup]:
    """
    Top-down FTC robot facing +Y (straight up toward Hive), with rotatable barrel.
    NOTE: body[-1] is ALWAYS the turret center ring -> use body[-1].get_center()
    when shifting the VGroup(body, barrel) so the pivot stays dead-center on the rail!
    """
    chassis = RoundedRectangle(
        width=side_sc,
        height=side_sc,
        corner_radius=0.10 * side_sc,
        fill_color="#1E293B",
        fill_opacity=fill_opacity,
        stroke_color=stroke_color,
        stroke_width=3.2,
    )
    parts: list[Mobject] = [chassis]

    # 4 mecanum-style side wheels
    w_thick = 0.11 * side_sc
    w_len = 0.27 * side_sc
    for sx in (-0.43, 0.43):
        for sy in (-0.30, 0.30):
            wheel = RoundedRectangle(
                width=w_thick,
                height=w_len,
                corner_radius=0.025 * side_sc,
                fill_color=PANEL_BG,
                fill_opacity=fill_opacity,
                stroke_color=stroke_color,
                stroke_width=1.8,
            ).move_to(np.array([sx * side_sc, sy * side_sc, 0.0]))
            parts.append(wheel)

    # Front bumper chevron pointing UP (+Y) so "no turning" is unmistakable
    fy = 0.47 * side_sc
    chevron = VMobject(stroke_color=stroke_color, stroke_width=3.2)
    chevron.set_points_as_corners([
        np.array([-0.12 * side_sc, fy - 0.11 * side_sc, 0.0]),
        np.array([0.0, fy, 0.0]),
        np.array([0.12 * side_sc, fy - 0.11 * side_sc, 0.0]),
    ])
    parts.append(chevron)

    # Turret base ring (MUST remain last element: body[-1]!)
    ring = Circle(
        radius=0.18 * side_sc,
        fill_color=PANEL_BG,
        fill_opacity=fill_opacity,
        stroke_color=barrel_color,
        stroke_width=2.6,
    )
    parts.append(ring)

    body = VGroup(*parts).move_to(center_sc)

    barrel = VGroup()
    if show_barrel:
        dx = math.cos(barrel_angle_rad) * 0.46 * side_sc
        dy = math.sin(barrel_angle_rad) * 0.46 * side_sc
        tube = Line(
            center_sc,
            center_sc + np.array([dx, dy, 0.0]),
            stroke_color=barrel_color,
            stroke_width=7.0,
        )
        muzzle = Dot(center_sc + np.array([dx, dy, 0.0]), radius=0.06, color=barrel_color)
        barrel.add(tube, muzzle)

    return body, barrel


def make_progress_bar(total: int, active_idx: int) -> VGroup:
    """Instagram Stories / Reels style segmented top progress bar."""
    seg_w = 1.24
    segs = VGroup()
    for i in range(total):
        color = OPTIMAL_GOLD if i == active_idx else (VALID_TEAL if i < active_idx else "#334155")
        op = 1.0 if i <= active_idx else 0.70
        seg = RoundedRectangle(
            width=seg_w,
            height=0.095,
            corner_radius=0.048,
            fill_color=color,
            fill_opacity=op,
            stroke_width=0,
        )
        segs.add(seg)
    segs.arrange(RIGHT, buff=0.14)
    return segs.move_to(np.array([0.0, PROGRESS_Y, 0.0])).set_z_index(12)


def make_subtitle_pill(text: str, accent: str) -> VGroup:
    """Bold, high-contrast mobile-first 1-line-preferred Reels subtitle pill."""
    words = text.split()
    lines: list[str] = []
    cur: list[str] = []
    for w in words:
        trial = " ".join(cur + [w])
        if cur and len(trial) > 22:
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    wrapped = "\n".join(lines)

    lbl = ui_text(wrapped, font_size=33, weight=BOLD, color=TEXT_WHITE, line_spacing=0.92)
    max_inner = SUBTITLE_MAX_W - 0.56
    if lbl.width > max_inner:
        lbl.scale_to_fit_width(max_inner)

    pad_x, pad_y = 0.36, 0.20
    box_w = min(SUBTITLE_MAX_W, lbl.width + pad_x * 2)
    box_h = lbl.height + pad_y * 2
    box = RoundedRectangle(
        width=box_w,
        height=box_h,
        corner_radius=0.18,
        fill_color="#05080E",
        fill_opacity=0.93,
        stroke_color=accent,
        stroke_width=2.8,
    )
    lbl.move_to(box.get_center())
    grp = VGroup(box, lbl).move_to(np.array([0.0, SUBTITLE_Y, 0.0]))
    grp.set_z_index(15)
    return grp


def add_pill_bg(mob: Mobject, buff: float = 0.07, opacity: float = 0.90) -> Mobject:
    """Adds a tight dark plate behind a label so dashed/grid lines never cut through text."""
    bg = SurroundingRectangle(
        mob,
        buff=buff,
        corner_radius=0.06,
        fill_color=BG_COLOR,
        fill_opacity=opacity,
        stroke_width=0,
    )
    return VGroup(bg, mob)


def build_hook_start(total_beats: int = 4) -> dict[str, Mobject]:
    """Exact static Frame-0 layout shared by Beat 1 and the loop ending."""
    pbar = make_progress_bar(total_beats, 0)
    hook_tag = ui_text("FTC PHYSICS", font_size=22, weight=BOLD, color=HIVE_AMBER).move_to(UP * 4.50)
    hook_title = ui_text(
        "Moving Sideways\nWithout Turning\nStill Misses!",
        font_size=46,
        weight=BOLD,
        color=TEXT_WHITE,
        line_spacing=0.92,
    ).move_to(UP * 3.05)

    # Clean vertical separation: "Still Misses!" bottom ~1.95 vs "HIVE" top ~1.30
    demo_hive_box = RoundedRectangle(
        width=0.95, height=0.38, corner_radius=0.08,
        fill_color=HIVE_AMBER, fill_opacity=0.28, stroke_color=HIVE_AMBER, stroke_width=3.2,
    ).move_to(np.array([-1.05, 0.68, 0.0]))
    demo_hive_lbl = ui_text("HIVE", font_size=16, weight=BOLD, color=HIVE_AMBER).next_to(
        demo_hive_box, UP, buff=0.09
    )

    demo_track = Line(
        np.array([-2.6, -0.58, 0.0]),
        np.array([2.6, -0.58, 0.0]),
        color="#334155",
        stroke_width=4,
    )
    d_robot, d_barrel = build_robot(DEMO_START, side_sc=0.74, barrel_angle_rad=math.pi / 2)
    d_robot_grp = VGroup(d_robot, d_barrel)

    lock_pill = VGroup(
        RoundedRectangle(
            width=3.45, height=0.58, corner_radius=0.14,
            fill_color=PANEL_BG, fill_opacity=0.95, stroke_color=ROBOT_BLUE, stroke_width=2.2,
        ),
        ui_text("Heading Locked: 0°", font_size=20, weight=BOLD, color=ROBOT_BLUE),
    ).move_to(np.array([0.0, -1.78, 0.0]))

    return {
        "pbar": pbar,
        "hook_tag": hook_tag,
        "hook_title": hook_title,
        "demo_hive_box": demo_hive_box,
        "demo_hive_lbl": demo_hive_lbl,
        "demo_track": demo_track,
        "d_robot": d_robot,
        "d_barrel": d_barrel,
        "d_robot_grp": d_robot_grp,
        "lock_pill": lock_pill,
    }


# =====================================================================
# SUBTITLE CHUNKING + SRT EXPORT + EDGE-TTS (OPTIONAL SILENCE TRIM)
# =====================================================================
def split_into_subtitle_chunks(text: str, max_words: int = 3) -> list[str]:
    """Splits narration into high-tempo 2-3 word Reels kinetic subtitle phrases."""
    segments = [s.strip() for s in re.split(r"(?<=[.!?,:;])\s+|\s*—\s*", text.strip()) if s.strip()]
    chunks: list[str] = []
    for seg in segments:
        words = seg.split()
        if len(words) <= max_words:
            chunks.append(seg)
            continue
        n_parts = math.ceil(len(words) / max_words)
        base, rem = divmod(len(words), n_parts)
        idx = 0
        for p in range(n_parts):
            size = base + (1 if p < rem else 0)
            chunks.append(" ".join(words[idx: idx + size]))
            idx += size

    # Merge stray 1-word fragments (e.g. "Here:") into neighbor so captions feel punchy
    merged: list[str] = []
    for ch in chunks:
        if merged and len(merged[-1].split()) == 1:
            merged[-1] = f"{merged[-1]} {ch}"
        elif merged and len(ch.split()) == 1 and len(merged[-1].split()) < max_words + 1:
            merged[-1] = f"{merged[-1]} {ch}"
        else:
            merged.append(ch)
    return merged or [text.strip()]


def _format_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _trim_pcm_silences(
    pcm: np.ndarray,
    sample_rate: int,
    max_pause_ms: int = SILENCE_MAX_MS,
    keep_pause_ms: int = SILENCE_KEEP_MS,
    edge_ms: int = SILENCE_EDGE_MS,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Compresses long internal silences and trims leading/trailing dead air.
    Returns (trimmed_pcm_int16, kept_sample_cumsum_map) for exact word timestamp remapping.
    """
    n = int(pcm.shape[0])
    if n == 0:
        return pcm, np.zeros(1, dtype=np.int64)

    win = max(1, int(sample_rate * 0.010))  # 10 ms analysis frames
    n_frames = n // win
    if n_frames == 0:
        return pcm, np.arange(n + 1, dtype=np.int64)

    reshaped = pcm[: n_frames * win].reshape(n_frames, win).astype(np.float32)
    rms = np.sqrt(np.mean(reshaped * reshaped, axis=1))
    peak = float(np.max(np.abs(pcm.astype(np.float32))))
    thresh = max(180.0, 0.025 * peak)
    silent = rms < thresh

    keep_mask = np.ones(n, dtype=bool)
    max_pause_frames = max(2, max_pause_ms // 10)
    keep_pause_frames = max(1, keep_pause_ms // 10)
    edge_frames = max(1, edge_ms // 10)

    i = 0
    while i < n_frames:
        if not silent[i]:
            i += 1
            continue
        j = i
        while j < n_frames and silent[j]:
            j += 1
        run_len = j - i
        if i == 0:
            # Leading silence -> keep only edge_frames right before speech starts
            cut_end = max(0, j - edge_frames)
            if cut_end > 0:
                keep_mask[: cut_end * win] = False
        elif j == n_frames:
            # Trailing silence -> keep only edge_frames after speech ends
            cut_start = min(n_frames, i + edge_frames)
            if cut_start < n_frames:
                keep_mask[cut_start * win:] = False
        elif run_len > max_pause_frames:
            # Internal pause -> keep keep_pause_frames split across ends
            left_keep = keep_pause_frames // 2
            right_keep = keep_pause_frames - left_keep
            c0 = (i + left_keep) * win
            c1 = (j - right_keep) * win
            if c1 > c0:
                keep_mask[c0:c1] = False
        i = j

    trimmed = pcm[keep_mask].copy()
    if trimmed.size < max(1, int(sample_rate * 0.2)):
        # Safety guard: never return an empty/tiny clip
        return pcm, np.arange(n + 1, dtype=np.int64)

    # Apply tiny 5 ms edge fade-in/out to prevent clicks
    fade_len = min(trimmed.size // 4, int(sample_rate * 0.005))
    if fade_len > 1:
        ramp = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
        trimmed[:fade_len] = (trimmed[:fade_len].astype(np.float32) * ramp).astype(np.int16)
        trimmed[-fade_len:] = (trimmed[-fade_len:].astype(np.float32) * ramp[::-1]).astype(np.int16)

    cum_map = np.zeros(n + 1, dtype=np.int64)
    cum_map[1:] = np.cumsum(keep_mask, dtype=np.int64)
    return trimmed, cum_map


def trim_audio_file_with_av(
    mp3_path: Path,
    wav_path: Path,
    word_events: list[dict],
) -> tuple[Path, float | None, list[dict]]:
    """Decodes MP3 via PyAV (bundled with Manim), trims silences, saves PCM WAV, remaps words."""
    try:
        import av  # bundled inside Manim v0.22+
        target_sr = 24000
        resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=target_sr)
        chunks: list[np.ndarray] = []
        with av.open(str(mp3_path)) as container:
            for frame in container.decode(audio=0):
                for rf in resampler.resample(frame):
                    chunks.append(rf.to_ndarray().reshape(-1))
        for rf in resampler.resample(None):
            chunks.append(rf.to_ndarray().reshape(-1))
        if not chunks:
            return mp3_path, get_audio_duration(mp3_path), word_events

        pcm = np.concatenate(chunks).astype(np.int16)
        trimmed, cum_map = _trim_pcm_silences(pcm, target_sr)
        n_orig = cum_map.shape[0] - 1

        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(target_sr)
            wf.writeframes(trimmed.tobytes())

        remapped: list[dict] = []
        for ev in word_events:
            s_orig = max(0, min(n_orig, int(round(float(ev["offset"]) * target_sr))))
            e_orig = max(s_orig, min(n_orig, int(round((float(ev["offset"]) + float(ev["duration"])) * target_sr))))
            s_new = float(cum_map[s_orig]) / target_sr
            e_new = float(cum_map[e_orig]) / target_sr
            remapped.append({
                "text": ev["text"],
                "offset": s_new,
                "duration": max(0.04, e_new - s_new),
            })

        return wav_path, float(trimmed.size) / target_sr, remapped
    except Exception as exc:
        print(f"[TRIM] Skipped silence trim ({exc}) -> using raw MP3.")
        return mp3_path, get_audio_duration(mp3_path), word_events


def get_audio_duration(path: Path) -> float | None:
    """Reads exact audio length via wave (WAV), PyAV, or ffprobe."""
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as wf:
                return float(wf.getnframes()) / float(wf.getframerate())
        except Exception:
            pass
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
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=10,
        ).strip()
        val = float(out)
        if val > 0.1:
            return val
    except Exception:
        pass
    return None


def _norm_word(w: str) -> str:
    return re.sub(r"[^a-z0-9]", "", w.lower())


def _align_chunks_to_words(
    chunks: list[str],
    word_events: list[dict],
    total_dur: float,
) -> list[tuple[str, float, float]]:
    """Maps subtitle phrases to exact edge-tts word timestamps (or smooth fallback)."""
    if word_events:
        aligned: list[tuple[str, float, float]] = []
        cursor = 0
        for chunk in chunks:
            cw = [_norm_word(w) for w in chunk.split() if _norm_word(w)]
            if not cw:
                continue
            start_t = None
            end_t = None
            matched = 0
            while cursor < len(word_events) and matched < len(cw):
                ev_w = _norm_word(word_events[cursor]["text"])
                ev_s = float(word_events[cursor]["offset"])
                ev_e = ev_s + float(word_events[cursor]["duration"])
                if start_t is None:
                    start_t = ev_s
                end_t = ev_e
                if ev_w == cw[matched] or ev_w.startswith(cw[matched]) or cw[matched].startswith(ev_w):
                    matched += 1
                cursor += 1
            if start_t is None:
                start_t = aligned[-1][2] if aligned else 0.0
            if end_t is None or end_t <= start_t:
                end_t = min(total_dur, start_t + 0.25)
            aligned.append((chunk, start_t, end_t))
        if len(aligned) == len(chunks):
            seamless: list[tuple[str, float, float]] = []
            for i, (ch, st, en) in enumerate(aligned):
                s_val = 0.0 if i == 0 else st
                e_val = aligned[i + 1][1] if (i + 1 < len(aligned)) else max(en, total_dur)
                seamless.append((ch, s_val, max(s_val + 0.18, e_val)))
            return seamless

    weights = [max(4, len(c)) for c in chunks]
    w_sum = float(sum(weights))
    cur = 0.0
    out: list[tuple[str, float, float]] = []
    for c, wt in zip(chunks, weights):
        span = total_dur * (wt / w_sum)
        out.append((c, cur, cur + span))
        cur += span
    return out


async def _stream_tts_with_words(
    text: str,
    voice: str,
    rate: str,
    pitch: str,
    mp3_path: Path,
) -> list[dict]:
    import edge_tts  # type: ignore

    comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    word_events: list[dict] = []
    with mp3_path.open("wb") as f:
        async for chunk in comm.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                f.write(chunk["data"])
            elif ctype == "WordBoundary":
                word_events.append({
                    "text": chunk.get("text", ""),
                    "offset": chunk.get("offset", 0) / 10_000_000.0,
                    "duration": chunk.get("duration", 0) / 10_000_000.0,
                })
    return word_events


def synthesize_tts(text: str) -> tuple[Path | None, float, list[dict]]:
    """Generates, caches, and optionally silence-trims MP3->WAV + word timings."""
    est_dur = max(1.6, len(text.split()) / 2.6)
    if not ENABLE_TTS:
        return None, est_dur, []

    try:
        import edge_tts  # type: ignore
    except ImportError:
        print("[TTS] edge-tts not installed -> silent timing fallback. Run: python -m pip install edge-tts")
        return None, est_dur, []

    AUDIO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = f"v3|{TTS_VOICE}|{TTS_RATE}|{TTS_PITCH}|{TRIM_SILENCE}|{SILENCE_MAX_MS}|{SILENCE_KEEP_MS}|{text}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    mp3_path = AUDIO_CACHE_DIR / f"{digest}.mp3"
    wav_path = AUDIO_CACHE_DIR / f"{digest}.wav"
    words_path = AUDIO_CACHE_DIR / f"{digest}.words.json"

    word_events: list[dict] = []
    if TRIM_SILENCE and wav_path.exists() and wav_path.stat().st_size > 0:
        if words_path.exists():
            try:
                word_events = json.loads(words_path.read_text(encoding="utf-8"))
            except Exception:
                word_events = []
        dur = get_audio_duration(wav_path)
        return wav_path, (dur if dur is not None else est_dur), word_events

    if not mp3_path.exists() or mp3_path.stat().st_size == 0:
        succeeded = False
        for attempt in range(1, 5):
            try:
                try:
                    word_events = asyncio.run(
                        _stream_tts_with_words(text, TTS_VOICE, TTS_RATE, TTS_PITCH, mp3_path)
                    )
                except Exception:
                    if mp3_path.exists():
                        mp3_path.unlink(missing_ok=True)
                    edge_tts.Communicate(
                        text, TTS_VOICE, rate=TTS_RATE, pitch=TTS_PITCH
                    ).save_sync(str(mp3_path))
                    word_events = []

                if mp3_path.exists() and mp3_path.stat().st_size > 0:
                    succeeded = True
                    break
            except Exception as exc:
                if mp3_path.exists():
                    mp3_path.unlink(missing_ok=True)
                if attempt < 4:
                    print(f"[TTS] Drop on attempt {attempt}/4, retrying in {1.2 * attempt:.1f}s...")
                    time.sleep(1.2 * attempt)
                else:
                    print(f"[TTS] Failed after 4 attempts ({exc}) -> silent timing fallback.")
        if not succeeded:
            return None, est_dur, []

    if not word_events and words_path.exists():
        try:
            word_events = json.loads(words_path.read_text(encoding="utf-8"))
        except Exception:
            word_events = []

    if TRIM_SILENCE:
        audio_path, dur, word_events = trim_audio_file_with_av(mp3_path, wav_path, word_events)
    else:
        audio_path, dur = mp3_path, get_audio_duration(mp3_path)

    if word_events:
        words_path.write_text(json.dumps(word_events), encoding="utf-8")
    return audio_path, (dur if dur is not None else est_dur), word_events


# =====================================================================
# MAIN 9:16 SEAMLESS-LOOP INSTAGRAM REEL SCENE
# =====================================================================
class ShootOnTheMoveReel(Scene):
    """Seamless-looping, bug-fixed 9:16 FTC Shoot-on-the-Move explainer."""

    def _run_beat(
        self,
        speech_text: str,
        accent: str,
        prev_sub: VGroup | None,
        visual_events=None,
        tail_pad: float = 0.04,
    ) -> VGroup:
        """
        Plays TTS audio, swaps punchy subtitle pills on exact spoken boundaries,
        and triggers visual animations concurrently with zero dead air.
        """
        audio_path, audio_dur, word_events = synthesize_tts(speech_text)
        if callable(visual_events):
            visual_events = visual_events(audio_dur)

        beat_start = float(getattr(self.renderer, "time", 0.0))
        if audio_path is not None:
            self.add_sound(str(audio_path))

        chunks = split_into_subtitle_chunks(speech_text, max_words=3)
        timed_chunks = _align_chunks_to_words(chunks, word_events, audio_dur)
        for chunk_text, st, en in timed_chunks:
            self._srt_entries.append((beat_start + st, beat_start + en, chunk_text))

        if prev_sub is not None:
            self.remove(prev_sub)
        cur_sub: list[VGroup | None] = [None]

        total_dur = max(audio_dur + tail_pad, 0.5)
        event_list: list[tuple[float, int, str, object]] = []
        for ch_text, st, _ in timed_chunks:
            event_list.append((st, 0, "sub", ch_text))
        if visual_events:
            for st, anims, rt in visual_events:
                event_list.append((st, 1, "anim", (anims, rt)))
                total_dur = max(total_dur, st + rt + 0.02)
        event_list.sort(key=lambda x: (x[0], x[1]))

        now = 0.0
        # Show first subtitle on frame 0
        if event_list and event_list[0][0] <= 0.04 and event_list[0][2] == "sub":
            sub_mob = make_subtitle_pill(str(event_list[0][3]), accent)
            self.add(sub_mob)
            cur_sub[0] = sub_mob
            event_list.pop(0)

        i = 0
        while i < len(event_list):
            t_ev, _, _, _ = event_list[i]
            if t_ev > now:
                self.wait(t_ev - now)
                now = t_ev

            while i < len(event_list) and event_list[i][0] <= now + 1e-4:
                ekind = event_list[i][2]
                epayload = event_list[i][3]
                if ekind == "sub":
                    new_m = make_subtitle_pill(str(epayload), accent)
                    if cur_sub[0] is not None:
                        cur_sub[0].become(new_m)
                        cur_sub[0].set_z_index(15)
                    else:
                        self.add(new_m)
                        cur_sub[0] = new_m
                elif ekind == "anim":
                    anims, rt = epayload  # type: ignore
                    # Collect any subtitle swaps occurring inside [now, now + rt)
                    sub_swaps = []
                    j = i + 1
                    while j < len(event_list):
                        if event_list[j][2] == "sub" and event_list[j][0] < now + rt - 0.015:
                            sub_swaps.append(event_list.pop(j))
                        else:
                            j += 1

                    if sub_swaps:
                        sub_tracker = ValueTracker(0.0)
                        swap_state = {"cur": cur_sub[0], "idx": 0}

                        def _sub_updater(mob, _swaps=sub_swaps, _t0=now, _rt=rt, _st=swap_state):
                            t_cur = _t0 + mob.get_value() * _rt
                            k = _st["idx"]
                            while k < len(_swaps) and t_cur >= _swaps[k][0]:
                                new_m = make_subtitle_pill(str(_swaps[k][3]), accent)
                                if _st["cur"] is not None:
                                    _st["cur"].become(new_m)
                                    _st["cur"].set_z_index(15)
                                else:
                                    self.add(new_m)
                                    _st["cur"] = new_m
                                k += 1
                            _st["idx"] = k

                        sub_tracker.add_updater(_sub_updater)
                        self.add(sub_tracker)
                        # Keep sub_tracker strictly linear while visual anims keep their own easing!
                        self.play(*anims, sub_tracker.animate(rate_func=linear).set_value(1.0), run_time=rt)
                        sub_tracker.clear_updaters()
                        self.remove(sub_tracker)
                        cur_sub[0] = swap_state["cur"]
                    else:
                        self.play(*anims, run_time=rt)
                    now += rt
                i += 1

        if total_dur > now:
            self.wait(total_dur - now)

        return cur_sub[0] if cur_sub[0] is not None else VGroup()

    def _export_srt(self):
        if not EXPORT_SRT or not self._srt_entries:
            return
        lines: list[str] = []
        for idx, (st, en, txt) in enumerate(self._srt_entries, start=1):
            lines.append(str(idx))
            lines.append(f"{_format_srt_time(st)} --> {_format_srt_time(max(st + 0.18, en))}")
            lines.append(txt)
            lines.append("")
        SRT_OUTPUT_PATH.write_text("\n".join(lines), encoding="utf-8")
        print(f"[SRT] Saved captions to {SRT_OUTPUT_PATH}")

    def construct(self):
        self.camera.background_color = BG_COLOR
        self._srt_entries: list[tuple[float, float, str]] = []

        # =================================================================
        # BEAT 1: HIGH-ENERGY HOOK (shared Frame-0 layout for seamless loop)
        # =================================================================
        hook = build_hook_start(4)
        pbar = hook["pbar"]
        self.add(pbar)

        hook_tag = hook["hook_tag"]
        hook_title = hook["hook_title"]
        demo_hive_box = hook["demo_hive_box"]
        demo_hive_lbl = hook["demo_hive_lbl"]
        demo_track = hook["demo_track"]
        d_start = DEMO_START
        d_robot = hook["d_robot"]
        d_barrel = hook["d_barrel"]
        d_robot_grp = hook["d_robot_grp"]
        lock_pill = hook["lock_pill"]

        d_arr = safe_arrow(d_start + RIGHT * 0.50, d_start + RIGHT * 1.55, WHIP_PURPLE, stroke_width=5.0)
        # Shifted clearly right of the robot chassis edge!
        d_vel_lbl = ui_text("driving →", font_size=18, weight=BOLD, color=WHIP_PURPLE).next_to(
            d_arr, DOWN, buff=0.14
        ).shift(RIGHT * 0.16)

        # Live mini miss ball during hook so frame 1 already hooks attention!
        demo_t = ValueTracker(0.0)
        demo_ball = Dot(d_start, radius=0.10, color=INVALID_CORAL).set_z_index(8).set_opacity(0.0)

        def _upd_demo_robot(mob: Mobject):
            tx = -1.55 + 1.85 * demo_t.get_value()
            mob.shift(np.array([tx, -0.58, 0.0]) - d_robot[-1].get_center())

        def _upd_demo_ball(mob: Mobject):
            tv = max(0.0, (demo_t.get_value() - 0.18) / 0.82)
            if tv <= 0.001:
                mob.set_opacity(0.0)
                mob.move_to(d_robot[-1].get_center())
            else:
                mob.set_opacity(1.0)
                bx = -1.22 + 1.52 * tv
                by = -0.58 + 1.26 * tv
                mob.move_to(np.array([bx, by, 0.0]))

        demo_trail = TracedPath(demo_ball.get_center, stroke_color=INVALID_CORAL, stroke_width=3.8, stroke_opacity=0.75)
        demo_miss_x = Cross(Square(side_length=0.28), stroke_color=INVALID_CORAL, stroke_width=4.2).move_to(
            np.array([0.30, 0.68, 0.0])
        )

        self.add(hook_tag, hook_title, demo_track, demo_hive_box, demo_hive_lbl, lock_pill, d_robot_grp, demo_trail, demo_ball)
        d_robot_grp.add_updater(_upd_demo_robot)
        demo_ball.add_updater(_upd_demo_ball)

        sub = self._run_beat(
            speech_text=(
                "Why do robots miss sideways even without turning? "
                "Just like throwing a ball in a moving car."
            ),
            accent=HIVE_AMBER,
            prev_sub=None,
            tail_pad=0.02,
            visual_events=lambda d: [
                (0.02, [GrowArrow(d_arr), FadeIn(d_vel_lbl)], 0.25),
                (
                    0.28,
                    [
                        demo_t.animate(rate_func=linear).set_value(1.0),
                        d_arr.animate(rate_func=linear).shift(RIGHT * 1.85),
                        d_vel_lbl.animate(rate_func=linear).shift(RIGHT * 1.85),
                    ],
                    max(1.0, min(1.55, d * 0.55)),
                ),
                (
                    max(1.30, min(1.85, d * 0.62)),
                    [
                        FadeIn(demo_miss_x, scale=1.3),
                        Flash(demo_miss_x, color=INVALID_CORAL, flash_radius=0.36, line_length=0.14),
                    ],
                    0.30,
                ),
            ],
        )

        d_robot_grp.clear_updaters()
        demo_ball.clear_updaters()
        demo_trail.clear_updaters()
        hook_group = VGroup(
            hook_tag, hook_title, demo_track, demo_hive_box, demo_hive_lbl, lock_pill,
            d_robot_grp, d_arr, d_vel_lbl, demo_ball, demo_trail, demo_miss_x,
        )

        # =================================================================
        # BUILD 9:16 TOP-DOWN FIELD CANVAS (EXACT 1:1 METER SCALE)
        # =================================================================
        U_PER_M = 1.74
        VEC_SCALE = 0.34
        FX_MIN, FX_MAX = -1.55, 1.80
        FY_MIN, FY_MAX = -0.52, 3.12
        FIELD_CENTER = np.array([-0.08, 1.38, 0.0])

        plane = NumberPlane(
            x_range=[FX_MIN, FX_MAX, 0.55],
            y_range=[FY_MIN, FY_MAX, 0.65],
            x_length=(FX_MAX - FX_MIN) * U_PER_M,
            y_length=(FY_MAX - FY_MIN) * U_PER_M,
            background_line_style={"stroke_color": GRID_COLOR, "stroke_width": 1.3, "stroke_opacity": 0.8},
            axis_config={"stroke_opacity": 0},
        ).move_to(FIELD_CENTER)
        field_border = SurroundingRectangle(plane, buff=0.0, stroke_color="#475569", stroke_width=2.6)

        def p(wx: float, wy: float) -> np.ndarray:
            return plane.c2p(wx, wy)

        launch_sc = p(0.0, 0.0)
        hive_sc = p(0.0, DIST_Y)
        miss_sc = p(MISS_X, DIST_Y)
        pill_y = field_border.get_bottom()[1] - 0.42  # cleanly BELOW box, above SUBTITLE_Y!

        hive_box = RoundedRectangle(
            width=0.92, height=0.40, corner_radius=0.08,
            fill_color=HIVE_AMBER, fill_opacity=0.28, stroke_color=HIVE_AMBER, stroke_width=3.6,
        ).move_to(hive_sc)
        hive_dot = Dot(hive_sc, radius=0.07, color=HIVE_AMBER)
        hive_lbl = ui_text("HIVE", font_size=20, weight=BOLD, color=HIVE_AMBER).next_to(hive_box, UP, buff=0.10)
        hive = VGroup(hive_box, hive_dot, hive_lbl)

        drive_rail = DashedLine(p(-1.05, 0.0), p(1.35, 0.0), color="#334155", stroke_width=2.2, dash_length=0.12)
        drive_tag = VGroup(
            RoundedRectangle(
                width=5.45, height=0.52, corner_radius=0.12,
                fill_color=PANEL_BG, fill_opacity=0.96, stroke_color=WHIP_PURPLE, stroke_width=2.2,
            ),
            ui_text("v_robot = 1.4 m/s →  (no spin)", font_size=20, weight=BOLD, color=WHIP_PURPLE),
        ).move_to(np.array([FIELD_CENTER[0], pill_y, 0.0]))

        # =================================================================
        # BEAT 2: NAIVE SHOT (robot ACTUALLY slides right + fixed v_link!)
        # =================================================================
        pbar_2 = make_progress_bar(4, 1)
        title_2 = ui_text("1 · Aiming Straight at the Hive", font_size=28, weight=BOLD, color=INVALID_CORAL).move_to(UP * TITLE_Y)

        robot_2, barrel_2 = build_robot(launch_sc, side_sc=0.46 * U_PER_M, barrel_angle_rad=math.pi / 2, barrel_color=INVALID_CORAL)
        robot_2_grp = VGroup(robot_2, barrel_2)  # MUST add VGroup itself so updater runs!
        sight_line = DashedLine(launch_sc, hive_sc, color=INVALID_CORAL, stroke_width=2.2, dash_length=0.11)
        sight_tag = add_pill_bg(
            ui_text("2.4 m away\naims straight", font_size=17, weight=BOLD, color=INVALID_CORAL).move_to(p(-0.80, 1.32))
        )

        t_naive_tr = ValueTracker(0.0)
        ball_naive = Dot(launch_sc, radius=0.13, color=INVALID_CORAL).set_z_index(8)

        trail_naive = TracedPath(ball_naive.get_center, stroke_color=INVALID_CORAL, stroke_width=5.0, stroke_opacity=0.88)

        # FIXED vertical link: empty VGroup container (no .become() deepcopy recursion!)
        v_link = VGroup()

        miss_x = Cross(Square(side_length=0.40), stroke_color=INVALID_CORAL, stroke_width=5.0).move_to(miss_sc)
        miss_lbl = ui_text("MISS!\n+67 cm", font_size=20, weight=BOLD, color=INVALID_CORAL).next_to(miss_x, UP, buff=0.10)
        miss_gap_line = DoubleArrow(
            hive_sc + RIGHT * 0.48, miss_sc + LEFT * 0.22,
            buff=0.0, color=INVALID_CORAL, stroke_width=3.2, tip_length=0.16,
        )

        # Overlapping cross-cut (0.22s) -> ZERO blank black screen!
        self.play(
            FadeOut(hook_group),
            ReplacementTransform(pbar, pbar_2),
            FadeIn(plane), FadeIn(field_border), FadeIn(hive), FadeIn(title_2),
            FadeIn(drive_rail), FadeIn(drive_tag),
            FadeIn(robot_2_grp), FadeIn(sight_line), FadeIn(sight_tag),
            run_time=0.22,
        )
        pbar = pbar_2

        # Attach live updaters AFTER FadeIn so FadeIn never deepcopies updater closures!
        # Anchor strictly on turret ring center (robot_2[-1])!
        robot_2_grp.add_updater(lambda mob: mob.shift(p(V_ROBOT_X * t_naive_tr.get_value(), 0.0) - robot_2[-1].get_center()))
        ball_naive.add_updater(lambda mob: mob.move_to(p(V_NAIVE_WORLD[0] * t_naive_tr.get_value(), V_NAIVE_WORLD[1] * t_naive_tr.get_value())))
        v_link.add_updater(
            make_vertical_link_updater(
                t_naive_tr,
                p,
                bot_xy_fn=lambda t: (V_ROBOT_X * t, 0.0),
                top_xy_fn=lambda t: (V_NAIVE_WORLD[0] * t, V_NAIVE_WORLD[1] * t),
                color=WHIP_PURPLE,
                stroke_width=2.2,
            )
        )
        self.add(v_link, trail_naive, ball_naive)

        sub = self._run_beat(
            speech_text=(
                "Slide right at 1.4 meters per second, facing straight. "
                "The ball keeps your sideways speed—stays right above the robot—and misses by 67 centimeters."
            ),
            accent=INVALID_CORAL,
            prev_sub=sub,
            tail_pad=0.04,
            visual_events=lambda d: [
                # Launch early so screen is alive immediately!
                (0.25, [t_naive_tr.animate(rate_func=linear).set_value(T_NAIVE)], max(1.05, min(1.55, d * 0.42))),
                (
                    max(1.32, min(1.82, d * 0.46)),
                    [
                        FadeIn(miss_x, scale=1.35),
                        Flash(miss_sc, color=INVALID_CORAL, flash_radius=0.52, line_length=0.18),
                        FadeIn(miss_lbl, shift=UP * 0.08),
                        GrowArrow(miss_gap_line),
                    ],
                    0.32,
                ),
            ],
        )

        robot_2_grp.clear_updaters()
        ball_naive.clear_updaters()
        v_link.clear_updaters()
        trail_naive.clear_updaters()

        # =================================================================
        # BEAT 3: TIP-TO-TAIL VELOCITY ADDITION (zero label collisions!)
        # =================================================================
        pbar_3 = make_progress_bar(4, 2)
        title_3 = ui_text("2 · Speeds Add Tip-to-Tail", font_size=28, weight=BOLD, color=WHIP_PURPLE).move_to(UP * TITLE_Y)

        robot_3, barrel_3 = build_robot(launch_sc, side_sc=0.46 * U_PER_M, barrel_angle_rad=math.pi / 2, barrel_color=OPTIMAL_GOLD, fill_opacity=0.45)
        robot_3_grp = VGroup(robot_3, barrel_3)

        sc_f = VEC_SCALE * U_PER_M
        v_n_shot_end = launch_sc + np.array([V_NAIVE_REL[0], V_NAIVE_REL[1], 0.0]) * sc_f
        v_n_world_end = v_n_shot_end + np.array([V_ROBOT_X, 0.0, 0.0]) * sc_f

        arr_shot_n = safe_arrow(launch_sc, v_n_shot_end, OPTIMAL_GOLD, stroke_width=6.0, tip_length=0.25)
        arr_vr_n = safe_arrow(v_n_shot_end, v_n_world_end, WHIP_PURPLE, stroke_width=6.0, tip_length=0.23)
        arr_act_n = safe_arrow(launch_sc, v_n_world_end, INVALID_CORAL, stroke_width=6.0, tip_length=0.25)
        guide_miss = DashedLine(v_n_world_end, miss_sc, color=INVALID_CORAL, stroke_width=2.2, dash_length=0.10)

        lbl_shot_n = add_pill_bg(
            ui_text("v_shot\n5.0 m/s", font_size=18, weight=BOLD, color=OPTIMAL_GOLD).next_to(
                (launch_sc + v_n_shot_end) * 0.5, LEFT, buff=0.16
            )
        )
        # Shifted slightly left with dark pill bg so guide_miss NEVER cuts through it!
        lbl_vr_n = add_pill_bg(
            ui_text("+ v_robot\n1.4 m/s →", font_size=18, weight=BOLD, color=WHIP_PURPLE).next_to(
                (v_n_shot_end + v_n_world_end) * 0.5, UP, buff=0.14
            ).shift(LEFT * 0.22)
        )
        lbl_act_n = add_pill_bg(
            ui_text("v_actual\n(+15.6°)", font_size=18, weight=BOLD, color=INVALID_CORAL).next_to(
                (launch_sc + v_n_world_end) * 0.5 + RIGHT * 0.36, RIGHT, buff=0.14
            )
        )

        eq_bad = VGroup(
            ui_text("v_shot", font_size=21, weight=BOLD, color=OPTIMAL_GOLD),
            ui_text("+", font_size=21, color=TEXT_WHITE),
            ui_text("v_robot", font_size=21, weight=BOLD, color=WHIP_PURPLE),
            ui_text("=", font_size=21, color=TEXT_WHITE),
            ui_text("v_actual", font_size=21, weight=BOLD, color=INVALID_CORAL),
        ).arrange(RIGHT, buff=0.12)
        eq_bad_grp = VGroup(
            RoundedRectangle(
                width=5.45, height=0.52, corner_radius=0.12,
                fill_color=PANEL_BG, fill_opacity=0.96, stroke_color=INVALID_CORAL, stroke_width=2.2,
            ),
            eq_bad,
        ).move_to(np.array([FIELD_CENTER[0], pill_y, 0.0]))

        self.play(
            ReplacementTransform(pbar, pbar_3),
            FadeOut(title_2), FadeIn(title_3),
            FadeOut(robot_2_grp), FadeOut(ball_naive), FadeOut(trail_naive), FadeOut(v_link),
            FadeOut(sight_line), FadeOut(sight_tag), FadeOut(miss_gap_line), FadeOut(drive_tag),
            FadeIn(robot_3_grp), FadeIn(eq_bad_grp),
            run_time=0.22,
        )
        pbar = pbar_3

        sub = self._run_beat(
            speech_text=(
                "Velocities add tip to tail. "
                "Barrel straight up, robot shoves right—tilting the shot 15.6 degrees off target."
            ),
            accent=WHIP_PURPLE,
            prev_sub=sub,
            tail_pad=0.04,
            visual_events=lambda d: [
                (0.08, [GrowArrow(arr_shot_n), FadeIn(lbl_shot_n)], 0.34),
                (max(0.55, d * 0.30), [GrowArrow(arr_vr_n), FadeIn(lbl_vr_n)], 0.32),
                (max(1.05, d * 0.56), [GrowArrow(arr_act_n), FadeIn(lbl_act_n), Create(guide_miss)], 0.38),
            ],
        )

        # =================================================================
        # BEAT 4: THE FIX — AIM 16.3° LEFT + LIVE SLIDING ROBOT RACE!
        # =================================================================
        pbar_4 = make_progress_bar(4, 3)
        title_4 = ui_text("3 · Aim Left to Cancel Drift", font_size=28, weight=BOLD, color=VALID_TEAL).move_to(UP * TITLE_Y)

        fix_barrel_rad = math.pi / 2 + math.radians(AIM_LEFT_DEG)
        robot_4, barrel_4 = build_robot(launch_sc, side_sc=0.46 * U_PER_M, barrel_angle_rad=fix_barrel_rad, barrel_color=OPTIMAL_GOLD)
        robot_4_grp = VGroup(robot_4, barrel_4)

        v_f_shot_end = launch_sc + np.array([V_FIX_REL[0], V_FIX_REL[1], 0.0]) * sc_f
        v_f_world_end = v_f_shot_end + np.array([V_ROBOT_X, 0.0, 0.0]) * sc_f

        arr_shot_f = safe_arrow(launch_sc, v_f_shot_end, OPTIMAL_GOLD, stroke_width=6.0, tip_length=0.25)
        arr_vr_f = safe_arrow(v_f_shot_end, v_f_world_end, WHIP_PURPLE, stroke_width=6.0, tip_length=0.23)
        arr_req_f = safe_arrow(launch_sc, v_f_world_end, VALID_TEAL, stroke_width=6.2, tip_length=0.25)
        guide_hit = DashedLine(v_f_world_end, hive_sc, color=VALID_TEAL, stroke_width=2.2, dash_length=0.10)

        lbl_shot_f = add_pill_bg(
            ui_text("aim 16.3°\nLEFT", font_size=18, weight=BOLD, color=OPTIMAL_GOLD).next_to(
                (launch_sc + v_f_shot_end) * 0.5, LEFT, buff=0.14
            )
        )
        # Shifted clearly left of guide_hit with dark bg plate!
        lbl_vr_f = add_pill_bg(
            ui_text("+1.4 m/s →", font_size=18, weight=BOLD, color=WHIP_PURPLE).next_to(
                (v_f_shot_end + v_f_world_end) * 0.5, UP, buff=0.14
            ).shift(LEFT * 0.28)
        )
        lbl_cancel = add_pill_bg(
            ui_text("x = 0!", font_size=19, weight=BOLD, color=VALID_TEAL).next_to(
                v_f_world_end, RIGHT, buff=0.16
            )
        )

        # Dual race with LIVE sliding robot + safe dashed link to coral ball!
        t_race_tr = ValueTracker(0.0)
        b_coral = Dot(launch_sc, radius=0.115, color=INVALID_CORAL).set_z_index(8)
        b_gold = Dot(launch_sc, radius=0.13, color=OPTIMAL_GOLD).set_z_index(9)

        tr_coral = TracedPath(b_coral.get_center, stroke_color=INVALID_CORAL, stroke_width=4.2, stroke_opacity=0.70)
        tr_gold = TracedPath(b_gold.get_center, stroke_color=VALID_TEAL, stroke_width=5.4, stroke_opacity=0.95)

        # FIXED vertical link: empty VGroup container (no .become() deepcopy recursion!)
        v_link_4 = VGroup()

        # Cleanly ABOVE hive_lbl, still safely inside FY_MAX=3.12 border!
        score_lbl = ui_text("SCORE!", font_size=22, weight=BOLD, color=VALID_TEAL).next_to(hive_lbl, UP, buff=0.14)
        miss_x_4 = Cross(Square(side_length=0.38), stroke_color=INVALID_CORAL, stroke_width=4.8).move_to(miss_sc)

        eq_good = VGroup(
            ui_text("-1.4", font_size=21, weight=BOLD, color=OPTIMAL_GOLD),
            ui_text("+", font_size=21, color=TEXT_WHITE),
            ui_text("1.4", font_size=21, weight=BOLD, color=WHIP_PURPLE),
            ui_text("=", font_size=21, color=TEXT_WHITE),
            ui_text("0 drift", font_size=21, weight=BOLD, color=VALID_TEAL),
        ).arrange(RIGHT, buff=0.12)
        eq_good_grp = VGroup(
            RoundedRectangle(
                width=5.45, height=0.52, corner_radius=0.12,
                fill_color=PANEL_BG, fill_opacity=0.96, stroke_color=VALID_TEAL, stroke_width=2.2,
            ),
            eq_good,
        ).move_to(np.array([FIELD_CENTER[0], pill_y, 0.0]))

        self.play(
            ReplacementTransform(pbar, pbar_4),
            FadeOut(title_3), FadeIn(title_4),
            FadeOut(arr_shot_n), FadeOut(arr_vr_n), FadeOut(arr_act_n), FadeOut(guide_miss),
            FadeOut(lbl_shot_n), FadeOut(lbl_vr_n), FadeOut(lbl_act_n), FadeOut(eq_bad_grp),
            FadeOut(robot_3_grp), FadeOut(miss_x), FadeOut(miss_lbl),
            FadeIn(robot_4_grp), FadeIn(eq_good_grp),
            run_time=0.22,
        )
        pbar = pbar_4
        vec_fix_grp = VGroup(arr_shot_f, arr_vr_f, arr_req_f, guide_hit, lbl_shot_f, lbl_vr_f, lbl_cancel)

        # Attach live updaters AFTER FadeIn so FadeIn never deepcopies updater closures!
        robot_4_grp.add_updater(lambda mob: mob.shift(p(V_ROBOT_X * t_race_tr.get_value(), 0.0) - robot_4[-1].get_center()))
        b_coral.add_updater(lambda mob: mob.move_to(p(V_NAIVE_WORLD[0] * min(T_NAIVE, t_race_tr.get_value()), V_NAIVE_WORLD[1] * min(T_NAIVE, t_race_tr.get_value()))))
        b_gold.add_updater(lambda mob: mob.move_to(p(V_FIX_WORLD[0] * min(T_FIX, t_race_tr.get_value()), V_FIX_WORLD[1] * min(T_FIX, t_race_tr.get_value()))))
        v_link_4.add_updater(
            make_vertical_link_updater(
                t_race_tr,
                p,
                bot_xy_fn=lambda t: (V_ROBOT_X * t, 0.0),
                top_xy_fn=lambda t: (V_NAIVE_WORLD[0] * min(T_NAIVE, t), V_NAIVE_WORLD[1] * min(T_NAIVE, t)),
                color=WHIP_PURPLE,
                stroke_width=1.8,
            )
        )
        self.add(v_link_4, tr_coral, tr_gold, b_coral, b_gold)

        sub = self._run_beat(
            speech_text=(
                "The fix? Aim behind your motion. "
                "Same 5 meters per second—16 degrees left cancels drift. "
                "Coral misses. Gold nails dead center."
            ),
            accent=VALID_TEAL,
            prev_sub=sub,
            tail_pad=0.04,
            visual_events=lambda d: [
                (0.06, [GrowArrow(arr_shot_f), FadeIn(lbl_shot_f)], 0.28),
                (max(0.45, d * 0.20), [GrowArrow(arr_vr_f), FadeIn(lbl_vr_f)], 0.28),
                (max(0.85, d * 0.34), [GrowArrow(arr_req_f), FadeIn(lbl_cancel), Create(guide_hit)], 0.30),
                (max(1.45, d * 0.50), [FadeOut(vec_fix_grp)], 0.16),
                (max(1.65, d * 0.54), [t_race_tr.animate(rate_func=linear).set_value(T_FIX)], max(0.85, min(1.25, d * 0.24))),
                (
                    max(2.60, d * 0.78),
                    [
                        Indicate(hive_box, color=VALID_TEAL, scale_factor=1.22),
                        Flash(hive_sc, color=VALID_TEAL, flash_radius=0.58, line_length=0.20),
                        FadeIn(score_lbl, scale=0.85),
                        FadeIn(miss_x_4, scale=1.2),
                    ],
                    0.32,
                ),
            ],
        )

        robot_4_grp.clear_updaters()
        b_coral.clear_updaters()
        b_gold.clear_updaters()
        v_link_4.clear_updaters()
        tr_coral.clear_updaters()
        tr_gold.clear_updaters()

        # =================================================================
        # BEAT 5 (LOOP): MORPH DIRECTLY BACK TO BEAT 1 FRAME 0
        # =================================================================
        # Ungroup hive so box/label can morph cleanly while hive_dot fades out
        self.remove(hive)
        self.add(hive_box, hive_dot, hive_lbl)

        # Compact rule pill in the same bottom slot (no full-screen outro card)
        rule_pill = VGroup(
            RoundedRectangle(
                width=5.45, height=0.52, corner_radius=0.12,
                fill_color=PANEL_BG, fill_opacity=0.96, stroke_color=OPTIMAL_GOLD, stroke_width=2.4,
            ),
            ui_text("Aim = Target − Robot", font_size=21, weight=BOLD, color=OPTIMAL_GOLD),
        ).move_to(np.array([FIELD_CENTER[0], pill_y, 0.0]))

        # Exact pixel-for-pixel Beat 1 Frame-0 target
        loop = build_hook_start(4)

        def _loop_events(d: float):
            swap_rt = 0.26
            morph_rt = 0.56
            t_swap = 0.06
            t_morph = max(t_swap + swap_rt + 0.14, d - morph_rt - 0.02)
            return [
                (t_swap, [ReplacementTransform(eq_good_grp, rule_pill)], swap_rt),
                (
                    t_morph,
                    [
                        ReplacementTransform(pbar, loop["pbar"]),
                        ReplacementTransform(hive_box, loop["demo_hive_box"]),
                        ReplacementTransform(hive_lbl, loop["demo_hive_lbl"]),
                        ReplacementTransform(drive_rail, loop["demo_track"]),
                        ReplacementTransform(robot_4_grp, loop["d_robot_grp"]),
                        ReplacementTransform(rule_pill, loop["lock_pill"]),
                        FadeOut(plane),
                        FadeOut(field_border),
                        FadeOut(title_4),
                        FadeOut(hive_dot),
                        FadeOut(b_coral),
                        FadeOut(b_gold),
                        FadeOut(tr_coral),
                        FadeOut(tr_gold),
                        FadeOut(v_link_4),
                        FadeOut(score_lbl),
                        FadeOut(miss_x_4),
                        FadeIn(loop["hook_tag"]),
                        FadeIn(loop["hook_title"]),
                    ],
                    morph_rt,
                ),
            ]

        sub = self._run_beat(
            speech_text="Aim equals target minus robot. Which answers:",
            accent=VALID_TEAL,
            prev_sub=sub,
            tail_pad=0.0,
            visual_events=_loop_events,
        )
        self._export_srt()