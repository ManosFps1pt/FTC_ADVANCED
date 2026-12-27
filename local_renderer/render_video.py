"""Fast local MP4 renderer combining an original video clip and an exported bundle JSON."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path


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


def main() -> None:
    parser = argparse.ArgumentParser(description="Render an FTC replay MP4 locally using ffmpeg.")
    parser.add_argument("video", help="Path to the original MP4 video clip")
    parser.add_argument("bundle", help="Path to the *_bundle.json downloaded from Oracle")
    parser.add_argument("-o", "--output", help="Output MP4 path (default: <video>_rendered.mp4)")
    parser.add_argument("--delay", type=float, default=None, help="Override video alignment dt (seconds)")
    parser.add_argument("--preset", default="fast", help="ffmpeg x264 preset (ultrafast, superfast, veryfast, fast, medium)")
    parser.add_argument("--crf", type=int, default=20, help="x264 CRF quality (lower = better, default 20)")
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
        videos = bundle.get("videos") or []
        delay = float(videos[0].get("delay", 0.0)) if videos else 0.0

    snapshots = bundle.get("snapshots") or []
    duration = None
    if len(snapshots) >= 2:
        t0 = int(snapshots[0].get("robotTimeNs") or 0)
        t1 = int(snapshots[-1].get("robotTimeNs") or 0)
        if t1 > t0:
            duration = (t1 - t0) / 1e9

    out_path = Path(args.output) if args.output else video_path.with_name(f"{video_path.stem}_rendered.mp4")

    ffmpeg_exe = _find_ffmpeg()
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

    print(f"Rendering {out_path} (delay={delay:.3f}s, duration={duration:.2f}s, preset={args.preset})...")
    subprocess.run(cmd, check=True)
    print(f"Done: {out_path}")


if __name__ == "__main__":
    main()
