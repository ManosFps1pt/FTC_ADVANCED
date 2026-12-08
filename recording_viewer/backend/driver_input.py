"""Read and summarize the gamepad snapshots on a saved replay's clock."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from functools import lru_cache
from math import isfinite
from pathlib import Path

from google.protobuf.message import DecodeError

from recording_viewer.mainteleop_analysis import decode_recorded_frame
from web_driver_station.backend.ftclog import iter_records
from web_driver_station.backend.protocol import robot_data_pb2 as wire

AXES = ("leftStickX", "leftStickY", "rightStickX", "rightStickY", "leftTrigger", "rightTrigger")
GAMEPADS = ("gamepad1", "gamepad2")
NS_PER_SECOND = 1_000_000_000


@dataclass(frozen=True, slots=True)
class Frame:
    ns: int
    axes: tuple[float | None, ...]
    buttons: frozenset[str]

    def sample(self, origin: int) -> dict:
        return {
            "t_s": (self.ns - origin) / NS_PER_SECOND,
            "axes": dict(zip(AXES, self.axes)),
            "buttons_held": sorted(self.buttons),
        }


@lru_cache(maxsize=2)
def load_driver_input(streams: tuple[Path, ...], fingerprint: str) -> tuple[int | None, dict[str, list[Frame]]]:
    """Reuse indexed captures until the finalized streams' fingerprint changes."""
    first_snapshot = None
    controllers: dict[str, list[Frame]] = {gamepad: [] for gamepad in GAMEPADS}
    schema_maps = {}
    for stream in streams:
        for record in iter_records(stream):
            try:
                envelope = wire.Envelope.FromString(record.protobuf_frame)
                body = envelope.WhichOneof("body")
                if body not in {"schema", "sample_batch", "gamepad"}:
                    continue
                payloads = decode_recorded_frame(envelope, schema_maps)
            except (DecodeError, ValueError):
                continue
            for payload in payloads:
                ns = int(payload["robotTimeNs"])
                if payload["type"] == "sample":
                    first_snapshot = ns if first_snapshot is None else min(first_snapshot, ns)
                elif payload["type"] == "gamepad":
                    for gamepad in GAMEPADS:
                        if envelope.gamepad.HasField(gamepad):
                            data = payload["data"][gamepad]
                            controllers[gamepad].append(Frame(
                                ns,
                                tuple(data[name] if isfinite(data[name]) else None for name in AXES),
                                frozenset(name for name, value in data.items() if value is True),
                            ))
    for frames in controllers.values():
        frames.sort(key=lambda frame: frame.ns)
    return first_snapshot, controllers


def summarize_driver_input(
    first_snapshot: int | None, controllers: dict[str, list[Frame]], *, start: float, end: float,
    driver: int | None, points: int, transition_offset: int, transition_limit: int,
) -> dict:
    if first_snapshot is not None:
        origin, time_origin = first_snapshot, "first_telemetry_snapshot"
    else:
        origin = min((frames[0].ns for frames in controllers.values() if frames), default=None)
        time_origin = "first_gamepad_frame" if origin is not None else None

    origin = origin if origin is not None else 0
    start_ns = origin + round(start * NS_PER_SECOND)
    end_ns = origin + round(end * NS_PER_SECOND)
    results = {}
    transitions = []
    for number, (gamepad, frames) in enumerate(controllers.items(), start=1):
        if driver is not None and driver != number:
            continue
        left = bisect_left(frames, start_ns, key=lambda frame: frame.ns)
        right = bisect_right(frames, end_ns, lo=left, key=lambda frame: frame.ns)
        before = frames[left - 1] if left else None
        window = frames[left:right]
        count = len(window)
        selected = window if count <= points else [window[i * (count - 1) // (points - 1)] for i in range(points)]
        axis_ranges = {}
        for index, name in enumerate(AXES):
            values = [frame.axes[index] for frame in window if frame.axes[index] is not None]
            axis_ranges[name] = {"min": min(values), "max": max(values)} if values else None
        results[gamepad] = {
            "recorded_frame_count": len(frames),
            "window_frame_count": count,
            "state_before_window": before.sample(origin) if before else None,
            "samples": [frame.sample(origin) for frame in selected],
            "axis_ranges": axis_ranges,
            "largest_sample_gap_s": max(
                ((following.ns - preceding.ns) / NS_PER_SECOND for preceding, following in zip(window, window[1:])),
                default=None,
            ),
        }
        previous = before
        for frame in window:
            if previous is not None and previous.buttons != frame.buttons:
                transitions.append({
                    "t_s": (frame.ns - origin) / NS_PER_SECOND,
                    "driver": number,
                    "pressed": sorted(frame.buttons - previous.buttons),
                    "released": sorted(previous.buttons - frame.buttons),
                    "previous_sample_s": (previous.ns - origin) / NS_PER_SECOND,
                })
            previous = frame

    transitions.sort(key=lambda entry: entry["t_s"])
    next_offset = transition_offset + transition_limit
    return {
        "time_origin": time_origin, "start_s": start, "end_s": end,
        "gamepads": results,
        "button_transitions": transitions[transition_offset:next_offset],
        "transition_count": len(transitions),
        "next_transition_offset": next_offset if next_offset < len(transitions) else None,
    }
