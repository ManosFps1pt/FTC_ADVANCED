"""Download a recording's telemetry, gamepad frames, and video sync offset (dt) from Oracle."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def main() -> None:
    default_key = str(Path(__file__).resolve().parent.parent / "ssh-key-2026-08-20 (1).key")
    default_out = str(Path(__file__).resolve().parent / "bundles")
    parser = argparse.ArgumentParser(description="Export a recording bundle from Oracle for local rendering.")
    parser.add_argument("session_id", help="Recording session ID (or 'latest')")
    parser.add_argument("--host", default="80.225.93.186", help="Oracle host")
    parser.add_argument("--user", default="ubuntu", help="SSH username")
    parser.add_argument("--key", default=default_key, help="SSH private key path")
    parser.add_argument("--out-dir", default=default_out, help="Local output directory")
    parser.add_argument("--with-video", action="store_true", help="Also download the original MP4 clip")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ssh_base = ["ssh", "-i", args.key, "-o", "BatchMode=yes", f"{args.user}@{args.host}"]

    # Resolve 'latest' if requested
    session_id = args.session_id
    if session_id == "latest":
        res = subprocess.run(
            [*ssh_base, "ls -1t /srv/ftc-recordings | head -n 1"],
            capture_output=True, text=True, check=True,
        )
        session_id = res.stdout.strip()
        if not session_id:
            sys.exit("No recordings found on Oracle.")
        print(f"Resolved latest session: {session_id}")

    # Export compressed recording JSON on Oracle, then SCP with progress
    remote_gz = f"/tmp/{session_id}_bundle.json.gz"
    local_gz = out_dir / f"{session_id}_bundle.json.gz"
    bundle_path = out_dir / f"{session_id}_bundle.json"

    print(f"Fetching & compressing recording data for {session_id} on Oracle...")
    subprocess.run(
        [*ssh_base, f"curl -fsS http://127.0.0.1:8002/api/recordings/{session_id} | gzip -c > {remote_gz}"],
        check=True,
    )
    print(f"Downloading {remote_gz} -> {local_gz}...")
    subprocess.run(
        ["scp", "-i", args.key, "-o", "BatchMode=yes", f"{args.user}@{args.host}:{remote_gz}", str(local_gz)],
        check=True,
    )
    subprocess.run([*ssh_base, f"rm -f {remote_gz}"], check=False)

    import gzip
    print(f"Decompressing to {bundle_path}...")
    with gzip.open(local_gz, "rb") as src, bundle_path.open("wb") as dst:
        while chunk := src.read(1024 * 1024):
            dst.write(chunk)
    local_gz.unlink(missing_ok=True)
    print(f"Saved bundle: {bundle_path}")

    if args.with_video:
        video_res = subprocess.run(
            [*ssh_base, f"ls -1 /srv/ftc-recordings/{session_id}/video/*.mp4 2>/dev/null | head -n 1"],
            capture_output=True, text=True,
        )
        remote_mp4 = video_res.stdout.strip()
        if remote_mp4:
            local_mp4 = out_dir / f"{session_id}_{Path(remote_mp4).name}"
            print(f"Downloading {remote_mp4} -> {local_mp4}...")
            subprocess.run(
                ["scp", "-i", args.key, "-o", "BatchMode=yes", f"{args.user}@{args.host}:{remote_mp4}", str(local_mp4)],
                check=True,
            )
            print(f"Saved video: {local_mp4}")
        else:
            print("No .mp4 clip found in recording.")


if __name__ == "__main__":
    main()
