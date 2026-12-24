"""Calibrate and export camera clips against the recorded snapshot clock."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Callable, Literal
import uuid

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse


Operation = Literal["sync", "export", "playback", "hls"]
logger = logging.getLogger(__name__)

HLS_SEGMENT_SECONDS = 2
HLS_FPS = 30
# Ordered highest -> lowest so lower rungs decode from the top H.264 playlist
# and share identical GOP boundaries and audio packets for seamless ABR switches.
HLS_RUNGS: tuple[dict[str, object], ...] = (
    {"id": "v3", "max_w": 1920, "max_h": 1080, "video_k": 2600, "maxrate_k": 3400, "bufsize_k": 6800, "level": "4.0", "codecs": "avc1.4d4028"},
    {"id": "v2", "max_w": 1280, "max_h": 720, "video_k": 1250, "maxrate_k": 1600, "bufsize_k": 3200, "level": "3.1", "codecs": "avc1.4d401f"},
    {"id": "v1", "max_w": 960, "max_h": 540, "video_k": 650, "maxrate_k": 850, "bufsize_k": 1700, "level": "3.1", "codecs": "avc1.4d401f"},
    {"id": "v0", "max_w": 640, "max_h": 360, "video_k": 300, "maxrate_k": 400, "bufsize_k": 800, "level": "3.0", "codecs": "avc1.4d401e"},
)
_HLS_VARIANT_RE = re.compile(r"^v[0-9]{1,2}$")
_HLS_FILE_RE = re.compile(r"^(prog\.m3u8|init\.mp4|seg_[0-9]{5}\.m4s)$")


def _in_hls_dir(path: Path) -> bool:
    return any(part.lower().endswith((".hls", ".hls.partial")) for part in path.parts)


def is_original_video(path: Path) -> bool:
    name = path.name.lower()
    return (name.endswith(".mp4") and not name.endswith((".synced.mp4", ".playback.mp4"))
            and ".partial" not in name and not _in_hls_dir(path) and not path.is_symlink())


def is_video_sync_artifact(path: Path) -> bool:
    name = path.name.lower()
    return (_in_hls_dir(path) or name.startswith(".video-sync-")
            or name.endswith((".sync.json", ".synced.mp4", ".playback.mp4", ".sync.partial")))


def original_videos(session: Path) -> list[Path]:
    return sorted(path for path in session.rglob("*") if is_original_video(path) and path.is_file())


def original_video_at(session: Path, index: int) -> Path:
    clips = original_videos(session)
    if not 0 <= index < len(clips) or not clips[index].resolve().is_relative_to(session):
        raise HTTPException(404, "Video clip was not found")
    return clips[index]


def _sidecar(clip: Path) -> Path:
    return clip.with_suffix(".sync.json")


def _export_path(clip: Path) -> Path:
    return clip.with_suffix(".synced.mp4")


def _playback_path(clip: Path) -> Path:
    return clip.with_suffix(".playback.mp4")


def _hls_dir(clip: Path) -> Path:
    return clip.with_suffix(".hls")


def _hls_master(clip: Path) -> Path:
    return _hls_dir(clip) / "master.m3u8"


def _playback_ready(clip: Path) -> bool:
    output = _playback_path(clip)
    try:
        return output.is_file() and not output.is_symlink() and output.stat().st_size > 0
    except OSError:
        return False


def _hls_ready(clip: Path) -> bool:
    master = _hls_master(clip)
    try:
        return master.is_file() and not master.is_symlink() and master.stat().st_size > 0
    except OSError:
        return False


def _read_sync(clip: Path) -> dict | None:
    path = _sidecar(clip)
    if path.is_symlink():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        delay = data["video_delay_seconds"]
        if isinstance(delay, (int, float)) and math.isfinite(delay):
            return data
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def _save_sync(clip: Path, data: dict) -> None:
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=clip.parent,
                            prefix=".video-sync-", suffix=".sync.partial", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(data, stream, indent=2, allow_nan=False)
        except Exception:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(_sidecar(clip))
    finally:
        temporary.unlink(missing_ok=True)


def _published_export(clip: Path, sync: dict | None) -> dict | None:
    output = _export_path(clip)
    if sync is None or output.is_symlink():
        return None
    try:
        modification = output.stat().st_mtime_ns
    except OSError:
        return None
    exports = sync.get("exports")
    for export in exports if isinstance(exports, list) else []:
        if (isinstance(export, dict) and export.get("file_mtime_ns") == modification
                and export.get("delay_seconds") == sync["video_delay_seconds"]
                and all(isinstance(export.get(key), (int, float)) and math.isfinite(export[key])
                        for key in ("telemetry_start_seconds", "telemetry_end_seconds"))):
            return export
    return None


def _calibrate(clip: Path, recording) -> None:
    from recording_viewer.backend.estimate_video_delay import estimate_delay, find_flash_edges, read_video

    signal, colors, edges = find_flash_edges(
        {"catalog": recording.catalog, "snapshots": recording.snapshots}, None, None,
    )
    times, scores, clock = read_video(clip, [0, 0, 1, 1], colors)
    result = estimate_delay(times, scores, edges, 4)
    previous = _read_sync(clip)
    existing_export = _published_export(clip, previous)
    _save_sync(clip, {
        **result, "signal": signal, "colors": colors, "video_clock": clock,
        "exports": [existing_export] if existing_export else [],
    })


def overlap(telemetry_duration: float, video_duration: float, delay: float) -> tuple[float, float]:
    """Return the interval on the telemetry clock for the available footage."""
    start = max(0.0, -delay)
    end = min(telemetry_duration, video_duration - delay)
    if end <= start:
        raise ValueError("No video overlaps the recorded telemetry")
    return start, end


def _run_media_tool(command: list[str], timeout: int) -> str:
    try:
        return subprocess.run(command, check=True, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except FileNotFoundError as error:
        raise ValueError(f"{command[0]} is required to process video") from error
    except subprocess.TimeoutExpired as error:
        raise ValueError("Video processing timed out") from error
    except subprocess.CalledProcessError as error:
        logger.warning("%s failed during video processing: %s", command[0], error.stderr)
        raise ValueError("Could not process the video") from error


def _export(clip: Path, recording) -> None:
    sync = _read_sync(clip)
    if sync is None:
        raise ValueError("Sync the video before exporting")
    snapshots = recording.snapshots
    if len(snapshots) < 2:
        raise ValueError("Recording has no telemetry interval")
    duration = (int(snapshots[-1]["robotTimeNs"]) - int(snapshots[0]["robotTimeNs"])) / 1e9
    video_duration = float(_run_media_tool([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(clip),
    ], timeout=60))
    if not math.isfinite(video_duration) or video_duration <= 0:
        raise ValueError("Could not determine the video duration")
    delay = sync["video_delay_seconds"]
    start, end = overlap(duration, video_duration, delay)
    with NamedTemporaryFile(dir=clip.parent, prefix=".video-sync-", suffix=".partial.mp4", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        _run_media_tool([
            "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "1", "-filter_threads", "1",
            "-ss", f"{start + delay:.9f}", "-i", str(clip), "-t", f"{end - start:.9f}",
            "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-preset", "veryfast",
            "-tune", "zerolatency", "-threads", "2", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-movflags", "+faststart", str(temporary),
        ], timeout=1800)
        if not temporary.stat().st_size:
            raise ValueError("The trimmed video is empty")
        previous = _published_export(clip, sync)
        # Publish metadata for both file identities before replacing the MP4.
        # Readers can still find the prior copy if replacement fails.
        new_export = {
            "file_mtime_ns": temporary.stat().st_mtime_ns, "delay_seconds": delay,
            "telemetry_start_seconds": start, "telemetry_end_seconds": end,
        }
        _save_sync(clip, {**sync, "exports": [item for item in (new_export, previous) if item is not None]})
        temporary.replace(_export_path(clip))
    finally:
        temporary.unlink(missing_ok=True)


def _make_playback_copy(clip: Path) -> None:
    """Create a fast-start 720p H.264 rendition while preserving the source clip."""
    output = _playback_path(clip)
    if _playback_ready(clip):
        return
    with NamedTemporaryFile(dir=clip.parent, prefix=".video-sync-", suffix=".playback.partial.mp4", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        _run_media_tool([
            "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "2", "-filter_threads", "1",
            "-i", str(clip), "-map", "0:v:0", "-map", "0:a:0?",
            "-vf", "scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2,fps=30",
            "-c:v", "libx264", "-preset", "ultrafast", "-profile:v", "main", "-level", "3.1",
            "-b:v", "1600k", "-maxrate", "2200k", "-bufsize", "4400k", "-threads", "2",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
            str(temporary),
        ], timeout=1800)
        if not temporary.stat().st_size:
            raise ValueError("The playback copy is empty")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)


def _probe_video(clip: Path) -> tuple[int, int, bool]:
    """Return display (width, height, has_audio) for a video or init segment."""
    raw = _run_media_tool([
        "ffprobe", "-v", "error", "-show_entries",
        "stream=codec_type,width,height:stream_tags=rotate:stream_side_data=rotation",
        "-of", "json", str(clip),
    ], timeout=60)
    try:
        streams = json.loads(raw).get("streams", [])
    except (ValueError, TypeError):
        return 0, 0, False
    video = next((item for item in streams if item.get("codec_type") == "video"), {})
    has_audio = any(item.get("codec_type") == "audio" for item in streams)
    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    rotation = 0
    try:
        rotation = int(float((video.get("tags") or {}).get("rotate") or 0))
    except (ValueError, TypeError):
        pass
    for side_data in video.get("side_data_list") or []:
        try:
            if side_data.get("rotation") is not None:
                rotation = int(float(side_data["rotation"]))
        except (ValueError, TypeError):
            pass
    if abs(rotation) % 180 == 90:
        width, height = height, width
    return width, height, has_audio


def _fitted_even(src_w: int, src_h: int, max_w: int, max_h: int) -> tuple[int, int]:
    if src_w <= 0 or src_h <= 0:
        return max_w, max_h
    ratio = min(1.0, max_w / src_w, max_h / src_h)
    width = max(2, int(src_w * ratio) // 2 * 2)
    height = max(2, int(src_h * ratio) // 2 * 2)
    return width, height


def _hls_plan(src_w: int, src_h: int) -> list[dict[str, object]]:
    portrait = src_h > src_w > 0
    fitted: list[dict[str, object]] = []
    for rung in HLS_RUNGS:
        max_w = int(rung["max_w"])
        max_h = int(rung["max_h"])
        if portrait:
            max_w, max_h = max_h, max_w
        out_w, out_h = _fitted_even(src_w, src_h, max_w, max_h)
        fitted.append({**rung, "width": out_w, "height": out_h, "max_w": max_w, "max_h": max_h})
    if src_w <= 0 or src_h <= 0:
        return fitted
    # Keep the lowest rung for each distinct fitted size so we never upscale or
    # spend a higher-tier bitrate budget on a smaller source resolution.
    plan: list[dict[str, object]] = []
    for index, entry in enumerate(fitted):
        size = (entry["width"], entry["height"])
        if index + 1 < len(fitted) and (fitted[index + 1]["width"], fitted[index + 1]["height"]) == size:
            continue
        plan.append(entry)
    return plan


def _variant_bandwidths(variant_dir: Path, fallback_bps: int) -> tuple[int, int]:
    """Measure peak and average segment bitrates (bits/sec) from prog.m3u8."""
    playlist = variant_dir / "prog.m3u8"
    total_bits = 0
    total_duration = 0.0
    peak_bps = 0
    duration: float | None = None
    try:
        lines = playlist.read_text(encoding="utf-8").splitlines()
    except OSError:
        return fallback_bps, fallback_bps
    for line in lines:
        if line.startswith("#EXTINF:"):
            try:
                duration = float(line.split(":", 1)[1].split(",", 1)[0])
            except ValueError:
                duration = None
        elif line and not line.startswith("#") and duration and duration > 0:
            segment = variant_dir / line.strip()
            try:
                bits = segment.stat().st_size * 8
            except OSError:
                duration = None
                continue
            total_bits += bits
            total_duration += duration
            if duration >= 1.0:
                peak_bps = max(peak_bps, int(bits / duration))
            duration = None
    if total_duration <= 0:
        return fallback_bps, fallback_bps
    avg_bps = int(total_bits / total_duration)
    return max(peak_bps, avg_bps), avg_bps


def _make_hls_stream(clip: Path) -> None:
    """Create a multi-bitrate fMP4 HLS package for adaptive YouTube-style streaming."""
    output = _hls_dir(clip)
    if _hls_ready(clip):
        return
    src_w, src_h, has_audio = _probe_video(clip)
    plan = _hls_plan(src_w, src_h)
    gop = HLS_FPS * HLS_SEGMENT_SECONDS
    staging = clip.parent / f".video-sync-{uuid.uuid4().hex}.hls.partial"
    staging.mkdir(parents=True, exist_ok=True)
    os.chmod(staging, 0o755)
    backup: Path | None = None
    try:
        variants: list[tuple[int, int, int, int, str, str]] = []
        first_playlist: Path | None = None
        for index, rung in enumerate(plan):
            variant_id = str(rung["id"])
            variant_dir = staging / variant_id
            variant_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(variant_dir, 0o755)
            source = str(clip) if index == 0 or first_playlist is None else str(first_playlist)
            video_k = int(rung["video_k"])
            maxrate_k = int(rung["maxrate_k"])
            bufsize_k = int(rung["bufsize_k"])
            audio_args = (["-c:a", "aac", "-ac", "2", "-ar", "48000", "-b:a", "64k"]
                          if index == 0 else ["-c:a", "copy"])
            _run_media_tool([
                "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "2", "-filter_threads", "1",
                "-i", source, "-map", "0:v:0", "-map", "0:a:0?",
                "-vf", (f"scale=w=min({rung['max_w']}\\,iw):h=min({rung['max_h']}\\,ih)"
                        f":force_original_aspect_ratio=decrease:force_divisible_by=2,fps={HLS_FPS}"),
                "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "main", "-level", str(rung["level"]),
                "-b:v", f"{video_k}k", "-maxrate", f"{maxrate_k}k", "-bufsize", f"{bufsize_k}k",
                "-x264-params", "rc-lookahead=10:sync-lookahead=0",
                "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0",
                "-force_key_frames", f"expr:gte(t,n_forced*{HLS_SEGMENT_SECONDS})",
                "-pix_fmt", "yuv420p", *audio_args,
                "-f", "hls", "-hls_time", str(HLS_SEGMENT_SECONDS), "-hls_playlist_type", "vod",
                "-hls_segment_type", "fmp4", "-hls_flags", "independent_segments",
                "-hls_fmp4_init_filename", "init.mp4",
                "-hls_segment_filename", str(variant_dir / "seg_%05d.m4s"),
                str(variant_dir / "prog.m3u8"),
            ], timeout=7200)
            playlist = variant_dir / "prog.m3u8"
            if not playlist.is_file() or playlist.stat().st_size == 0:
                raise ValueError(f"HLS variant {variant_id} is empty")
            if first_playlist is None:
                first_playlist = playlist
            for entry in variant_dir.iterdir():
                if entry.is_file():
                    os.chmod(entry, 0o644)
            fallback_bps = (video_k + (64 if has_audio else 0)) * 1000
            peak_bps, avg_bps = _variant_bandwidths(variant_dir, fallback_bps)
            out_w, out_h = int(rung["width"]), int(rung["height"])
            codecs = f"{rung['codecs']},mp4a.40.2" if has_audio else str(rung["codecs"])
            variants.append((peak_bps, avg_bps, out_w, out_h, codecs, f"{variant_id}/prog.m3u8"))

        # List lowest bitrate first so players without bandwidth history start fast.
        variants.sort(key=lambda item: item[0])
        master_lines = ["#EXTM3U", "#EXT-X-VERSION:7", "#EXT-X-INDEPENDENT-SEGMENTS"]
        for peak_bps, avg_bps, out_w, out_h, codecs, uri in variants:
            master_lines.append(
                f'#EXT-X-STREAM-INF:BANDWIDTH={peak_bps},AVERAGE-BANDWIDTH={avg_bps},'
                f'RESOLUTION={out_w}x{out_h},FRAME-RATE={HLS_FPS}.000,CODECS="{codecs}"'
            )
            master_lines.append(uri)
        master_path = staging / "master.m3u8"
        master_path.write_text("\n".join(master_lines) + "\n", encoding="utf-8")
        os.chmod(master_path, 0o644)
        if output.exists():
            backup = clip.parent / f".video-sync-{uuid.uuid4().hex}.hls.partial"
            output.replace(backup)
        staging.replace(output)
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        if backup is not None and backup.exists():
            if not output.exists():
                backup.replace(output)
            else:
                shutil.rmtree(backup, ignore_errors=True)


class VideoJobs:
    def __init__(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="video-sync")
        self._lock = Lock()
        self._active: tuple[Path, Operation] | None = None
        self._queued: dict[Path, list[Operation]] = {}
        self._loaders: dict[Path, Callable[[], object]] = {}
        self._errors: dict[Path, dict[Operation, str]] = {}

    def start(self, clip: Path, load_recording, operation: Operation) -> None:
        with self._lock:
            if self._active == (clip, operation):
                return
            if operation in self._queued.get(clip, []):
                return
            if self._active is not None or self._queued:
                raise HTTPException(409, "Another video job is running. Try again when it finishes.")
            if operation == "export" and _read_sync(clip) is None:
                raise HTTPException(409, "Sync the video before exporting")
            self._active = (clip, operation)
            self._errors.pop(clip, None)
            self._executor.submit(self._run, clip, load_recording, operation)

    def enqueue(self, clip: Path, load_recording, operation: Operation) -> None:
        """Queue automatic work without delaying the completed file upload."""
        self.enqueue_sequence(clip, load_recording, (operation,))

    def enqueue_sequence(self, clip: Path, load_recording, operations: tuple[Operation, ...]) -> None:
        """Queue automatic work in order on the single media worker."""
        with self._lock:
            pending = self._queued.setdefault(clip, [])
            added = False
            for operation in operations:
                if operation == "export" and _read_sync(clip) is None:
                    raise HTTPException(409, "Sync the video before exporting")
                if self._active != (clip, operation) and operation not in pending:
                    pending.append(operation)
                    self._errors.get(clip, {}).pop(operation, None)
                    added = True
            if not pending:
                self._queued.pop(clip, None)
            elif added:
                self._loaders[clip] = load_recording
                if self._active is None:
                    self._start_next_queued_locked()

    def status(self, clip: Path) -> dict:
        with self._lock:
            running = self._active[1] if self._active and self._active[0] == clip else (
                "queued" if self._queued.get(clip) else None
            )
            sync = _read_sync(clip)
            export = _published_export(clip, sync)
            errors = self._errors.get(clip, {})
            return {
                "running": running,
                "error": next(reversed(errors.values()), None) if errors else None,
                "playback_error": errors.get("playback"),
                "playback_ready": _playback_ready(clip),
                "hls_error": errors.get("hls"),
                "hls_ready": _hls_ready(clip),
                "sync": {key: value for key, value in sync.items() if key != "exports"} if sync else None,
                "export": {
                    "telemetry_start_seconds": export["telemetry_start_seconds"],
                    "telemetry_end_seconds": export["telemetry_end_seconds"],
                } if export else None,
            }

    def delete(self, clip: Path) -> None:
        with self._lock:
            if (self._active is not None and self._active[0] == clip) or self._queued.get(clip):
                raise HTTPException(409, "Wait for the video job to finish before deleting this clip")
            try:
                clip.unlink()
                _sidecar(clip).unlink(missing_ok=True)
                _export_path(clip).unlink(missing_ok=True)
                _playback_path(clip).unlink(missing_ok=True)
                shutil.rmtree(_hls_dir(clip), ignore_errors=True)
            except OSError as error:
                raise HTTPException(409, "Could not remove the video clip") from error
            self._errors.pop(clip, None)

    def _start_next_queued_locked(self) -> None:
        if self._active is not None or not self._queued:
            return
        clip = next(iter(self._queued))
        pending = self._queued[clip]
        operation = pending.pop(0)
        if pending:
            load_recording = self._loaders[clip]
        else:
            del self._queued[clip]
            load_recording = self._loaders.pop(clip)
        self._active = (clip, operation)
        self._executor.submit(self._run, clip, load_recording, operation)

    def _run(self, clip: Path, load_recording, operation: Operation) -> None:
        error = None
        try:
            if operation == "sync":
                _calibrate(clip, load_recording())
            elif operation == "export":
                _export(clip, load_recording())
            elif operation == "hls":
                _make_hls_stream(clip)
            else:
                _make_playback_copy(clip)
        except ValueError as failure:
            error = str(failure)
        except Exception:
            logger.exception("Video %s failed for %s", operation, clip)
            error = "Video processing failed. Check the server log for details."
        finally:
            with self._lock:
                if error:
                    self._errors.setdefault(clip, {})[operation] = error
                else:
                    self._errors.get(clip, {}).pop(operation, None)
                if self._active == (clip, operation):
                    self._active = None
                self._start_next_queued_locked()


def video_job_routes(recording_path, load_recording, *, jobs: VideoJobs | None = None) -> APIRouter:
    router = APIRouter()
    jobs = jobs or VideoJobs()

    def get_clip(session_id: str, index: int) -> Path:
        return original_video_at(recording_path(session_id).resolve(), index)

    @router.get("/{session_id}/video/{index}/status")
    def status(session_id: str, index: int):
        return jobs.status(get_clip(session_id, index))

    @router.post("/{session_id}/video/{index}/{operation}", status_code=202)
    def start(session_id: str, index: int, operation: Operation, _body: dict):
        clip = get_clip(session_id, index)
        jobs.start(clip, lambda: load_recording(session_id), operation)
        return jobs.status(clip)

    @router.get("/{session_id}/video/{index}/download")
    def download(session_id: str, index: int):
        clip = get_clip(session_id, index)
        if _published_export(clip, _read_sync(clip)) is None:
            raise HTTPException(404, "No trimmed export is available for the saved offset")
        output = _export_path(clip)
        return FileResponse(output, media_type="video/mp4", filename=output.name,
                            headers={"Cache-Control": "no-store"})

    @router.get("/{session_id}/video/{index}/playback")
    def playback(session_id: str, index: int):
        clip = get_clip(session_id, index)
        output = _playback_path(clip) if _playback_ready(clip) else clip
        return FileResponse(output, media_type="video/mp4",
                            headers={"Cache-Control": "private, max-age=3600"})

    @router.get("/{session_id}/video/{index}/hls/master.m3u8")
    def hls_master(session_id: str, index: int):
        clip = get_clip(session_id, index)
        if not _hls_ready(clip):
            raise HTTPException(404, "Adaptive stream is not ready")
        return FileResponse(_hls_master(clip), media_type="application/vnd.apple.mpegurl",
                            headers={"Cache-Control": "private, max-age=300"})

    @router.get("/{session_id}/video/{index}/hls/{variant}/{filename}")
    def hls_asset(session_id: str, index: int, variant: str, filename: str):
        if not _HLS_VARIANT_RE.fullmatch(variant) or not _HLS_FILE_RE.fullmatch(filename):
            raise HTTPException(404, "Stream asset was not found")
        clip = get_clip(session_id, index)
        root = _hls_dir(clip).resolve()
        target = (root / variant / filename).resolve()
        if not target.is_relative_to(root) or not target.is_file() or target.is_symlink():
            raise HTTPException(404, "Stream asset was not found")
        if filename.endswith(".m3u8"):
            return FileResponse(target, media_type="application/vnd.apple.mpegurl",
                                headers={"Cache-Control": "private, max-age=300"})
        if filename.endswith(".mp4"):
            return FileResponse(target, media_type="video/mp4",
                                headers={"Cache-Control": "private, max-age=86400, immutable"})
        return FileResponse(target, media_type="video/iso.segment",
                            headers={"Cache-Control": "private, max-age=86400, immutable"})

    @router.delete("/{session_id}/video/{index}", status_code=204)
    def delete(session_id: str, index: int):
        jobs.delete(get_clip(session_id, index))

    return router
