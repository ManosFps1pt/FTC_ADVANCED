"""Read-only MCP adapters for saved FTC recording measurements."""

import asyncio
from collections.abc import Callable
from typing import Annotated, Literal
import re
from urllib.parse import quote, urlencode
from uuid import UUID

from mcp.server.fastmcp import FastMCP, Image
from mcp.types import ToolAnnotations
from pydantic import Field

from .backend_client import DriverStationApi

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
Limit = Annotated[int, Field(ge=1, le=25)]
Offset = Annotated[int, Field(ge=0)]
Seconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]


def _path(run: str, suffix: str) -> str:
    try:
        session_id = "latest" if run == "latest" else str(UUID(run))
    except ValueError as error:
        raise ValueError("Use 'latest' or a session ID from list_replays") from error
    return f"/api/reviews/{session_id}/{suffix}"


def register_replay_tools(
    mcp: FastMCP, api_factory: Callable[..., DriverStationApi] = DriverStationApi,
    *, include_specialized: bool = True, oauth_scopes: object = None,
) -> None:
    def specialized_tool(function):
        return mcp.tool(annotations=READ_ONLY)(function) if include_specialized else function
    async def _report(run: str, section: str) -> dict:
        result = await api_factory(timeout_s=30).get(_path(run, f"report?section={section}"))
        assert isinstance(result, dict)
        return result

    async def _events(run: str, kind: str, limit: int, offset: int) -> dict:
        result = await api_factory(timeout_s=30).get(_path(run, f"events/{kind}?limit={limit}&offset={offset}"))
        assert isinstance(result, dict)
        return result

    @mcp.tool(annotations=READ_ONLY)
    async def get_recording_report(
        run: str = "latest",
        section: Literal["overview", "quality", "shooter", "electrical", "intake", "encoders"] = "overview",
    ) -> dict:
        """Read an available analysis section for a replay, independent of robot hardware naming."""
        return await _report(run, section)

    @mcp.tool(annotations=READ_ONLY)
    async def get_recorded_event_page(
        category: Annotated[str, Field(min_length=1, max_length=48)],
        run: str = "latest", limit: Limit = 10, offset: Offset = 0,
    ) -> dict:
        """Read a page of a recorded event category by its advertised analysis category ID."""
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", category):
            raise ValueError("category must be a lowercase analysis category ID")
        return await _events(run, category, limit, offset)

    @mcp.tool(annotations=READ_ONLY)
    async def list_replays(search: Annotated[str, Field(max_length=120)] = "", limit: Limit = 10,
                           offset: Offset = 0) -> dict:
        """Find finalized runs, newest first. Resolve and reuse the session ID for multi-step analysis."""
        query = urlencode({"search": search, "limit": limit, "offset": offset})
        result = await api_factory().get(f"/api/reviews?{query}")
        assert isinstance(result, dict)
        return result

    @mcp.tool(annotations=READ_ONLY)
    async def list_recording_metadata(
        run_id: UUID | None = None, kind: Literal["replay", "debugger"] | None = None,
        limit: Limit = 10, offset: Offset = 0,
    ) -> dict:
        """List battery index (0–8), numeric robot version, and OpMode type for finalized recordings and debugger benchmarks.

        Results are newest first, with null for details that were never recorded. Use
        next_offset to page through results, or supply a recording or benchmark UUID.
        """
        params: dict[str, str | int] = {"limit": limit, "offset": offset}
        if run_id is not None:
            params["run_id"] = str(run_id)
        if kind is not None:
            params["kind"] = kind
        result = await api_factory().get(f"/api/reviews/metadata?{urlencode(params)}")
        assert isinstance(result, dict)
        return result

    @mcp.tool(annotations=READ_ONLY)
    async def get_debugger_result(run_id: UUID) -> dict:
        """Return a saved debugger benchmark result, including its manifest and analyzed report."""
        result = await api_factory(timeout_s=30).get(f"/api/debug/results/{run_id}")
        assert isinstance(result, dict)
        return result

    @mcp.tool(annotations=READ_ONLY)
    async def get_run_report(run: str = "latest") -> dict:
        """Summarize a saved run: sample cadence, missing samples, encoder flags, minimum voltage and event counts."""
        return await _report(run, "overview")

    @mcp.tool(annotations=READ_ONLY)
    async def get_recording_quality(run: str = "latest") -> dict:
        """Check clean closure, acquisition intervals, missing sequences, drops and per-channel coverage."""
        return await _report(run, "quality")

    @mcp.tool(annotations=READ_ONLY)
    async def list_recorded_signals(run: str = "latest") -> dict:
        """List recorded numeric signal IDs, units and counts of usable samples."""
        result = await api_factory(timeout_s=30).get(_path(run, "signals"))
        assert isinstance(result, dict)
        return result

    @mcp.tool(annotations=READ_ONLY)
    async def get_signal_window(start_s: Seconds, end_s: Seconds,
                                signals: Annotated[list[str], Field(min_length=1, max_length=8)],
                                run: str = "latest", points: Annotated[int, Field(ge=2, le=200)] = 80) -> dict:
        """Inspect up to eight numeric signals over a maximum 120 seconds from the first sample.

        Statistics use all observed window samples. The returned series is downsampled to points.
        """
        query = urlencode({"start": start_s, "end": end_s, "signals": signals, "points": points}, doseq=True)
        result = await api_factory(timeout_s=30).get(_path(run, f"window?{query}"))
        assert isinstance(result, dict)
        return result

    @mcp.tool(annotations=READ_ONLY)
    async def get_driver_input_window(
        start_s: Seconds = 0, end_s: Seconds = 10, run: str = "latest", driver: Literal[1, 2] | None = None,
        points: Annotated[int, Field(ge=2, le=100)] = 30,
        transition_offset: Offset = 0, transition_limit: Annotated[int, Field(ge=1, le=100)] = 50,
    ) -> dict:
        """Analyze recorded sticks, triggers, and buttons for one or both drivers over up to 120 seconds.

        Use the same run and elapsed window as get_signal_window to compare inputs with telemetry.
        Check time_origin and recorded_frame_count for missing data. Analog ranges use every
        frame in the window. Button changes are paginated independently of the sampled timeline.
        A change is first observed at t_s and may have occurred after previous_sample_s.
        """
        params = {"start": start_s, "end": end_s, "points": points,
                  "transition_offset": transition_offset, "transition_limit": transition_limit}
        if driver is not None:
            params["driver"] = driver
        query = urlencode(params)
        result = await api_factory(timeout_s=30).get(_path(run, f"driver-input?{query}"))
        assert isinstance(result, dict)
        return result

    @mcp.tool(annotations=READ_ONLY)
    async def get_pedro_follower_logs(
        run: str = "latest",
        start_s: Seconds | None = None,
        end_s: Seconds | None = None,
        limit: Annotated[int, Field(ge=1, le=500)] = 100,
        offset: Offset = 0,
        changes_only: bool = True,
    ) -> dict:
        """Inspect recorded PedroPathing Follower debug logs (followState, localizer, drivetrain, algorithm, mode, busy).

        Set changes_only=True (default) to return only frames where mode, busy, or followState changed,
        or changes_only=False for every recorded frame in the time window.
        """
        params: dict = {"limit": limit, "offset": offset, "changes_only": str(changes_only).lower()}
        if start_s is not None:
            params["start"] = start_s
        if end_s is not None:
            params["end"] = end_s
        query = urlencode(params)
        result = await api_factory(timeout_s=30).get(_path(run, f"pedro-follower?{query}"))
        assert isinstance(result, dict)
        return result

    @specialized_tool
    async def find_shooter_dips(run: str = "latest", limit: Limit = 10, offset: Offset = 0) -> dict:
        """Rank stable-target RPM drops by depth, with onset, trough, gate command, voltage, duty and recovery."""
        return await _events(run, "shooter_dips", limit, offset)

    @specialized_tool
    async def get_shooter_transitions(run: str = "latest", limit: Limit = 10, offset: Offset = 0) -> dict:
        """List shooter cold starts, coasting starts and target changes with observed readiness and overshoot."""
        return await _events(run, "shooter_transitions", limit, offset)

    @specialized_tool
    async def get_shooter_tracking(run: str = "latest") -> dict:
        """Analyze steady shooter targets, measured RPM error, full-duty time and voltage by target."""
        return await _report(run, "shooter")

    @mcp.tool(annotations=READ_ONLY)
    async def find_voltage_sags(run: str = "latest", limit: Limit = 10, offset: Offset = 0) -> dict:
        """Rank low-voltage episodes by minimum bus voltage and show timing, duration, and observed motor load."""
        return await _events(run, "voltage_sags", limit, offset)

    @mcp.tool(annotations=READ_ONLY)
    async def get_motor_current_report(run: str = "latest") -> dict:
        """Review per-motor current, peak times, integrated load and activity combinations in a saved run."""
        return await _report(run, "electrical")

    @specialized_tool
    async def find_intake_loads(run: str = "latest", limit: Limit = 10, offset: Offset = 0) -> dict:
        """Find sustained forward intake intervals with high current and slow measured encoder movement."""
        return await _events(run, "intake_loads", limit, offset)

    @mcp.tool(annotations=READ_ONLY)
    async def check_encoder_health(run: str = "latest") -> dict:
        """Check how often powered motors reported nonzero velocity. Missing samples or low exposure limit conclusions."""
        return await _report(run, "encoders")

    @specialized_tool
    async def get_feed_gate_windows(run: str = "latest", limit: Limit = 10, offset: Offset = 0) -> dict:
        """List open gate windows from the BIOBUZZ command proxy. These windows do not establish piece passage."""
        return await _events(run, "gate_windows", limit, offset)

    @specialized_tool
    async def compare_shooter_runs(baseline: str, candidate: str) -> dict:
        """Compare steady shooter metrics at shared RPM targets. Consider voltage and test conditions when interpreting deltas."""
        first, second = await asyncio.gather(_report(baseline, "shooter"), _report(candidate, "shooter"))
        a, b = (report["result"]["by_target"] for report in (first, second))
        targets = []
        for target in sorted(a.keys() & b.keys(), key=float):
            metrics = {}
            for key in ("measured_in_band_fraction", "saturated_fraction"):
                before, after = a[target][key], b[target][key]
                metrics[f"delta_{key}"] = after - before if before is not None and after is not None else None
            targets.append({"target_rpm": float(target), "baseline": a[target], "candidate": b[target], **metrics})
        return {"baseline": first["run"], "candidate": second["run"], "targets": targets}

    @mcp.tool(annotations=READ_ONLY)
    async def get_replay_plot(kind: Literal["overview", "shooter", "electrical"] = "overview",
                              run: str = "latest") -> Image:
        """Return a PNG overview, shooter-deceleration plot or electrical event plot for a saved run."""
        image = await api_factory(timeout_s=45).get_png(_path(run, f"plot/{kind}"))
        return Image(data=image, format="png")

    @mcp.tool(annotations=READ_ONLY)
    async def get_video_screenshot(run: str = "latest", t_s: Seconds = 0.0, video_index: int = 0) -> Image:
        """Return a JPEG screenshot from the recorded video at the given timestamp (t_s in seconds)."""
        import asyncio
        import os
        from pathlib import Path

        rec_root = os.environ.get("FTC_RECORDING_DIR")
        if rec_root:
            root = Path(rec_root)
            if run == "latest":
                dirs = sorted([d for d in root.iterdir() if d.is_dir()], key=lambda d: d.stat().st_mtime, reverse=True)
                if not dirs:
                    raise ValueError("No recordings found")
                session_dir = dirs[0]
            else:
                session_dir = root / run
            video_dir = session_dir / "video"
            mp4s = sorted((video_dir if video_dir.is_dir() else session_dir).glob("*.mp4"))
            if video_index < 0 or video_index >= len(mp4s):
                raise ValueError(f"Video index {video_index} not found (found {len(mp4s)} clips)")
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-ss", f"{max(0.0, t_s):.3f}", "-i", str(mp4s[video_index]),
                "-frames:v", "1", "-q:v", "3", "-f", "image2", "-c:v", "mjpeg", "pipe:1",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()
            if proc.returncode != 0 or not stdout:
                detail = (stderr.decode("utf-8", errors="replace").strip().splitlines() or ["ffmpeg failed"])[-1]
                raise RuntimeError(detail)
            return Image(data=stdout, format="jpeg")

        target = "latest" if run == "latest" else quote(run, safe="")
        image = await api_factory(timeout_s=30).get_png(f"/api/recordings/{target}/screenshot?t_s={t_s}&video_index={video_index}")
        return Image(data=image, format="jpeg")
