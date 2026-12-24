from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from . import video_sync


class VideoSyncTests(unittest.TestCase):
    def test_overlap_keeps_snapshot_clock_for_both_offset_signs(self):
        self.assertEqual((0, 8), video_sync.overlap(8, 14, 2))
        self.assertEqual((0, 4), video_sync.overlap(8, 6, 2))
        self.assertEqual((2, 8), video_sync.overlap(10, 6, -2))
        with self.assertRaisesRegex(ValueError, "No video overlaps"):
            video_sync.overlap(8, 6, 7)

    def test_enqueue_starts_upload_alignment_and_queues_behind_active_job(self):
        with TemporaryDirectory() as directory:
            session = Path(directory).resolve()
            first = session / "first.mp4"
            second = session / "second.mp4"
            first.write_bytes(b"first MP4")
            second.write_bytes(b"second MP4")
            jobs = video_sync.VideoJobs()
            started, release = Event(), Event()

            def calibrate(clip, _):
                if clip == first:
                    started.set()
                    release.wait(2)
                video_sync._save_sync(clip, {"video_delay_seconds": 1, "matched_edges": 4})

            try:
                with patch.object(video_sync, "_calibrate", side_effect=calibrate):
                    jobs.enqueue(first, lambda: object(), "sync")
                    self.assertTrue(started.wait(2))
                    jobs.enqueue(second, lambda: object(), "sync")
                    self.assertEqual("queued", jobs.status(second)["running"])
                    release.set()

                    deadline = monotonic() + 3
                    while monotonic() < deadline:
                        status = jobs.status(second)
                        if status["sync"] is not None and status["running"] is None:
                            self.assertEqual(1, status["sync"]["video_delay_seconds"])
                            return
                        sleep(.01)
                    self.fail("Queued video alignment did not finish")
            finally:
                release.set()

    def test_upload_jobs_align_then_build_a_separate_playback_copy(self):
        with TemporaryDirectory() as directory:
            session = Path(directory).resolve()
            clip = session / "field.mp4"
            clip.write_bytes(b"original MP4")
            jobs = video_sync.VideoJobs()
            operations = []

            def calibrate(path, _):
                operations.append("sync")
                video_sync._save_sync(path, {"video_delay_seconds": 0.25, "matched_edges": 3})

            def optimize(path):
                operations.append("playback")
                video_sync._playback_path(path).write_bytes(b"smaller playback MP4")

            with patch.object(video_sync, "_calibrate", side_effect=calibrate), \
                    patch.object(video_sync, "_make_playback_copy", side_effect=optimize):
                jobs.enqueue_sequence(clip, lambda: object(), ("sync", "playback"))
                deadline = monotonic() + 3
                while monotonic() < deadline:
                    status = jobs.status(clip)
                    if status["running"] is None and status["playback_ready"]:
                        break
                    sleep(.01)
                else:
                    self.fail("Upload playback processing did not finish")

            self.assertEqual(["sync", "playback"], operations)
            self.assertEqual({"video_delay_seconds": 0.25, "matched_edges": 3}, jobs.status(clip)["sync"])
            self.assertEqual([clip], video_sync.original_videos(session))
            self.assertEqual(b"original MP4", clip.read_bytes())
            self.assertEqual(b"smaller playback MP4", video_sync._playback_path(clip).read_bytes())

    def test_playback_copy_is_fast_start_720p30_and_keeps_source(self):
        with TemporaryDirectory() as directory:
            clip = Path(directory) / "field.mp4"
            clip.write_bytes(b"original HEVC MP4")

            def encode(command, timeout):
                self.assertEqual(1800, timeout)
                self.assertEqual("2", command[command.index("-threads") + 1])
                self.assertEqual("ultrafast", command[command.index("-preset") + 1])
                self.assertIn("scale=1280:720", command[command.index("-vf") + 1])
                self.assertIn("fps=30", command[command.index("-vf") + 1])
                self.assertIn("+faststart", command)
                Path(command[-1]).write_bytes(b"optimized MP4")

            with patch.object(video_sync, "_run_media_tool", side_effect=encode):
                video_sync._make_playback_copy(clip)

            self.assertEqual(b"original HEVC MP4", clip.read_bytes())
            self.assertEqual(b"optimized MP4", video_sync._playback_path(clip).read_bytes())

    def test_playback_route_and_delete_keep_robot_telemetry(self):
        with TemporaryDirectory() as directory:
            session = Path(directory).resolve()
            clip = session / "field.mp4"
            clip.write_bytes(b"original MP4")
            raw = session / "capture.ftclog"
            raw.write_bytes(b"robot telemetry")
            playback = video_sync._playback_path(clip)
            playback.write_bytes(b"optimized MP4")
            jobs = video_sync.VideoJobs()
            app = FastAPI()
            app.include_router(video_sync.video_job_routes(lambda _: session, lambda _: object(), jobs=jobs))

            with TestClient(app) as api:
                response = api.get("/session/video/0/playback")
                self.assertEqual(200, response.status_code)
                self.assertEqual(b"optimized MP4", response.content)
                self.assertEqual(204, api.delete("/session/video/0").status_code)

            self.assertFalse(clip.exists())
            self.assertFalse(playback.exists())
            self.assertEqual(b"robot telemetry", raw.read_bytes())

    def test_sync_status_persists_and_exports_replace_only_on_success(self):
        with TemporaryDirectory() as directory:
            session = Path(directory).resolve()
            clip = session / "field.mp4"
            clip.write_bytes(b"original MP4")
            raw = session / "stream.ftclog"
            raw.write_bytes(b"raw snapshots")
            recording = SimpleNamespace(snapshots=[{"robotTimeNs": "100"}, {"robotTimeNs": "8000000100"}])
            url = "/session/video/0"

            def client():
                app = FastAPI()
                app.include_router(video_sync.video_job_routes(lambda _: session, lambda _: recording))
                return TestClient(app)

            def finished(api):
                deadline = monotonic() + 3
                while monotonic() < deadline:
                    status = api.get(url + "/status").json()
                    if not status["running"]:
                        return status
                    sleep(.01)
                self.fail("Video job did not finish")

            def media(command, timeout):
                if command[0] == "ffprobe":
                    return "6.0"
                self.assertEqual("2.000000000", command[command.index("-ss") + 1])
                self.assertEqual("4.000000000", command[command.index("-t") + 1])
                self.assertIn("0:a:0?", command)
                Path(command[-1]).write_bytes(next(exports))

            exports = iter((b"first export", b"second export"))
            with client() as api:
                self.assertEqual(409, api.post(url + "/export", json={}).status_code)
                self.assertEqual(404, api.get("/session/video/-1/status").status_code)
                active, release = Event(), Event()

                def calibrate(path, _):
                    active.set()
                    release.wait(2)
                    video_sync._save_sync(path, {"video_delay_seconds": 2, "matched_edges": 8})

                with patch.object(video_sync, "_calibrate", side_effect=calibrate) as sync:
                    self.assertEqual(202, api.post(url + "/sync", json={}).status_code)
                    self.assertTrue(active.wait(2))
                    self.assertEqual(202, api.post(url + "/sync", json={}).status_code)
                    release.set()
                    self.assertEqual(2, finished(api)["sync"]["video_delay_seconds"])
                    sync.assert_called_once()

            with client() as api:
                self.assertEqual(2, api.get(url + "/status").json()["sync"]["video_delay_seconds"])
                with patch.object(video_sync, "_calibrate", side_effect=ValueError("Several delays match the flashes")):
                    api.post(url + "/sync", json={})
                    status = finished(api)
                    self.assertIn("Several delays", status["error"])
                    self.assertEqual(2, status["sync"]["video_delay_seconds"])

                with patch.object(video_sync, "_run_media_tool", side_effect=media):
                    for expected in (b"first export", b"second export"):
                        self.assertEqual(202, api.post(url + "/export", json={}).status_code)
                        status = finished(api)
                        self.assertIsNone(status["error"])
                        self.assertEqual({"telemetry_start_seconds": 0, "telemetry_end_seconds": 4}, status["export"])
                        self.assertEqual(expected, api.get(url + "/download").content)
                with patch.object(video_sync, "_run_media_tool", side_effect=ValueError("Encoder failed")):
                    api.post(url + "/export", json={})
                    self.assertEqual("Encoder failed", finished(api)["error"])
                    self.assertEqual(b"second export", api.get(url + "/download").content)

                stored = video_sync._read_sync(clip)
                video_sync._save_sync(clip, {**stored, "video_delay_seconds": -1})
                self.assertIsNone(api.get(url + "/status").json()["export"])
                self.assertEqual(404, api.get(url + "/download").status_code)
                self.assertEqual(404, api.get("/session/video/1/status").status_code)

            self.assertEqual([clip], video_sync.original_videos(session))
            self.assertEqual(["field.synced.mp4"], [path.name for path in session.glob("*.synced.mp4")])
            self.assertEqual(b"second export", (session / "field.synced.mp4").read_bytes())
            self.assertEqual(b"original MP4", clip.read_bytes())
            self.assertEqual(b"raw snapshots", raw.read_bytes())

    def test_hls_stream_creates_adaptive_ladder_and_is_excluded_from_originals(self):
        with TemporaryDirectory() as directory:
            session = Path(directory).resolve()
            clip = session / "field.mp4"
            clip.write_bytes(b"original 1080p HEVC")
            commands = []

            def media(command, timeout):
                commands.append(command)
                if command[0] == "ffprobe":
                    return '{"streams":[{"codec_type":"video","width":1920,"height":1080},{"codec_type":"audio"}]}'
                playlist = Path(command[-1])
                playlist.parent.mkdir(parents=True, exist_ok=True)
                (playlist.parent / "init.mp4").write_bytes(b"init")
                # 2-second segments of varying sizes to verify bandwidth computation.
                sizes = {"v3": 650_000, "v2": 300_000, "v1": 160_000, "v0": 80_000}
                seg_size = sizes[playlist.parent.name]
                (playlist.parent / "seg_00000.m4s").write_bytes(b"x" * seg_size)
                (playlist.parent / "seg_00001.m4s").write_bytes(b"y" * (seg_size // 2))
                playlist.write_text("#EXTM3U\n#EXTINF:2.000,\nseg_00000.m4s\n#EXTINF:2.000,\nseg_00001.m4s\n", encoding="utf-8")
                return ""

            with patch.object(video_sync, "_run_media_tool", side_effect=media):
                video_sync._make_hls_stream(clip)

            hls_dir = video_sync._hls_dir(clip)
            self.assertTrue(video_sync._hls_ready(clip))
            self.assertEqual([clip], video_sync.original_videos(session))
            self.assertTrue(video_sync.is_video_sync_artifact(hls_dir / "v0" / "init.mp4"))
            self.assertFalse(video_sync.is_original_video(hls_dir / "v0" / "init.mp4"))

            master = (hls_dir / "master.m3u8").read_text(encoding="utf-8")
            self.assertIn("#EXT-X-INDEPENDENT-SEGMENTS", master)
            self.assertIn("RESOLUTION=640x360", master)
            self.assertIn("RESOLUTION=960x540", master)
            self.assertIn("RESOLUTION=1280x720", master)
            self.assertIn("RESOLUTION=1920x1080", master)
            self.assertIn("CODECS=\"avc1.4d401e,mp4a.40.2\"", master)
            self.assertIn("CODECS=\"avc1.4d4028,mp4a.40.2\"", master)
            # Lowest rung listed first for fast initial startup.
            self.assertLess(master.index("v0/prog.m3u8"), master.index("v1/prog.m3u8"))
            self.assertLess(master.index("v1/prog.m3u8"), master.index("v2/prog.m3u8"))
            self.assertLess(master.index("v2/prog.m3u8"), master.index("v3/prog.m3u8"))
            # Peak bitrate of v3: 650_000 * 8 / 2 = 2_600_000 bps.
            self.assertIn("BANDWIDTH=2600000,AVERAGE-BANDWIDTH=1950000", master)

            encode_cmds = [cmd for cmd in commands if cmd[0] == "ffmpeg"]
            self.assertEqual(4, len(encode_cmds))
            self.assertEqual(str(clip), encode_cmds[0][encode_cmds[0].index("-i") + 1])
            self.assertTrue(encode_cmds[1][encode_cmds[1].index("-i") + 1].endswith("v3/prog.m3u8") or
                            encode_cmds[1][encode_cmds[1].index("-i") + 1].endswith("v3\\prog.m3u8"))
            self.assertIn("copy", encode_cmds[1])
            self.assertIn("copy", encode_cmds[2])
            self.assertIn("copy", encode_cmds[3])

    def test_hls_plan_handles_portrait_and_small_sources(self):
        portrait = video_sync._hls_plan(1080, 1920)
        self.assertEqual([(1080, 1920), (720, 1280), (540, 960), (360, 640)],
                         [(item["width"], item["height"]) for item in portrait])
        hd = video_sync._hls_plan(1280, 720)
        self.assertEqual(["v2", "v1", "v0"], [item["id"] for item in hd])
        small = video_sync._hls_plan(640, 480)
        self.assertEqual([(640, 480), (480, 360)],
                         [(item["width"], item["height"]) for item in small])
        self.assertEqual(["v1", "v0"], [item["id"] for item in small])

    def test_hls_routes_serve_cached_segments_block_traversal_and_delete_cleans_up(self):
        with TemporaryDirectory() as directory:
            session = Path(directory).resolve()
            clip = session / "field.mp4"
            clip.write_bytes(b"original MP4")
            hls_dir = video_sync._hls_dir(clip)
            (hls_dir / "v0").mkdir(parents=True)
            (hls_dir / "master.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
            (hls_dir / "v0" / "prog.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
            (hls_dir / "v0" / "init.mp4").write_bytes(b"init")
            (hls_dir / "v0" / "seg_00000.m4s").write_bytes(b"segment")
            jobs = video_sync.VideoJobs()
            app = FastAPI()
            app.include_router(video_sync.video_job_routes(lambda _: session, lambda _: object(), jobs=jobs))

            with TestClient(app) as api:
                status = api.get("/session/video/0/status").json()
                self.assertTrue(status["hls_ready"])
                self.assertIsNone(status["hls_error"])

                master = api.get("/session/video/0/hls/master.m3u8")
                self.assertEqual(200, master.status_code)
                self.assertIn("mpegurl", master.headers["content-type"])
                self.assertIn("max-age=300", master.headers["cache-control"])

                seg = api.get("/session/video/0/hls/v0/seg_00000.m4s")
                self.assertEqual(200, seg.status_code)
                self.assertEqual(b"segment", seg.content)
                self.assertEqual("video/iso.segment", seg.headers["content-type"])
                self.assertIn("immutable", seg.headers["cache-control"])

                init = api.get("/session/video/0/hls/v0/init.mp4")
                self.assertEqual(200, init.status_code)
                self.assertIn("immutable", init.headers["cache-control"])

                self.assertEqual(404, api.get("/session/video/0/hls/v0/evil.txt").status_code)
                self.assertEqual(404, api.get("/session/video/0/hls/bad/seg_00000.m4s").status_code)
                self.assertEqual(204, api.delete("/session/video/0").status_code)

            self.assertFalse(hls_dir.exists())
