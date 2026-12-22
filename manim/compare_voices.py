"""
compare_voices.py
-----------------
Audition your 5 selected edge-tts English voices AND compare realistic pause
strategies (natural untouched, sentence-by-sentence varied pauses, smooth
crossfaded trim), calm baritone speed/pitch tweaks, and an optional soft bed.

Uses the same stack as shoot_on_the_move_reel_v3.py (edge-tts + PyAV + NumPy + wave).
Note: edge-tts (latest 7.4.2) does not accept custom SSML <break> tags, so
controlled pauses are built via sentence-by-sentence stitching.

Outputs:
    - voice_comparison.wav        (single stitched WAV with soft chime dividers)
    - voice_comparison_map.txt    (MM:SS.s timestamps + exact copy-paste settings)
    - voice_samples/*.wav         (individual clips for side-by-side looping)

Usage (PowerShell):
    # 1. Compare all 5 voices untouched (natural pauses, zero internal cutting):
    python compare_voices.py --mode voices

    # 2. Compare pause modes, calm speed, pitch & ambient bed on your chosen voice:
    python compare_voices.py --mode params --voice en-US-ChristopherNeural

    # 3. Test short Deadwheel-style fragments:
    python compare_voices.py --mode both --script punchy

    # 4. Run all clips with a subtle ambient room tone or soft pad underneath:
    python compare_voices.py --mode voices --bed room_tone
    python compare_voices.py --mode voices --bed soft_pad
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import av
import edge_tts
import numpy as np


# =====================================================================
# TEST SETTINGS
# =====================================================================
SAMPLE_RATE = 24000
CACHE_DIR = Path("voice_compare_cache")
SAMPLES_DIR = Path("voice_samples")
COMBINED_WAV = Path("voice_comparison.wav")
MAP_TXT = Path("voice_comparison_map.txt")

# Scripts as (sentence_text, pause_after_ms) for deliberate varied pauses.
# Ellipsis "..." on clause 3 keeps forward intonation into the reveal.
SCRIPTS: dict[str, tuple[str, list[tuple[str, int]]]] = {
    "original": (
        (
            "Why do robots miss sideways even without turning? "
            "Just like throwing a ball in a moving car. "
            "Slide right at 1.4 meters per second—and you miss by 67 centimeters."
        ),
        [
            ("Why do robots miss sideways even without turning?", 480),
            ("Just like throwing a ball in a moving car.", 340),
            ("Slide right at 1.4 meters per second...", 360),
            ("and you miss by 67 centimeters.", 0),
        ],
    ),
    "punchy": (
        "Drive right. Shoot straight. The ball drifts with you. 67 centimeters off.",
        [
            ("Drive right.", 220),
            ("Shoot straight.", 340),
            ("The ball drifts with you.", 380),
            ("67 centimeters off.", 0),
        ],
    ),
}

# Loudness normalization (applied per FULL stitched clip, preserving phrasing dynamics)
NORMALIZE_LOUDNESS = True
TARGET_RMS = 0.11       # ~ -19 dBFS active speech RMS
MAX_PEAK = 0.90         # ~ -0.9 dBFS peak ceiling

# Networking safety to avoid Microsoft Edge 1006 WebSocket drops
REQUEST_GAP_SEC = 0.65
MAX_RETRIES = 4


@dataclass(frozen=True)
class VoicePreset:
    label: str
    voice: str
    rate: str = "+0%"
    pitch: str = "+0Hz"
    volume: str = "+0%"
    # pause_mode:
    #   "natural"   -> single edge-tts call, NO internal silence cuts (default)
    #   "sentence"  -> synthesize per sentence + edge-only trim + varied punctuation pauses
    #   "crossfade" -> single call + gentle internal trim WITH 15 ms cosine crossfade
    pause_mode: str = "natural"
    pause_scale: float = 1.0         # scales sentence-mode pauses (e.g. 0.78 tighter, 1.25 breathing)
    silence_max_ms: int = 420        # only used when pause_mode="crossfade"
    silence_keep_ms: int = 220       # only used when pause_mode="crossfade"
    thresh_ratio: float = 0.012      # low threshold protects soft tails & breaths
    bed_override: str | None = None  # optional per-preset bed: "none", "room_tone", "soft_pad"


# Stage 1: Your 5 selected voices locked to identical, untrimmed settings
VOICE_SHOOTOUT: list[VoicePreset] = [
    VoicePreset("ChristopherNeural", "en-US-ChristopherNeural"),
    VoicePreset("AndrewMultilingualNeural", "en-US-AndrewMultilingualNeural"),
    VoicePreset("BrianMultilingualNeural", "en-US-BrianMultilingualNeural"),
    VoicePreset("SteffanNeural", "en-US-SteffanNeural"),
    VoicePreset("EricNeural", "en-US-EricNeural"),
]


# Stage 2: Realistic pause, speed, pitch, and ambient-bed sweep on your chosen voice
def build_param_sweep(voice: str) -> list[VoicePreset]:
    return [
        # 1. Baseline untouched single call (zero internal trimming)
        VoicePreset(
            "P1_Natural_0pct_0Hz",
            voice,
            rate="+0%",
            pitch="+0Hz",
            pause_mode="natural",
        ),
        # 2. Sentence-by-sentence with varied punctuation pauses (?, ., ...)
        VoicePreset(
            "P2_Sentence_0pct_0Hz",
            voice,
            rate="+0%",
            pitch="+0Hz",
            pause_mode="sentence",
            pause_scale=1.0,
        ),
        # 3. Calm baritone explainer (slight speed + -6Hz warmth + natural varied pauses)
        VoicePreset(
            "P3_CalmBaritone_+2pct_-6Hz",
            voice,
            rate="+2%",
            pitch="-6Hz",
            pause_mode="sentence",
            pause_scale=1.0,
        ),
        # 4. Slightly tighter Reels pacing (still preserves full breaths & tails)
        VoicePreset(
            "P4_TightReels_+4pct_-6Hz",
            voice,
            rate="+4%",
            pitch="-6Hz",
            pause_mode="sentence",
            pause_scale=0.78,
        ),
        # 5. Longer "thinking" pauses + deeper tone
        VoicePreset(
            "P5_Breathing_+0pct_-8Hz",
            voice,
            rate="+0%",
            pitch="-8Hz",
            pause_mode="sentence",
            pause_scale=1.25,
        ),
        # 6. Gentle crossfaded internal trim (contrast vs old harsh hard cut)
        VoicePreset(
            "P6_SoftCrossfade_+6pct_-6Hz",
            voice,
            rate="+6%",
            pitch="-6Hz",
            pause_mode="crossfade",
            silence_max_ms=420,
            silence_keep_ms=220,
            thresh_ratio=0.012,
        ),
        # 7. Same calm baritone preset WITH subtle music-style pad underneath
        VoicePreset(
            "P7_WithSoftPad_+2pct_-6Hz",
            voice,
            rate="+2%",
            pitch="-6Hz",
            pause_mode="sentence",
            pause_scale=1.0,
            bed_override="soft_pad",
        ),
    ]


# =====================================================================
# TTS FETCH & CACHING
# =====================================================================
def fetch_mp3(preset: VoicePreset, text: str) -> tuple[Path | None, bool]:
    """Downloads and caches the raw MP3 (independent of pause/bed post-processing)."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = f"raw|{preset.voice}|{preset.rate}|{preset.pitch}|{preset.volume}|{text}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:14]
    mp3_path = CACHE_DIR / f"{digest}.mp3"

    if mp3_path.exists() and mp3_path.stat().st_size > 0:
        return mp3_path, True  # cache hit

    async def _save() -> None:
        comm = edge_tts.Communicate(
            text=text,
            voice=preset.voice,
            rate=preset.rate,
            volume=preset.volume,
            pitch=preset.pitch,
        )
        await comm.save(str(mp3_path))

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            asyncio.run(_save())
            if mp3_path.exists() and mp3_path.stat().st_size > 0:
                return mp3_path, False
        except Exception as exc:
            if mp3_path.exists():
                mp3_path.unlink(missing_ok=True)
            if attempt < MAX_RETRIES:
                wait_s = 1.5 * attempt
                print(f"    [retry {attempt}/{MAX_RETRIES}] {exc} -> waiting {wait_s:.1f}s")
                time.sleep(wait_s)
            else:
                print(f"    [FAILED] Skipping chunk: {exc}")
    return None, False


def decode_mp3_to_pcm(mp3_path: Path, target_sr: int = SAMPLE_RATE) -> np.ndarray:
    """Decodes MP3 to mono int16 PCM using PyAV (bundled with Manim)."""
    resampler = av.audio.resampler.AudioResampler(
        format="s16", layout="mono", rate=target_sr
    )
    chunks: list[np.ndarray] = []
    with av.open(str(mp3_path)) as container:
        for frame in container.decode(audio=0):
            for rf in resampler.resample(frame):
                chunks.append(rf.to_ndarray().reshape(-1))
    for rf in resampler.resample(None):
        chunks.append(rf.to_ndarray().reshape(-1))
    return (
        np.concatenate(chunks).astype(np.int16)
        if chunks
        else np.zeros(0, dtype=np.int16)
    )


# =====================================================================
# GENTLE AUDIO PROCESSING (NO HARD DIGITAL CUTS)
# =====================================================================
def apply_edge_fades(
    pcm: np.ndarray,
    sample_rate: int = SAMPLE_RATE,
    fade_in_ms: int = 12,
    fade_out_ms: int = 25,
) -> np.ndarray:
    """Smooth raised-cosine fade-in/out on clip edges to eliminate clicks."""
    out = pcm.copy()
    if out.size < 8:
        return out
    fi = min(out.size // 4, int(sample_rate * fade_in_ms / 1000))
    fo = min(out.size // 4, int(sample_rate * fade_out_ms / 1000))
    if fi > 1:
        ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fi, dtype=np.float32)))
        out[:fi] = np.round(out[:fi].astype(np.float32) * ramp).astype(np.int16)
    if fo > 1:
        ramp = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fo, dtype=np.float32)))
        out[-fo:] = np.round(out[-fo:].astype(np.float32) * ramp).astype(np.int16)
    return out


def trim_edges_only(
    pcm: np.ndarray,
    sample_rate: int = SAMPLE_RATE,
    lead_keep_ms: int = 35,
    trail_keep_ms: int = 90,
    thresh_ratio: float = 0.008,
) -> np.ndarray:
    """
    Trims ONLY outer dead padding around a clip—never touches internal pauses,
    quiet consonant releases, or subtle breaths.
    """
    n = int(pcm.shape[0])
    win = max(1, int(sample_rate * 0.010))
    n_frames = n // win
    if n_frames == 0:
        return apply_edge_fades(pcm, sample_rate)

    reshaped = pcm[: n_frames * win].reshape(n_frames, win).astype(np.float32)
    rms = np.sqrt(np.mean(reshaped * reshaped, axis=1))
    peak = float(np.max(np.abs(pcm.astype(np.float32))))
    thresh = max(60.0, thresh_ratio * peak)
    active_idx = np.flatnonzero(rms >= thresh)
    if active_idx.size == 0:
        return apply_edge_fades(pcm, sample_rate)

    s = max(0, int(active_idx[0]) * win - int(sample_rate * lead_keep_ms / 1000))
    e = min(n, (int(active_idx[-1]) + 1) * win + int(sample_rate * trail_keep_ms / 1000))
    trimmed = pcm[s:e]
    if trimmed.size < int(sample_rate * 0.15):
        return apply_edge_fades(pcm, sample_rate)
    return apply_edge_fades(trimmed, sample_rate)


def trim_internal_with_crossfade(
    pcm: np.ndarray,
    sample_rate: int,
    max_pause_ms: int,
    keep_pause_ms: int,
    thresh_ratio: float,
    crossfade_ms: int = 15,
) -> np.ndarray:
    """
    Gentle internal pause compressor that crossfades every splice point instead
    of cutting hard digital jumps out of keep_mask.
    """
    n = int(pcm.shape[0])
    win = max(1, int(sample_rate * 0.010))
    n_frames = n // win
    if n_frames == 0:
        return trim_edges_only(pcm, sample_rate)

    reshaped = pcm[: n_frames * win].reshape(n_frames, win).astype(np.float32)
    rms = np.sqrt(np.mean(reshaped * reshaped, axis=1))
    peak = float(np.max(np.abs(pcm.astype(np.float32))))
    thresh = max(90.0, thresh_ratio * peak)
    silent = rms < thresh

    max_pause_frames = max(4, max_pause_ms // 10)
    keep_pause_frames = max(4, keep_pause_ms // 10)
    min_cut_samples = int(sample_rate * 0.025)

    cuts: list[tuple[int, int]] = []
    i = 0
    while i < n_frames:
        if not silent[i]:
            i += 1
            continue
        j = i
        while j < n_frames and silent[j]:
            j += 1
        run_len = j - i
        if i > 0 and j < n_frames and run_len > max_pause_frames:
            left_keep = keep_pause_frames // 2
            right_keep = keep_pause_frames - left_keep
            c0 = (i + left_keep) * win
            c1 = (j - right_keep) * win
            if c1 - c0 > min_cut_samples:
                cuts.append((c0, c1))
        i = j

    if not cuts:
        return trim_edges_only(pcm, sample_rate)

    chunks: list[np.ndarray] = []
    pos = 0
    for c0, c1 in cuts:
        if c0 > pos:
            chunks.append(pcm[pos:c0].copy())
        pos = c1
    if pos < n:
        chunks.append(pcm[pos:].copy())

    out = chunks[0]
    for seg in chunks[1:]:
        fade_len = min(
            int(sample_rate * crossfade_ms / 1000),
            out.size // 4,
            seg.size // 4,
        )
        if fade_len > 1:
            t = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
            w_out = 0.5 * (1.0 + np.cos(np.pi * t))
            w_in = 0.5 * (1.0 - np.cos(np.pi * t))
            blended = (
                out[-fade_len:].astype(np.float32) * w_out
                + seg[:fade_len].astype(np.float32) * w_in
            )
            out = np.concatenate([
                out[:-fade_len],
                np.clip(np.round(blended), -32768, 32767).astype(np.int16),
                seg[fade_len:],
            ])
        else:
            out = np.concatenate([out, seg])

    return trim_edges_only(out, sample_rate)


def normalize_pcm(pcm: np.ndarray) -> np.ndarray:
    """Matches active-speech RMS across different voices for a fair A/B test."""
    if not NORMALIZE_LOUDNESS or pcm.size == 0:
        return pcm
    x = pcm.astype(np.float32) / 32768.0
    abs_x = np.abs(x)
    active = x[abs_x > 0.015]
    rms = (
        float(np.sqrt(np.mean(active * active)))
        if active.size > 100
        else float(np.sqrt(np.mean(x * x)))
    )
    if rms < 1e-5:
        return pcm
    gain = TARGET_RMS / rms
    peak = float(np.max(abs_x))
    if peak * gain > MAX_PEAK:
        gain = MAX_PEAK / peak
    return np.clip(np.round(x * gain * 32767.0), -32768, 32767).astype(np.int16)


def apply_ambient_bed(
    pcm: np.ndarray,
    bed_mode: str,
    sample_rate: int = SAMPLE_RATE,
) -> np.ndarray:
    """
    Fills dead digital zeros with either subtle room tone or a very quiet warm
    ambient chord pad (~23 dB below speech) to mimic a real Reels backing track.
    """
    if bed_mode == "none" or pcm.size == 0:
        return pcm

    n = pcm.size
    x = pcm.astype(np.float32) / 32768.0
    t = np.arange(n, dtype=np.float32) / sample_rate

    if bed_mode == "room_tone":
        rng = np.random.default_rng(42)
        noise = rng.standard_normal(n).astype(np.float32)
        kernel = np.hanning(17).astype(np.float32)
        kernel /= float(np.sum(kernel))
        bed = np.convolve(noise, kernel, mode="same")
        bed_rms = float(np.sqrt(np.mean(bed * bed))) + 1e-8
        bed *= 0.0040 / bed_rms  # subtle room air (~ -48 dBFS)
    elif bed_mode == "soft_pad":
        # Warm low-register A-add9 chord with gentle swell
        chord = (
            0.40 * np.sin(2.0 * np.pi * 110.00 * t)
            + 0.28 * np.sin(2.0 * np.pi * 164.81 * t)
            + 0.18 * np.sin(2.0 * np.pi * 246.94 * t)
            + 0.14 * np.sin(2.0 * np.pi * 277.18 * t)
        )
        swell = 0.85 + 0.15 * np.sin(2.0 * np.pi * 0.22 * t)
        bed = (chord * swell).astype(np.float32)
        bed_rms = float(np.sqrt(np.mean(bed * bed))) + 1e-8
        bed *= (TARGET_RMS * 0.070) / bed_rms  # ~ -23 dB under speech
    else:
        return pcm

    # Smooth bed fade-in/out so it never pops
    fi = min(n // 4, int(sample_rate * 0.20))
    fo = min(n // 4, int(sample_rate * 0.40))
    if fi > 1:
        bed[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)
    if fo > 1:
        bed[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)

    mixed = np.clip(x + bed, -MAX_PEAK, MAX_PEAK)
    return np.clip(np.round(mixed * 32767.0), -32768, 32767).astype(np.int16)


def make_divider(sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Soft chime flanked by silence so each clip boundary is obvious by ear."""
    gap_before = np.zeros(int(sample_rate * 0.45), dtype=np.int16)
    gap_after = np.zeros(int(sample_rate * 0.50), dtype=np.int16)

    dur = 0.14
    t = np.arange(int(sample_rate * dur), dtype=np.float32) / sample_rate
    env = np.hanning(t.size).astype(np.float32)
    tone = 0.12 * env * (
        0.7 * np.sin(2 * np.pi * 523.25 * t) + 0.3 * np.sin(2 * np.pi * 783.99 * t)
    )
    chime = np.clip(np.round(tone * 32767.0), -32768, 32767).astype(np.int16)
    return np.concatenate([gap_before, chime, gap_after])


def write_wav(path: Path, pcm: np.ndarray, sample_rate: int = SAMPLE_RATE) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())


def fmt_ts(sec: float) -> str:
    m, s = divmod(sec, 60.0)
    return f"{int(m):02d}:{s:04.1f}"


# =====================================================================
# SYNTHESIZE A FULL PRESET
# =====================================================================
def render_preset(
    preset: VoicePreset,
    full_text: str,
    segments: list[tuple[str, int]],
    default_bed: str,
) -> tuple[np.ndarray | None, float, bool]:
    """Returns (final_pcm, raw_dur_sec, made_network_call)."""
    made_network_call = False

    if preset.pause_mode == "sentence":
        pieces: list[np.ndarray] = []
        raw_samples = 0
        for seg_idx, (seg_text, pause_ms) in enumerate(segments):
            mp3_path, was_cached = fetch_mp3(preset, seg_text)
            if not was_cached:
                made_network_call = True
                if seg_idx < len(segments) - 1:
                    time.sleep(REQUEST_GAP_SEC)
            if mp3_path is None:
                return None, 0.0, made_network_call
            seg_pcm = decode_mp3_to_pcm(mp3_path)
            raw_samples += seg_pcm.size
            pieces.append(trim_edges_only(seg_pcm, SAMPLE_RATE))
            if pause_ms > 0:
                gap_samples = int(SAMPLE_RATE * (pause_ms * preset.pause_scale) / 1000.0)
                pieces.append(np.zeros(gap_samples, dtype=np.int16))
        pcm = np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.int16)
        raw_dur = raw_samples / SAMPLE_RATE
    else:
        mp3_path, was_cached = fetch_mp3(preset, full_text)
        if not was_cached:
            made_network_call = True
        if mp3_path is None:
            return None, 0.0, made_network_call
        raw_pcm = decode_mp3_to_pcm(mp3_path)
        raw_dur = raw_pcm.size / SAMPLE_RATE
        if preset.pause_mode == "crossfade":
            pcm = trim_internal_with_crossfade(
                raw_pcm,
                SAMPLE_RATE,
                max_pause_ms=preset.silence_max_ms,
                keep_pause_ms=preset.silence_keep_ms,
                thresh_ratio=preset.thresh_ratio,
            )
        else:
            # "natural": keep edge-tts's own rhythm & breaths untouched
            pcm = trim_edges_only(raw_pcm, SAMPLE_RATE)

    pcm = normalize_pcm(pcm)
    bed_mode = preset.bed_override if preset.bed_override is not None else default_bed
    pcm = apply_ambient_bed(pcm, bed_mode, SAMPLE_RATE)
    return pcm, raw_dur, made_network_call


# =====================================================================
# MAIN
# =====================================================================
def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare your 5 edge-tts voices with realistic pauses and calm presets."
    )
    parser.add_argument(
        "--mode",
        choices=["voices", "params", "both"],
        default="both",
        help="voices = 5-voice shootout, params = pause/speed/pitch sweep, both = combined",
    )
    parser.add_argument(
        "--voice",
        default="en-US-ChristopherNeural",
        help="Voice to use for --mode params (pick your winner from --mode voices).",
    )
    parser.add_argument(
        "--script",
        choices=list(SCRIPTS.keys()),
        default="original",
        help="original = same Reel lines for A/B test, punchy = short Deadwheel-style fragments",
    )
    parser.add_argument(
        "--bed",
        choices=["none", "room_tone", "soft_pad"],
        default="none",
        help="Optional subtle ambient bed applied across all clips.",
    )
    args = parser.parse_args()

    full_text, segments = SCRIPTS[args.script]

    presets: list[VoicePreset] = []
    if args.mode in ("voices", "both"):
        presets.extend(VOICE_SHOOTOUT)
    if args.mode in ("params", "both"):
        presets.extend(build_param_sweep(args.voice))

    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    divider = make_divider()
    stitched: list[np.ndarray] = []
    track_lines: list[str] = [
        f"Script: {args.script}   |   Text: {full_text}",
        f"Mode: {args.mode}   |   Param sweep voice: {args.voice}   |   Bed: {args.bed}",
        "",
    ]

    cursor_sec = 0.0
    succeeded = 0

    for idx, preset in enumerate(presets, start=1):
        bed_used = preset.bed_override if preset.bed_override is not None else args.bed
        print(
            f"[{idx:02d}/{len(presets):02d}] {preset.label}  "
            f"({preset.voice}, mode={preset.pause_mode}, rate={preset.rate}, pitch={preset.pitch}, bed={bed_used})"
        )
        pcm, raw_dur, made_call = render_preset(preset, full_text, segments, args.bed)
        if pcm is None or pcm.size == 0:
            track_lines.append(f"[{idx:02d}] SKIPPED  {preset.label} ({preset.voice})")
            continue

        final_dur = pcm.size / SAMPLE_RATE
        clip_path = SAMPLES_DIR / f"{idx:02d}_{preset.label}.wav"
        write_wav(clip_path, pcm)

        if stitched:
            stitched.append(divider)
            cursor_sec += divider.size / SAMPLE_RATE

        start_ts = cursor_sec
        end_ts = cursor_sec + final_dur
        stitched.append(pcm)
        cursor_sec = end_ts
        succeeded += 1

        if preset.pause_mode == "sentence":
            pause_info = f"sentence(x{preset.pause_scale:.2f})"
        elif preset.pause_mode == "crossfade":
            pause_info = f"xfade={preset.silence_max_ms}/{preset.silence_keep_ms}ms"
        else:
            pause_info = "natural(no-trim)"

        line = (
            f"[{idx:02d}] {fmt_ts(start_ts)} - {fmt_ts(end_ts)} ({final_dur:4.1f}s, raw {raw_dur:4.1f}s) | "
            f"{preset.label:28s} | {preset.voice} | rate={preset.rate} | pitch={preset.pitch} | "
            f"{pause_info} | bed={bed_used}"
        )
        track_lines.append(line)
        print(f"    -> saved {clip_path.name} ({final_dur:.1f}s)")

        if made_call and idx < len(presets):
            time.sleep(REQUEST_GAP_SEC)

    if not stitched:
        print("\nNo clips succeeded. Check your connection or run: python -m pip install -U edge-tts")
        return

    write_wav(COMBINED_WAV, np.concatenate(stitched))
    MAP_TXT.write_text("\n".join(track_lines), encoding="utf-8")

    print(f"\nDone! {succeeded}/{len(presets)} clips stitched into {COMBINED_WAV} ({cursor_sec:.1f}s total).")
    print(f"Tracklist saved to: {MAP_TXT}\n")
    print("\n".join(track_lines[3:]))


if __name__ == "__main__":
    main()