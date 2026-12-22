"""
shoot_on_the_move_reel.py
-------------------------
Instagram Reels (9:16 vertical, 1080 x 1920) Manim Community v0.22+ explainer:
"Why Moving Sideways (Without Turning) Changes Your Aim"

100% standalone — does NOT require physics.py.
Uses exact 2D velocity addition with the clean 7-24-25 Pythagorean triple:
    Constant ball exit speed = 5.0 m/s
    Pure sideways robot drive = 1.4 m/s (NO turning, omega = 0)
    Distance to Hive = 2.40 m
    -> Aiming straight up misses by +67.2 cm!
    -> Aiming 16.3 deg left cancels the drift (v_x = -1.4 + 1.4 = 0) -> SCORE!

Features:
    - True 9:16 vertical frame (9.0 x 16.0) with Instagram Reels UI safe zones
    - Energetic social-post voiceover via edge-tts (default: en-US-AriaNeural @ +8%)
    - Dynamic Reels-style phrase-by-phrase burned-in subtitles (safe zone)
    - Automatic .srt sidecar caption file export (ShootOnTheMoveReel.srt)
    - Disk-cached audio + 4x retry backoff + PyAV exact duration (no ffprobe warning)
    - Fast rendering: zero idle always_redraw rebuilds, flat TracedPath opacity

Install once (if not already installed):
    python -m pip install edge-tts

Run (use -r instead of -ql/-qh so CLI does NOT reset aspect ratio to 16:9!):
    # 1. Static layout check (no audio):
    python -m manim -s --fps 15 -r 540,960 shoot_on_the_move_reel.py ShootOnTheMoveReel

    # 2. Fast vertical preview (540x960, 15 FPS, with voiceover + subtitles):
    python -m manim -p --fps 15 -r 540,960 shoot_on_the_move_reel.py ShootOnTheMoveReel

    # 3. Instagram Reels final export (1080x1920, 30 FPS — crisp & fast):
    python -m manim -p --fps 30 -r 1080,1920 shoot_on_the_move_reel.py ShootOnTheMoveReel

    # Optional ultra-smooth 60 FPS export:
    python -m manim -p --fps 60 -r 1080,1920 shoot_on_the_move_reel.py ShootOnTheMoveReel
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import subprocess
import time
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
# VOICEOVER & SUBTITLE SETTINGS
# =====================================================================
ENABLE_TTS = True                    # Set False to render silent with subtitles only
TTS_VOICE = "en-US-AndrewMultilingualNeural"       # Bright, crisp Reels/post voice.
                                     # Great swaps:
                                     # en-US-AriaNeural
                                     #   "en-US-BrianNeural"       (upbeat male creator)
                                     #   "en-US-AvaNeural"         (warm modern creator)
                                     #   "en-US-ChristopherNeural" (clean explainer)
                                     #   "en-US-GuyNeural"         (classic news/tech male)

                                     # en-US-AndrewMultilingualNeural
                                     # en-US-AvaMultilingualNeural
TTS_RATE = "+8%"                     # Slightly brisk pace built for Reels retention
AUDIO_CACHE_DIR = Path("audio_cache")
EXPORT_SRT = True
SRT_OUTPUT_PATH = Path("ShootOnTheMoveReel.srt")


# =====================================================================
# COLOR PALETTE (matches feed_latency_explainer.py)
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
PROGRESS_Y = 5.45
TITLE_Y = 4.78
SUBTITLE_Y = -3.08
SUBTITLE_MAX_W = 6.75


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


def build_robot(
    center_sc: np.ndarray,
    side_sc: float = 0.88,
    barrel_angle_rad: float = math.pi / 2,
    stroke_color: str = ROBOT_BLUE,
    barrel_color: str = OPTIMAL_GOLD,
    fill_opacity: float = 0.82,
    show_barrel: bool = True,
) -> tuple[VGroup, VGroup]:
    """Top-down FTC robot facing +Y (straight up toward Hive), with rotatable barrel."""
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

    # Turret base ring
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
    """Bold, high-contrast mobile-first subtitle pill placed in the Reels safe zone."""
    # Wrap neatly to max ~26 chars per line so font stays large on phone screens
    words = text.split()
    lines: list[str] = []
    cur: list[str] = []
    for w in words:
        trial = " ".join(cur + [w])
        if cur and len(trial) > 26:
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    wrapped = "\n".join(lines)

    lbl = Text(
        wrapped,
        font_size=30,
        weight=BOLD,
        color=TEXT_WHITE,
        line_spacing=0.95,
    )
    max_inner = SUBTITLE_MAX_W - 0.60
    if lbl.width > max_inner:
        lbl.scale_to_fit_width(max_inner)

    pad_x, pad_y = 0.42, 0.24
    box_w = min(SUBTITLE_MAX_W, lbl.width + pad_x * 2)
    box_h = lbl.height + pad_y * 2
    box = RoundedRectangle(
        width=box_w,
        height=box_h,
        corner_radius=0.18,
        fill_color="#05080E",
        fill_opacity=0.90,
        stroke_color=accent,
        stroke_width=2.6,
    )
    lbl.move_to(box.get_center())
    return VGroup(box, lbl).move_to(np.array([0.0, SUBTITLE_Y, 0.0])).set_z_index(15)


def make_reel_card(
    heading: str,
    lines: list[str],
    accent: str,
    width: float = 6.90,
    heading_size: int = 26,
    body_size: int = 22,
    line_colors: list[str] | None = None,
) -> VGroup:
    hdr = Text(heading, font_size=heading_size, weight=BOLD, color=accent)
    body_items = []
    for i, ln in enumerate(lines):
        col = line_colors[i] if (line_colors and i < len(line_colors)) else TEXT_WHITE
        body_items.append(Text(ln, font_size=body_size, color=col))
    body = VGroup(*body_items).arrange(DOWN, aligned_edge=LEFT, buff=0.18)
    content = VGroup(hdr, body).arrange(DOWN, aligned_edge=LEFT, buff=0.24)
    if content.width > width - 0.60:
        content.scale_to_fit_width(width - 0.60)
    box = RoundedRectangle(
        width=width,
        height=content.height + 0.56,
        corner_radius=0.20,
        fill_color=PANEL_BG,
        fill_opacity=0.96,
        stroke_color=accent,
        stroke_width=2.6,
    )
    content.move_to(box.get_left() + RIGHT * 0.30, aligned_edge=LEFT)
    return VGroup(box, content)


# =====================================================================
# SUBTITLE CHUNKING + SRT EXPORT + EDGE-TTS (WITH WORD TIMESTAMPS & RETRIES)
# =====================================================================
def split_into_subtitle_chunks(text: str, max_words: int = 5) -> list[str]:
    """Splits narration into punchy 3-6 word Instagram Reels subtitle phrases."""
    # Break at strong punctuation first so pauses sound natural
    segments = [s.strip() for s in re.split(r"(?<=[.!?,:;])\s+|\s*—\s*", text.strip()) if s.strip()]
    chunks: list[str] = []
    for seg in segments:
        words = seg.split()
        if len(words) <= max_words:
            chunks.append(seg)
            continue
        # Sub-split long clauses cleanly (balance sizes so no orphan 1-word chunk)
        n_parts = math.ceil(len(words) / max_words)
        base, rem = divmod(len(words), n_parts)
        idx = 0
        for p in range(n_parts):
            size = base + (1 if p < rem else 0)
            chunks.append(" ".join(words[idx: idx + size]))
            idx += size
    # Merge any stray 1-word chunk (like "Here,") into its neighbor
    merged: list[str] = []
    for ch in chunks:
        if merged and len(merged[-1].split()) == 1:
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


def get_audio_duration(path: Path) -> float | None:
    """Reads exact audio length via PyAV (bundled with Manim), then ffprobe."""
    try:
        import av  # bundled inside Manim v0.22+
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
        for ci, chunk in enumerate(chunks):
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
                prev_end = aligned[-1][2] if aligned else 0.0
                start_t = prev_end
            if end_t is None or end_t <= start_t:
                end_t = min(total_dur, start_t + 0.35)
            aligned.append((chunk, start_t, end_t))
        if len(aligned) == len(chunks):
            # Make transitions seamless (hold each chunk until next chunk starts)
            seamless: list[tuple[str, float, float]] = []
            for i, (ch, st, en) in enumerate(aligned):
                s_val = 0.0 if i == 0 else st
                e_val = aligned[i + 1][1] if (i + 1 < len(aligned)) else max(en, total_dur)
                seamless.append((ch, s_val, max(s_val + 0.25, e_val)))
            return seamless

    # Character-weighted fallback (accurate to within ~0.15 s over real MP3 length)
    weights = [max(4, len(c)) for c in chunks]
    w_sum = float(sum(weights))
    cur = 0.0
    out: list[tuple[str, float, float]] = []
    for c, wt in zip(chunks, weights):
        span = total_dur * (wt / w_sum)
        out.append((c, cur, cur + span))
        cur += span
    return out


async def _stream_tts_with_words(text: str, voice: str, rate: str, mp3_path: Path) -> list[dict]:
    import edge_tts  # type: ignore

    comm = edge_tts.Communicate(text, voice, rate=rate)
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
    """Generates & caches MP3 + word timings with 4x retry on transient 1006 drops."""
    est_dur = max(2.2, len(text.split()) / 2.75)
    if not ENABLE_TTS:
        return None, est_dur, []

    try:
        import edge_tts  # type: ignore
    except ImportError:
        print("[TTS] edge-tts not installed -> rendering silent. Run: python -m pip install edge-tts")
        return None, est_dur, []

    AUDIO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(f"{TTS_VOICE}|{TTS_RATE}|{text}".encode("utf-8")).hexdigest()[:12]
    mp3_path = AUDIO_CACHE_DIR / f"{digest}.mp3"
    words_path = AUDIO_CACHE_DIR / f"{digest}.words.json"

    word_events: list[dict] = []
    if mp3_path.exists() and mp3_path.stat().st_size > 0:
        if words_path.exists():
            try:
                word_events = json.loads(words_path.read_text(encoding="utf-8"))
            except Exception:
                word_events = []
    else:
        succeeded = False
        for attempt in range(1, 5):
            try:
                # Prefer async streaming to capture exact WordBoundary timestamps
                try:
                    word_events = asyncio.run(_stream_tts_with_words(text, TTS_VOICE, TTS_RATE, mp3_path))
                except Exception:
                    if mp3_path.exists():
                        mp3_path.unlink(missing_ok=True)
                    edge_tts.Communicate(text, TTS_VOICE, rate=TTS_RATE).save_sync(str(mp3_path))
                    word_events = []

                if mp3_path.exists() and mp3_path.stat().st_size > 0:
                    if word_events:
                        words_path.write_text(json.dumps(word_events), encoding="utf-8")
                    succeeded = True
                    break
            except Exception as exc:
                if mp3_path.exists():
                    mp3_path.unlink(missing_ok=True)
                if attempt < 4:
                    print(f"[TTS] Drop on attempt {attempt}/4, retrying in {1.5 * attempt:.1f}s...")
                    time.sleep(1.5 * attempt)
                else:
                    print(f"[TTS] Failed after 4 attempts ({exc}) -> silent timing fallback.")
        if not succeeded:
            return None, est_dur, []

    dur = get_audio_duration(mp3_path)
    return mp3_path, (dur if dur is not None else est_dur), word_events


# =====================================================================
# MAIN 9:16 INSTAGRAM REEL SCENE
# =====================================================================
class ShootOnTheMoveReel(Scene):
    """Vertical 9:16 explainer: why just moving sideways (no turning) changes your aim."""

    def _run_beat(
        self,
        speech_text: str,
        accent: str,
        prev_sub: VGroup | None,
        visual_events: list[tuple[float, list, float]] | object = None,
        tail_pad: float = 0.25,
    ) -> VGroup:
        """
        Plays TTS audio, swaps synced Reels subtitle chunks, and fires visual
        animations concurrently on exact timestamps within the beat.

        visual_events: list of (start_sec, anims_list, run_time_sec)
                       OR a callable taking audio_dur -> list of events.
        """
        mp3_path, audio_dur, word_events = synthesize_tts(speech_text)
        if callable(visual_events):
            visual_events = visual_events(audio_dur)
        beat_start = float(getattr(self.renderer, "time", 0.0))
        if mp3_path is not None:
            self.add_sound(str(mp3_path))

        chunks = split_into_subtitle_chunks(speech_text, max_words=5)
        timed_chunks = _align_chunks_to_words(chunks, word_events, audio_dur)

        for chunk_text, st, en in timed_chunks:
            self._srt_entries.append((beat_start + st, beat_start + en, chunk_text))

        # Keep track of active subtitle mobject cleanly without overlapping events
        cur_sub: list[VGroup | None] = [prev_sub]
        # Remove previous beat's subtitle immediately when the new beat starts
        if prev_sub is not None:
            self.remove(prev_sub)
            cur_sub[0] = None

        # Pre-schedule subtitle mobjects onto an updater-free timeline via AnimationGroup!
        total_dur = max(audio_dur + tail_pad, 0.6)
        if visual_events:
            for st, _, rt in visual_events:
                total_dur = max(total_dur, st + rt + 0.05)

        # Build explicit discrete time points so visuals & subtitles run in perfect lockstep
        event_list: list[tuple[float, str, object]] = []
        for idx, (ch_text, st, en) in enumerate(timed_chunks):
            event_list.append((st, "sub", ch_text))
        if visual_events:
            for st, anims, rt in visual_events:
                event_list.append((st, "anim", (anims, rt)))
        event_list.sort(key=lambda x: x[0])

        # Execute timeline deterministically using exact elapsed tracking
        now = 0.0
        # Show first subtitle right away (at t = 0)
        if event_list and event_list[0][0] <= 0.05 and event_list[0][1] == "sub":
            sub_mob = make_subtitle_pill(str(event_list[0][2]), accent)
            self.add(sub_mob)
            cur_sub[0] = sub_mob
            event_list.pop(0)

        active_anims: list[tuple[float, float]] = []  # track end times if animations overlap

        i = 0
        while i < len(event_list):
            t_ev, kind, payload = event_list[i]
            if t_ev > now:
                self.wait(t_ev - now)
                now = t_ev

            # Swap subtitle instantly at exact spoken boundary (zero drift!)
            while i < len(event_list) and event_list[i][0] <= now + 1e-4:
                ekind = event_list[i][1]
                epayload = event_list[i][2]
                if ekind == "sub":
                    if cur_sub[0] is not None:
                        self.remove(cur_sub[0])
                    sub_mob = make_subtitle_pill(str(epayload), accent)
                    self.add(sub_mob)
                    cur_sub[0] = sub_mob
                elif ekind == "anim":
                    anims, rt = epayload  # type: ignore
                    # Determine next event time so we can interleave subtitle swaps DURING long anims!
                    next_sub_t = None
                    for j in range(i + 1, len(event_list)):
                        if event_list[j][1] == "sub":
                            next_sub_t = event_list[j][0]
                            break

                    if next_sub_t is not None and now < next_sub_t < now + rt - 0.05:
                        # Inject timed subtitle swaps right inside this single play() call!
                        sub_swaps = []
                        while True:
                            # Collect all subtitle changes that happen inside [now, now + rt)
                            found_j = None
                            for j in range(i + 1, len(event_list)):
                                if event_list[j][1] == "sub" and event_list[j][0] < now + rt - 0.02:
                                    found_j = j
                                    break
                            if found_j is None:
                                break
                            sub_swaps.append(event_list.pop(found_j))

                        t_rel_end = now + rt
                        sub_tracker = ValueTracker(0.0)
                        swap_state = {"cur": cur_sub[0], "idx": 0}

                        def _sub_updater(mob, _swaps=sub_swaps, _t0=now, _rt=rt, _st=swap_state):
                            t_cur = _t0 + mob.get_value() * _rt
                            k = _st["idx"]
                            while k < len(_swaps) and t_cur >= _swaps[k][0]:
                                new_m = make_subtitle_pill(str(_swaps[k][2]), accent)
                                if _st["cur"] is not None:
                                    _st["cur"].become(new_m)
                                else:
                                    self.add(new_m)
                                    _st["cur"] = new_m
                                k += 1
                            _st["idx"] = k

                        sub_tracker.add_updater(_sub_updater)
                        self.add(sub_tracker)
                        self.play(*anims, sub_tracker.animate.set_value(1.0), run_time=rt, rate_func=linear)
                        sub_tracker.clear_updaters()
                        self.remove(sub_tracker)
                        cur_sub[0] = swap_state["cur"]
                        now = t_rel_end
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
            lines.append(f"{_format_srt_time(st)} --> {_format_srt_time(max(st + 0.25, en))}")
            lines.append(txt)
            lines.append("")
        SRT_OUTPUT_PATH.write_text("\n".join(lines), encoding="utf-8")
        print(f"[SRT] Saved captions to {SRT_OUTPUT_PATH}")

    def construct(self):
        self.camera.background_color = BG_COLOR
        self._srt_entries: list[tuple[float, float, str]] = []

        # =================================================================
        # BEAT 1: SCROLL-STOPPING HOOK (MOVING TRAIN / STRAFE INTUITION)
        # =================================================================
        pbar = make_progress_bar(5, 0)
        self.add(pbar)

        hook_tag = Text("FTC PHYSICS", font_size=22, weight=BOLD, color=HIVE_AMBER).move_to(UP * 3.85)
        hook_title = Text(
            "Moving Sideways\nWithout Turning\nStill Misses!",
            font_size=50,
            weight=BOLD,
            color=TEXT_WHITE,
            line_spacing=0.95,
        ).move_to(UP * 2.25)

        # Mini animated demo: robot glides right with heading locked at 0 deg!
        demo_track = Line(np.array([-2.6, -0.55, 0.0]), np.array([2.6, -0.55, 0.0]), color="#334155", stroke_width=4)
        demo_hive_box = RoundedRectangle(
            width=0.95, height=0.38, corner_radius=0.08,
            fill_color=HIVE_AMBER, fill_opacity=0.28, stroke_color=HIVE_AMBER, stroke_width=3.2,
        ).move_to(np.array([-1.05, 0.65, 0.0]))
        demo_hive_lbl = Text("HIVE", font_size=16, weight=BOLD, color=HIVE_AMBER).next_to(demo_hive_box, UP, buff=0.10)

        lock_pill = VGroup(
            RoundedRectangle(
                width=3.35, height=0.58, corner_radius=0.14,
                fill_color=PANEL_BG, fill_opacity=0.95, stroke_color=ROBOT_BLUE, stroke_width=2.0,
            ),
            Text("Heading Locked: 0°", font_size=20, weight=BOLD, color=ROBOT_BLUE),
        ).move_to(np.array([0.0, -1.65, 0.0]))

        d_start = np.array([-1.55, -0.55, 0.0])
        d_robot, d_barrel = build_robot(d_start, side_sc=0.76, barrel_angle_rad=math.pi / 2)
        d_arr = safe_arrow(d_start + RIGHT * 0.55, d_start + RIGHT * 1.55, WHIP_PURPLE, stroke_width=5.0)
        d_vel_lbl = Text("driving →", font_size=18, weight=BOLD, color=WHIP_PURPLE).next_to(d_arr, DOWN, buff=0.10)

        hook_group = VGroup(hook_tag, hook_title, demo_track, demo_hive_box, demo_hive_lbl, lock_pill, d_robot, d_barrel, d_arr, d_vel_lbl)
        self.play(FadeIn(hook_tag), FadeIn(hook_title, shift=UP * 0.2), run_time=0.45)

        sub = self._run_beat(
            speech_text=(
                "Why does a robot miss the target just by moving sideways, "
                "even when it doesn't turn at all? "
                "It's just like throwing a ball inside a moving car."
            ),
            accent=HIVE_AMBER,
            prev_sub=None,
            visual_events=lambda d: [
                (0.0, [FadeIn(demo_track), FadeIn(demo_hive_box), FadeIn(demo_hive_lbl), FadeIn(d_robot), FadeIn(d_barrel), FadeIn(lock_pill)], 0.55),
                (max(0.60, d * 0.14), [GrowArrow(d_arr), FadeIn(d_vel_lbl)], 0.45),
                (max(1.15, d * 0.28), [VGroup(d_robot, d_barrel).animate.shift(RIGHT * 2.1), d_arr.animate.shift(RIGHT * 2.1), d_vel_lbl.animate.shift(RIGHT * 2.1)], 1.75),
            ],
        )

        self.play(FadeOut(hook_group), run_time=0.35)

        # =================================================================
        # BUILD 9:16 TOP-DOWN FIELD CANVAS (EXACT 1:1 METER SCALE)
        # =================================================================
        U_PER_M = 1.92
        VEC_SCALE = 0.34  # drawn meters per (m/s)
        FX_MIN, FX_MAX = -1.55, 1.75
        FY_MIN, FY_MAX = -0.45, 2.80
        FIELD_CENTER = np.array([-0.05, 0.96, 0.0])  # shifted slightly left for IG right icons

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

        hive_box = RoundedRectangle(
            width=0.92, height=0.42, corner_radius=0.08,
            fill_color=HIVE_AMBER, fill_opacity=0.28, stroke_color=HIVE_AMBER, stroke_width=3.6,
        ).move_to(hive_sc)
        hive_dot = Dot(hive_sc, radius=0.07, color=HIVE_AMBER)
        hive_lbl = Text("HIVE", font_size=21, weight=BOLD, color=HIVE_AMBER).next_to(hive_box, UP, buff=0.12)
        hive = VGroup(hive_box, hive_dot, hive_lbl)

        # Horizontal drive rail indicator
        drive_rail = DashedLine(p(-0.9, 0.0), p(1.3, 0.0), color="#334155", stroke_width=2.2, dash_length=0.12)
        drive_tag = Text("v_robot = 1.4 m/s →  (no spin)", font_size=19, weight=BOLD, color=WHIP_PURPLE).move_to(
            p(0.10, -0.34)
        )

        # =================================================================
        # BEAT 2: NAIVE SHOT — AIM STRAIGHT UP, BALL DRIFTS RIGHT & MISSES!
        # =================================================================
        pbar_2 = make_progress_bar(5, 1)
        title_2 = Text("1 · Aiming Straight at the Hive", font_size=29, weight=BOLD, color=INVALID_CORAL).move_to(UP * TITLE_Y)

        robot_2, barrel_2 = build_robot(launch_sc, side_sc=0.46 * U_PER_M, barrel_angle_rad=math.pi / 2, barrel_color=INVALID_CORAL)
        sight_line = DashedLine(launch_sc, hive_sc, color=INVALID_CORAL, stroke_width=2.4, dash_length=0.12)
        sight_tag = Text("2.4 m away\nbarrel aims\nstraight up", font_size=17, color=INVALID_CORAL).move_to(p(-0.68, 1.30))

        t_naive_tr = ValueTracker(0.0)
        ball_naive = Dot(launch_sc, radius=0.13, color=INVALID_CORAL).set_z_index(8)

        # Synced position updaters (only move existing Mobjects — super fast!)
        def _upd_robot_2(mob):
            mob.move_to(p(V_ROBOT_X * t_naive_tr.get_value(), 0.0))

        def _upd_ball_2(mob):
            t = t_naive_tr.get_value()
            mob.move_to(p(V_NAIVE_WORLD[0] * t, V_NAIVE_WORLD[1] * t))

        trail_naive = TracedPath(
            ball_naive.get_center,
            stroke_color=INVALID_CORAL,
            stroke_width=5.0,
            stroke_opacity=0.88,
        )

        # Vertical dashed link showing the ball stays RIGHT ABOVE the robot!
        v_link = DashedLine(launch_sc, launch_sc, color=WHIP_PURPLE, stroke_width=1.8, dash_length=0.08)

        def _upd_link(mob):
            t = t_naive_tr.get_value()
            bot = p(V_ROBOT_X * t, 0.0)
            top = p(V_NAIVE_WORLD[0] * t, V_NAIVE_WORLD[1] * t)
            if float(np.linalg.norm(top - bot)) > 0.08:
                mob.put_start_and_end_on(bot, top)

        miss_x = Cross(Square(side_length=0.42), stroke_color=INVALID_CORAL, stroke_width=5.0).move_to(miss_sc)
        miss_lbl = Text("MISS!\n+67 cm", font_size=21, weight=BOLD, color=INVALID_CORAL).next_to(miss_x, UP, buff=0.12)
        miss_gap_line = DoubleArrow(
            hive_sc + RIGHT * 0.48, miss_sc + LEFT * 0.22,
            buff=0.0, color=INVALID_CORAL, stroke_width=3.2, tip_length=0.16,
        )

        self.play(
            ReplacementTransform(pbar, pbar_2),
            FadeIn(plane), FadeIn(field_border), FadeIn(hive), FadeIn(title_2),
            FadeIn(drive_rail), FadeIn(drive_tag),
            FadeIn(robot_2), FadeIn(barrel_2), FadeIn(sight_line), FadeIn(sight_tag),
            run_time=0.55,
        )
        pbar = pbar_2

        robot_2_grp = VGroup(robot_2, barrel_2)
        robot_2_grp.add_updater(_upd_robot_2)
        ball_naive.add_updater(_upd_ball_2)
        v_link.add_updater(_upd_link)
        self.add(v_link, trail_naive, ball_naive)

        sub = self._run_beat(
            speech_text=(
                "Here, our robot slides right at one point four meters per second, facing straight ahead. "
                "When it shoots straight at the Hive, the ball carries that sideways motion. "
                "It stays directly above the robot—and misses by sixty-seven centimeters."
            ),
            accent=INVALID_CORAL,
            prev_sub=sub,
            visual_events=lambda d: [
                (max(0.35, d * 0.36), [t_naive_tr.animate.set_value(T_NAIVE)], max(1.6, d * 0.28)),
                (max(2.40, d * 0.68), [FadeIn(miss_x), FadeIn(miss_lbl, shift=UP * 0.10), GrowArrow(miss_gap_line)], 0.55),
            ],
        )

        # Freeze updaters IMMEDIATELY after Beat 2 finishes!
        robot_2_grp.clear_updaters()
        ball_naive.clear_updaters()
        v_link.clear_updaters()
        trail_naive.clear_updaters()

        # =================================================================
        # BEAT 3: WHY IT HAPPENS — TIP-TO-TAIL VELOCITY ADDITION
        # =================================================================
        pbar_3 = make_progress_bar(5, 2)
        title_3 = Text("2 · Speeds Add Tip-to-Tail", font_size=29, weight=BOLD, color=WHIP_PURPLE).move_to(UP * TITLE_Y)

        # Reset robot visually to launch_sc (semi-dimmed) so triangle pops cleanly
        robot_3, barrel_3 = build_robot(launch_sc, side_sc=0.46 * U_PER_M, barrel_angle_rad=math.pi / 2, barrel_color=OPTIMAL_GOLD, fill_opacity=0.45)

        sc_f = VEC_SCALE * U_PER_M
        v_n_shot_end = launch_sc + np.array([V_NAIVE_REL[0], V_NAIVE_REL[1], 0.0]) * sc_f
        v_n_world_end = v_n_shot_end + np.array([V_ROBOT_X, 0.0, 0.0]) * sc_f

        arr_shot_n = safe_arrow(launch_sc, v_n_shot_end, OPTIMAL_GOLD, stroke_width=6.0, tip_length=0.26)
        arr_vr_n = safe_arrow(v_n_shot_end, v_n_world_end, WHIP_PURPLE, stroke_width=6.0, tip_length=0.24)
        arr_act_n = safe_arrow(launch_sc, v_n_world_end, INVALID_CORAL, stroke_width=6.0, tip_length=0.26)
        guide_miss = DashedLine(v_n_world_end, miss_sc, color=INVALID_CORAL, stroke_width=2.4, dash_length=0.10)

        lbl_shot_n = Text("v_shot\n5.0 m/s", font_size=19, weight=BOLD, color=OPTIMAL_GOLD).next_to(
            (launch_sc + v_n_shot_end) * 0.5, LEFT, buff=0.16
        )
        lbl_vr_n = Text("+ v_robot\n1.4 m/s →", font_size=19, weight=BOLD, color=WHIP_PURPLE).next_to(
            (v_n_shot_end + v_n_world_end) * 0.5, UP, buff=0.14
        )
        lbl_act_n = Text("v_actual\n(+15.6°)", font_size=19, weight=BOLD, color=INVALID_CORAL).next_to(
            (launch_sc + v_n_world_end) * 0.5 + RIGHT * 0.35, RIGHT, buff=0.14
        )

        eq_bad = VGroup(
            Text("v_shot", font_size=22, weight=BOLD, color=OPTIMAL_GOLD),
            Text("+", font_size=22, color=TEXT_WHITE),
            Text("v_robot", font_size=22, weight=BOLD, color=WHIP_PURPLE),
            Text("=", font_size=22, color=TEXT_WHITE),
            Text("v_actual", font_size=22, weight=BOLD, color=INVALID_CORAL),
        ).arrange(RIGHT, buff=0.12)
        eq_bad_box = SurroundingRectangle(
            eq_bad, buff=0.18, corner_radius=0.12,
            fill_color=PANEL_BG, fill_opacity=0.96, stroke_color=INVALID_CORAL, stroke_width=2.2,
        )
        eq_bad_grp = VGroup(eq_bad_box, eq_bad).move_to(p(0.10, -0.34))

        self.play(
            ReplacementTransform(pbar, pbar_3),
            FadeOut(title_2), FadeIn(title_3),
            FadeOut(robot_2_grp), FadeOut(ball_naive), FadeOut(trail_naive), FadeOut(v_link),
            FadeOut(sight_line), FadeOut(sight_tag), FadeOut(miss_gap_line), FadeOut(drive_tag),
            FadeIn(robot_3), FadeIn(barrel_3),
            run_time=0.45,
        )
        pbar = pbar_3

        sub = self._run_beat(
            speech_text=(
                "Here's why: velocities add tip to tail. "
                "Your barrel fires straight up, your robot shoves the ball right, "
                "so the true path tilts fifteen point six degrees off target."
            ),
            accent=WHIP_PURPLE,
            prev_sub=sub,
            visual_events=lambda d: [
                (max(0.15, d * 0.20), [GrowArrow(arr_shot_n), FadeIn(lbl_shot_n)], 0.65),
                (max(0.95, d * 0.42), [GrowArrow(arr_vr_n), FadeIn(lbl_vr_n)], 0.65),
                (max(1.75, d * 0.64), [GrowArrow(arr_act_n), FadeIn(lbl_act_n), Create(guide_miss), FadeIn(eq_bad_grp)], 0.80),
            ],
        )

        # =================================================================
        # BEAT 4: THE FIX — AIM 16.3° LEFT & HIT DEAD CENTER!
        # =================================================================
        pbar_4 = make_progress_bar(5, 3)
        title_4 = Text("3 · Aim Left to Cancel Drift", font_size=29, weight=BOLD, color=VALID_TEAL).move_to(UP * TITLE_Y)

        fix_barrel_rad = math.pi / 2 + math.radians(AIM_LEFT_DEG)
        robot_4, barrel_4 = build_robot(launch_sc, side_sc=0.46 * U_PER_M, barrel_angle_rad=fix_barrel_rad, barrel_color=OPTIMAL_GOLD)

        v_f_shot_end = launch_sc + np.array([V_FIX_REL[0], V_FIX_REL[1], 0.0]) * sc_f
        v_f_world_end = v_f_shot_end + np.array([V_ROBOT_X, 0.0, 0.0]) * sc_f  # right on straight-up Y axis!

        arr_shot_f = safe_arrow(launch_sc, v_f_shot_end, OPTIMAL_GOLD, stroke_width=6.0, tip_length=0.26)
        arr_vr_f = safe_arrow(v_f_shot_end, v_f_world_end, WHIP_PURPLE, stroke_width=6.0, tip_length=0.24)
        arr_req_f = safe_arrow(launch_sc, v_f_world_end, VALID_TEAL, stroke_width=6.2, tip_length=0.26)
        guide_hit = DashedLine(v_f_world_end, hive_sc, color=VALID_TEAL, stroke_width=2.4, dash_length=0.10)

        lbl_shot_f = Text("aim 16.3°\nLEFT", font_size=18, weight=BOLD, color=OPTIMAL_GOLD).next_to(
            (launch_sc + v_f_shot_end) * 0.5, LEFT, buff=0.14
        )
        lbl_vr_f = Text("+1.4 m/s →", font_size=18, weight=BOLD, color=WHIP_PURPLE).next_to(
            (v_f_shot_end + v_f_world_end) * 0.5, UP, buff=0.12
        )
        lbl_cancel = Text("x = 0!", font_size=20, weight=BOLD, color=VALID_TEAL).next_to(
            v_f_world_end, RIGHT, buff=0.14
        )

        # Dual synchronized race: coral (naive) vs gold (fixed) — exact relative physics!
        t_race_tr = ValueTracker(0.0)
        b_coral = Dot(launch_sc, radius=0.115, color=INVALID_CORAL).set_z_index(8)
        b_gold = Dot(launch_sc, radius=0.13, color=OPTIMAL_GOLD).set_z_index(9)

        def _upd_robot_4(mob):
            mob.move_to(p(V_ROBOT_X * t_race_tr.get_value(), 0.0))

        def _upd_coral_4(mob):
            t = min(T_NAIVE, t_race_tr.get_value())
            mob.move_to(p(V_NAIVE_WORLD[0] * t, V_NAIVE_WORLD[1] * t))

        def _upd_gold_4(mob):
            t = min(T_FIX, t_race_tr.get_value())
            mob.move_to(p(V_FIX_WORLD[0] * t, V_FIX_WORLD[1] * t))

        tr_coral = TracedPath(b_coral.get_center, stroke_color=INVALID_CORAL, stroke_width=4.2, stroke_opacity=0.65)
        tr_gold = TracedPath(b_gold.get_center, stroke_color=VALID_TEAL, stroke_width=5.4, stroke_opacity=0.92)

        score_lbl = Text("SCORE!", font_size=24, weight=BOLD, color=VALID_TEAL).next_to(hive_box, UP, buff=0.46)
        eq_good = VGroup(
            Text("-1.4", font_size=22, weight=BOLD, color=OPTIMAL_GOLD),
            Text("+", font_size=22, color=TEXT_WHITE),
            Text("1.4", font_size=22, weight=BOLD, color=WHIP_PURPLE),
            Text("=", font_size=22, color=TEXT_WHITE),
            Text("0 drift", font_size=22, weight=BOLD, color=VALID_TEAL),
        ).arrange(RIGHT, buff=0.12)
        eq_good_box = SurroundingRectangle(
            eq_good, buff=0.18, corner_radius=0.12,
            fill_color=PANEL_BG, fill_opacity=0.96, stroke_color=VALID_TEAL, stroke_width=2.2,
        )
        eq_good_grp = VGroup(eq_good_box, eq_good).move_to(p(0.10, -0.34))

        self.play(
            ReplacementTransform(pbar, pbar_4),
            FadeOut(title_3), FadeIn(title_4),
            FadeOut(arr_shot_n), FadeOut(arr_vr_n), FadeOut(arr_act_n), FadeOut(guide_miss),
            FadeOut(lbl_shot_n), FadeOut(lbl_vr_n), FadeOut(lbl_act_n), FadeOut(eq_bad_grp),
            FadeOut(robot_3), FadeOut(barrel_3), FadeOut(miss_x), FadeOut(miss_lbl),
            FadeIn(robot_4), FadeIn(barrel_4), FadeIn(eq_good_grp),
            run_time=0.50,
        )
        pbar = pbar_4

        robot_4_grp = VGroup(robot_4, barrel_4)
        vec_fix_grp = VGroup(arr_shot_f, arr_vr_f, arr_req_f, guide_hit, lbl_shot_f, lbl_vr_f, lbl_cancel)

        # Attach synchronized race updaters (balls stay neatly at launch_sc until t_race_tr moves)
        robot_4_grp.add_updater(_upd_robot_4)
        b_coral.add_updater(_upd_coral_4)
        b_gold.add_updater(_upd_gold_4)
        self.add(tr_coral, tr_gold, b_coral, b_gold)

        sub = self._run_beat(
            speech_text=(
                "The fix is simple: aim behind your motion. "
                "At the exact same five meters per second exit speed, aiming sixteen degrees left cancels the drift. "
                "Coral misses—gold flies dead straight into the Hive."
            ),
            accent=VALID_TEAL,
            prev_sub=sub,
            visual_events=lambda d: [
                (max(0.10, d * 0.14), [GrowArrow(arr_shot_f), FadeIn(lbl_shot_f)], 0.55),
                (max(0.75, d * 0.30), [GrowArrow(arr_vr_f), FadeIn(lbl_vr_f)], 0.55),
                (max(1.40, d * 0.44), [GrowArrow(arr_req_f), FadeIn(lbl_cancel), Create(guide_hit)], 0.60),
                (max(2.15, d * 0.56), [FadeOut(vec_fix_grp)], 0.28),
                (max(2.50, d * 0.61), [t_race_tr.animate.set_value(T_FIX)], min(1.65, max(1.05, d * 0.17))),
                (max(4.05, d * 0.81), [Indicate(hive_box, color=VALID_TEAL, scale_factor=1.22), FadeIn(score_lbl, scale=0.85), FadeIn(miss_x)], 0.55),
            ],
        )

        robot_4_grp.clear_updaters()
        b_coral.clear_updaters()
        b_gold.clear_updaters()
        tr_coral.clear_updaters()
        tr_gold.clear_updaters()

        # =================================================================
        # BEAT 5: CLEAN SAVEABLE SUMMARY CARD
        # =================================================================
        pbar_5 = make_progress_bar(5, 4)
        overlay = Rectangle(
            width=9.2, height=16.2,
            fill_color=BG_COLOR, fill_opacity=0.97, stroke_width=0,
        ).set_z_index(10)

        sum_hdr = Text("Save This Rule", font_size=36, weight=BOLD, color=TEXT_WHITE).move_to(UP * 3.85).set_z_index(11)

        eq_card = VGroup(
            RoundedRectangle(
                width=6.95, height=1.55, corner_radius=0.22,
                fill_color=PANEL_BG, fill_opacity=0.98, stroke_color=VALID_TEAL, stroke_width=3.2,
            ),
            VGroup(
                Text("Aim = Target − Robot", font_size=36, weight=BOLD, color=OPTIMAL_GOLD),
                Text("v_shot  =  v_req  −  v_robot", font_size=24, color=VALID_TEAL),
            ).arrange(DOWN, buff=0.14),
        ).move_to(UP * 2.10).set_z_index(11)

        bullets_card = make_reel_card(
            "3 Takeaways",
            [
                "1.  Ball keeps your robot's speed",
                "2.  No turning needed to miss!",
                "3.  Cancel drift: -1.4 + 1.4 = 0",
            ],
            accent=WHIP_PURPLE,
            width=6.95,
            heading_size=26,
            body_size=23,
            line_colors=[TEXT_WHITE, INVALID_CORAL, VALID_TEAL],
        ).move_to(DOWN * 0.25).set_z_index(11)

        footer = Text(
            "Shoot-on-the-Move  •  FTC Physics",
            font_size=21, weight=BOLD, color=MUTED_SLATE,
        ).move_to(DOWN * 1.95).set_z_index(11)

        self.play(
            ReplacementTransform(pbar, pbar_5),
            FadeIn(overlay),
            FadeIn(sum_hdr, shift=DOWN * 0.15),
            FadeIn(eq_card, scale=0.94),
            FadeIn(bullets_card, shift=UP * 0.20),
            FadeIn(footer),
            run_time=0.55,
        )

        sub = self._run_beat(
            speech_text=(
                "One rule to remember: aim equals target velocity minus robot velocity. "
                "Even without turning, moving always changes your shot."
            ),
            accent=VALID_TEAL,
            prev_sub=sub,
            tail_pad=0.65,
        )
        self.wait(0.6)
        self._export_srt()
