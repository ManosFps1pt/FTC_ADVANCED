"""Fast local MP4 renderer combining an original video clip, telemetry, and gamepad overlays."""

from __future__ import annotations

import argparse
import bisect
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


def _find_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        pass
    sys.exit(
        "ffmpeg was not found on PATH.\n"
        "Install it with: winget install Gyan.FFmpeg\n"
        "Or: pip install imageio-ffmpeg"
    )


def _format_time(seconds: float) -> str:
    s = max(0.0, seconds)
    mins = int(s // 60)
    rem = s - mins * 60
    return f"{mins:02d}:{rem:04.1f}"


def _blend_rect(frame: Any, x1: int, y1: int, x2: int, y2: int, color: tuple[int, int, int], alpha: float) -> None:
    import cv2  # type: ignore

    h, w = frame.shape[:2]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    if x2 <= x1 or y2 <= y1:
        return
    roi = frame[y1:y2, x1:x2]
    overlay = roi.copy()
    overlay[:] = color
    cv2.addWeighted(overlay, alpha, roi, 1.0 - alpha, 0.0, dst=roi)


def _draw_gamepad(
    frame: Any,
    gp: dict[str, Any] | None,
    x: int,
    y: int,
    label: str,
    scale: float = 1.0,
) -> None:
    import cv2  # type: ignore

    w = int(260 * scale)
    h = int(112 * scale)
    _blend_rect(frame, x, y, x + w, y + h, (18, 20, 26), 0.72)
    cv2.rectangle(frame, (x, y), (x + w, y + h), (90, 100, 120), 1)

    font = cv2.FONT_HERSHEY_SIMPLEX
    fs = 0.48 * scale
    cv2.putText(frame, label, (x + int(8 * scale), y + int(18 * scale)), font, fs, (220, 230, 245), 1, cv2.LINE_AA)

    gp = gp or {}

    # Sticks
    stick_r = int(24 * scale)
    ls_cx = x + int(44 * scale)
    ls_cy = y + int(62 * scale)
    rs_cx = x + int(114 * scale)
    rs_cy = y + int(62 * scale)

    for cx, cy, kx, ky in (
        (ls_cx, ls_cy, "leftStickX", "leftStickY"),
        (rs_cx, rs_cy, "rightStickX", "rightStickY"),
    ):
        cv2.circle(frame, (cx, cy), stick_r, (120, 130, 150), 1, cv2.LINE_AA)
        cv2.line(frame, (cx - stick_r, cy), (cx + stick_r, cy), (65, 72, 85), 1)
        cv2.line(frame, (cx, cy - stick_r), (cx, cy + stick_r), (65, 72, 85), 1)
        sx = float(gp.get(kx) or 0.0)
        sy = float(gp.get(ky) or 0.0)
        dx = int(max(-1.0, min(1.0, sx)) * (stick_r - 4))
        dy = int(max(-1.0, min(1.0, sy)) * (stick_r - 4))
        cv2.circle(frame, (cx + dx, cy + dy), int(5 * scale), (80, 210, 255), -1, cv2.LINE_AA)

    # Triggers (bars)
    bar_w = int(80 * scale)
    bar_h = int(7 * scale)
    for idx, (lbl, key, col) in enumerate((
        ("LT", "leftTrigger", (100, 190, 255)),
        ("RT", "rightTrigger", (255, 160, 80)),
    )):
        val = max(0.0, min(1.0, float(gp.get(key) or 0.0)))
        bx = x + int(154 * scale)
        by = y + int((30 + idx * 16) * scale)
        cv2.putText(frame, lbl, (bx - int(22 * scale), by + bar_h), font, 0.36 * scale, (180, 190, 205), 1, cv2.LINE_AA)
        cv2.rectangle(frame, (bx, by), (bx + bar_w, by + bar_h), (70, 75, 90), 1)
        fill = int(bar_w * val)
        if fill > 0:
            cv2.rectangle(frame, (bx, by), (bx + fill, by + bar_h), col, -1)

    # Bumpers
    for lbl, key, bx_off in (("LB", "leftBumper", 154), ("RB", "rightBumper", 198)):
        active = bool(gp.get(key))
        bx = x + int(bx_off * scale)
        by = y + int(62 * scale)
        bw, bh = int(34 * scale), int(16 * scale)
        bg = (80, 210, 255) if active else (45, 50, 62)
        fg = (15, 18, 22) if active else (180, 190, 205)
        cv2.rectangle(frame, (bx, by), (bx + bw, by + bh), bg, -1)
        cv2.putText(frame, lbl, (bx + int(7 * scale), by + int(12 * scale)), font, 0.36 * scale, fg, 1, cv2.LINE_AA)

    # Face buttons A, B, X, Y
    btn_defs = [
        ("A", "a", (90, 220, 110), 160),
        ("B", "b", (80, 90, 240), 182),
        ("X", "x", (240, 170, 70), 204),
        ("Y", "y", (70, 220, 240), 226),
    ]
    for lbl, key, col, bx_off in btn_defs:
        active = bool(gp.get(key))
        cx = x + int(bx_off * scale)
        cy = y + int(95 * scale)
        r = int(8 * scale)
        cv2.circle(frame, (cx, cy), r, col if active else (45, 50, 62), -1, cv2.LINE_AA)
        cv2.circle(frame, (cx, cy), r, col, 1, cv2.LINE_AA)
        fg = (15, 18, 22) if active else (210, 220, 235)
        cv2.putText(frame, lbl, (cx - int(4 * scale), cy + int(4 * scale)), font, 0.36 * scale, fg, 1, cv2.LINE_AA)

    # D-pad indicator
    dp_labels = [("U", "dpadUp"), ("D", "dpadDown"), ("L", "dpadLeft"), ("R", "dpadRight")]
    active_dp = "".join(lbl for lbl, key in dp_labels if gp.get(key))
    if active_dp:
        cv2.putText(
            frame,
            f"DPAD:{active_dp}",
            (x + int(8 * scale), y + int(104 * scale)),
            font,
            0.35 * scale,
            (255, 220, 100),
            1,
            cv2.LINE_AA,
        )


def _draw_hud(
    frame: Any,
    rec_time: float,
    title: str,
    opmode: str,
    snap: dict[str, Any] | None,
    gp: dict[str, Any] | None,
    scale: float,
) -> None:
    import cv2  # type: ignore

    h, w = frame.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    margin = int(18 * scale)

    values = (snap or {}).get("values") or {}

    # Top-left info card
    tl_w = int(340 * scale)
    tl_h = int(78 * scale)
    _blend_rect(frame, margin, margin, margin + tl_w, margin + tl_h, (18, 20, 26), 0.72)
    cv2.rectangle(frame, (margin, margin), (margin + tl_w, margin + tl_h), (90, 100, 120), 1)
    cv2.putText(
        frame,
        (title or opmode or "FTC Replay")[:36],
        (margin + int(10 * scale), margin + int(24 * scale)),
        font,
        0.55 * scale,
        (240, 245, 255),
        1,
        cv2.LINE_AA,
    )
    voltage = values.get("robot.voltage")
    volt_str = f"{float(voltage):.2f}V" if voltage is not None else "--"
    runtime = values.get("opmode.runtimeSeconds")
    rt_str = f"{float(runtime):.1f}s" if runtime is not None else _format_time(rec_time)
    cv2.putText(
        frame,
        f"TIME {_format_time(rec_time)}   RUN {rt_str}   BAT {volt_str}",
        (margin + int(10 * scale), margin + int(52 * scale)),
        font,
        0.48 * scale,
        (120, 220, 255),
        1,
        cv2.LINE_AA,
    )

    # Top-right telemetry card
    preferred_keys = [
        ("Shooter Vel", "shooter.velocityTicksPerSecond", "{:.0f}"),
        ("Shooter Pwr", "shooter.appliedPower", "{:.2f}"),
        ("Shooter Amp", "shooter.currentAmps", "{:.2f}A"),
        ("Intake Pwr", "intake.appliedPower", "{:.2f}"),
        ("Intake Vel", "intake.velocityTicksPerSecond", "{:.0f}"),
        ("Intake Amp", "intake.currentAmps", "{:.2f}A"),
    ]
    rows: list[tuple[str, str]] = []
    for label, key, fmt in preferred_keys:
        if key in values and values[key] is not None:
            try:
                rows.append((label, fmt.format(float(values[key]))))
            except (TypeError, ValueError):
                rows.append((label, str(values[key])))

    if rows:
        tr_w = int(240 * scale)
        row_h = int(20 * scale)
        tr_h = int(18 * scale) + len(rows) * row_h
        tx = w - margin - tr_w
        _blend_rect(frame, tx, margin, tx + tr_w, margin + tr_h, (18, 20, 26), 0.72)
        cv2.rectangle(frame, (tx, margin), (tx + tr_w, margin + tr_h), (90, 100, 120), 1)
        for i, (lbl, val) in enumerate(rows):
            ry = margin + int(22 * scale) + i * row_h
            cv2.putText(frame, lbl, (tx + int(10 * scale), ry), font, 0.44 * scale, (190, 200, 215), 1, cv2.LINE_AA)
            cv2.putText(frame, val, (tx + int(140 * scale), ry), font, 0.46 * scale, (255, 220, 110), 1, cv2.LINE_AA)

    # Bottom gamepad cards
    gp_h = int(112 * scale)
    gp_y = h - margin - gp_h
    gp_w = int(260 * scale)
    _draw_gamepad(frame, (gp or {}).get("gamepad1"), margin, gp_y, "GAMEPAD 1", scale=scale)
    _draw_gamepad(frame, (gp or {}).get("gamepad2"), w - margin - gp_w, gp_y, "GAMEPAD 2", scale=scale)


def main() -> None:
    parser = argparse.ArgumentParser(description="Render an FTC replay MP4 locally with telemetry & gamepad overlays.")
    parser.add_argument("video", help="Path to the original MP4 video clip")
    parser.add_argument("bundle", help="Path to the *_bundle.json downloaded from Oracle")
    parser.add_argument("-o", "--output", help="Output MP4 path (default: <video>_rendered.mp4)")
    parser.add_argument("--delay", type=float, default=None, help="Override video alignment dt (seconds)")
    parser.add_argument("--preset", default="fast", help="ffmpeg x264 preset (ultrafast, superfast, veryfast, fast, medium)")
    parser.add_argument("--crf", type=int, default=20, help="x264 CRF quality (lower = better, default 20)")
    parser.add_argument("--no-overlay", action="store_true", help="Skip HUD overlays and only trim/re-encode")
    parser.add_argument("--camera", help="Camera JSON saved from the replay field view")
    parser.add_argument("--no-field", action="store_true", help="Omit the 3D localization overlay")
    args = parser.parse_args()

    video_path = Path(args.video)
    bundle_path = Path(args.bundle)
    if not video_path.is_file():
        sys.exit(f"Video not found: {video_path}")
    if not bundle_path.is_file():
        sys.exit(f"Bundle not found: {bundle_path}")

    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    delay = args.delay
    if delay is None:
        clips = bundle.get("videoClips") or bundle.get("videos") or []
        raw_delay = clips[0].get("delay", 0.0) if clips else 0.0
        delay = float(raw_delay) if raw_delay is not None else 0.0

    snapshots = bundle.get("snapshots") or []
    gamepad_frames = bundle.get("gamepadFrames") or []

    t0_ns = int(snapshots[0].get("robotTimeNs") or 0) if snapshots else 0
    duration: float | None = None
    if len(snapshots) >= 2:
        t1_ns = int(snapshots[-1].get("robotTimeNs") or 0)
        if t1_ns > t0_ns:
            duration = (t1_ns - t0_ns) / 1e9

    out_path = Path(args.output) if args.output else video_path.with_name(f"{video_path.stem}_rendered.mp4")
    ffmpeg_exe = _find_ffmpeg()
    dur_str = f"{duration:.2f}s" if duration is not None else "unknown"

    if args.no_overlay:
        cmd = [ffmpeg_exe, "-y"]
        if delay > 0:
            cmd.extend(["-ss", f"{delay:.3f}"])
        cmd.extend(["-i", str(video_path)])
        if duration is not None and duration > 0:
            cmd.extend(["-t", f"{duration:.3f}"])
        cmd.extend([
            "-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf),
            "-c:a", "aac", "-threads", "0", "-movflags", "+faststart",
            str(out_path),
        ])
        print(f"Rendering {out_path} without overlays (delay={delay:.3f}s, duration={dur_str}, preset={args.preset})...")
        subprocess.run(cmd, check=True)
        print(f"Done: {out_path}")
        return

    import cv2  # type: ignore

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        sys.exit(f"Failed to open video: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    scale = max(0.65, min(2.0, width / 1280.0))

    # Build sorted time indices relative to t0_ns
    snap_times: list[float] = []
    snap_list: list[dict[str, Any]] = []
    for s in snapshots:
        rt = s.get("robotTimeNs")
        if rt is None:
            continue
        snap_times.append((int(rt) - t0_ns) / 1e9)
        snap_list.append(s)

    gp_times: list[float] = []
    gp_list: list[dict[str, Any]] = []
    for g in gamepad_frames:
        rt = g.get("robotTimeNs")
        if rt is None:
            continue
        gp_times.append((int(rt) - t0_ns) / 1e9)
        gp_list.append(g)

    if __package__:
        from .field_scene import FieldScene, camera_settings, interpolate_pose
    else:
        from field_scene import FieldScene, camera_settings, interpolate_pose
    signals = (bundle.get("catalog") or {}).get("signals") or []
    pose_signal = next((s["id"] for s in signals if s.get("valueType") == "pose2d" and s.get("role") == "measured"), None)
    scene = FieldScene(camera_settings(args.camera)) if pose_signal and not args.no_overlay and not args.no_field else None

    metadata = bundle.get("metadata") or {}
    session = bundle.get("session") or {}
    title = str(metadata.get("title") or "")
    opmode = str(session.get("opModeName") or "")

    start_frame = int(delay * fps) if delay > 0 else 0
    if start_frame > 0:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)

    max_frames = None
    if duration is not None and duration > 0:
        max_frames = int(duration * fps)
        if total_frames > 0:
            max_frames = min(max_frames, max(0, total_frames - start_frame))
    elif total_frames > 0:
        max_frames = max(0, total_frames - start_frame)

    cmd = [
        ffmpeg_exe, "-y",
        "-f", "rawvideo", "-pix_fmt", "bgr24",
        "-s", f"{width}x{height}", "-r", f"{fps:.6f}",
        "-i", "-",
    ]
    if delay > 0:
        cmd.extend(["-ss", f"{delay:.3f}"])
    cmd.extend([
        "-i", str(video_path),
        "-map", "0:v:0", "-map", "1:a?",
        "-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf),
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", "-movflags", "+faststart",
        str(out_path),
    ])

    print(
        f"Rendering {out_path} with overlays "
        f"({width}x{height} @ {fps:.2f}fps, delay={delay:.3f}s, duration={dur_str}, preset={args.preset})..."
    )
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None

    rendered = 0
    last_pct = -1
    try:
        while True:
            if max_frames is not None and rendered >= max_frames:
                break
            ok, frame = cap.read()
            if not ok:
                break
            t_rec = rendered / fps + (delay if delay < 0 else 0.0)

            snap = None
            if snap_times:
                idx = bisect.bisect_right(snap_times, t_rec) - 1
                if idx >= 0:
                    snap = snap_list[idx]

            gp = None
            if gp_times:
                idx = bisect.bisect_right(gp_times, t_rec) - 1
                if idx >= 0:
                    gp = gp_list[idx]

            _draw_hud(frame, max(0.0, t_rec), title, opmode, snap, gp, scale)
            if scene is not None:
                pose = interpolate_pose(snap_times, snap_list, pose_signal, t_rec)
                if pose is not None:
                    field = scene.render(pose)
                    # Match the browser export's lower-right field inset.
                    h, w = frame.shape[:2]
                    fw = max(1, int(w * 464 / 1920))
                    fh = max(1, int(fw * 340 / 480))
                    x = max(0, w - fw - int(w * 30 / 1920))
                    y = max(0, h - fh - int(h * 45 / 1080))
                    if x + fw <= w and y + fh <= h:
                        frame[y:y+fh, x:x+fw] = cv2.resize(field, (fw, fh), interpolation=cv2.INTER_AREA)
            proc.stdin.write(frame.tobytes())
            rendered += 1

            if max_frames and max_frames > 0:
                pct = int(rendered * 100 / max_frames)
                if pct >= last_pct + 10:
                    last_pct = pct
                    print(f"Progress: {pct}% ({rendered}/{max_frames} frames)", flush=True)
    finally:
        cap.release()
        proc.stdin.close()
        ret = proc.wait()
        if ret != 0:
            sys.exit(f"ffmpeg exited with code {ret}")

    print(f"Done: {out_path} ({rendered} frames)")


if __name__ == "__main__":
    main()
