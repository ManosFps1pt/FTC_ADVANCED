# Local Renderer Usage & Troubleshooting

## 1. Fix SSH key permissions (one-time)

If you copied the SSH key to `D:\projects\FTC_ADVANCED\ssh-key-2026-08-20 (1).key`, Windows OpenSSH may reject it if permissions are too broad. Restrict it to your user only:

```powershell
icacls "D:\projects\FTC_ADVANCED\ssh-key-2026-08-20 (1).key" /inheritance:r
icacls "D:\projects\FTC_ADVANCED\ssh-key-2026-08-20 (1).key" /grant:r "${env:USERNAME}:(R)"
```

Both `ssh-key-2026-08-20 (1).key` and `server.key` are listed in `.gitignore`.

## 2. Export the latest recording bundle and video

Using the default key path (`D:\projects\FTC_ADVANCED\ssh-key-2026-08-20 (1).key`):

```powershell
D:\projects\FTC_ADVANCED\.venv-web\Scripts\python.exe D:\projects\FTC_ADVANCED\local_renderer\export_bundle.py latest --with-video
```

Or specify a different key path with `--key`:

```powershell
D:\projects\FTC_ADVANCED\.venv-web\Scripts\python.exe D:\projects\FTC_ADVANCED\local_renderer\export_bundle.py latest --with-video --key "c:\Users\Manos\Desktop\oracle\server.key"
```

## 3. Install `ffmpeg` support (one-time)

Required before running `render_video.py`:

```powershell
D:\projects\FTC_ADVANCED\.venv-web\Scripts\python.exe -m pip install imageio-ffmpeg
```

Alternatively, install `ffmpeg` system-wide:

```powershell
winget install Gyan.FFmpeg
```

## 4. Render the downloaded recording

```powershell
D:\projects\FTC_ADVANCED\.venv-web\Scripts\python.exe D:\projects\FTC_ADVANCED\local_renderer\render_video.py "D:\projects\FTC_ADVANCED\local_renderer\bundles\f68f835f-c6ca-4a70-9ad7-c6a55f357343_20261221_204651.mp4" "D:\projects\FTC_ADVANCED\local_renderer\bundles\f68f835f-c6ca-4a70-9ad7-c6a55f357343_bundle.json"
```

Optional flags:
- `-o <path>` / `--output <path>`: Custom output MP4 path (default: `<video>_rendered.mp4`)
- `--delay <seconds>`: Override video alignment `dt`
- `--preset <name>`: x264 preset (`ultrafast`, `superfast`, `veryfast`, `fast`, `medium`)
- `--crf <int>`: x264 CRF quality (lower = better, default `20`)

## Known issues in the scripts (not modified)

- **`render_video.py`:**
  - Reads `bundle.get("videos")`, while the downloaded bundle uses `videoClips`, so `delay` defaults to `0.0` unless you pass `--delay`.
  - If `duration` is `None` (fewer than 2 snapshots or missing `robotTimeNs`), line 75 raises `TypeError` when formatting `duration:.2f`.
  - Negative `delay` values are skipped (`if delay > 0:`).
  - Only trims and re-encodes the video; it does not draw telemetry/gamepad overlays.
- **`export_bundle.py`:**
  - `curl ... | gzip -c` runs without `set -o pipefail`, so a `curl` error can produce an empty `.gz` file silently.
  - SSH exit status `255` can mean a missing key, bad key permissions, or a network/firewall timeout to `80.225.93.186:22`.
