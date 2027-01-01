"""Turret Servo Lab — Python-hosted FTC shooter visualization.

Serves a browser UI that controls a servo-driven turret on the real robot.glb
over the real field.glb. All servo/tracking/shot math runs in Python; the
browser is a thin WebGL renderer + control surface.

Run from workspace root:
    .\.venv-web\Scripts\python.exe -m robot_live_animation.turret_servo_server
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import mimetypes
import struct
import threading
import webbrowser
from pathlib import Path
from typing import Any, Callable

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
VIEWER_DIR = Path(__file__).resolve().parent  # HTML lives here

# Ensure .glb MIME type is known on Windows
mimetypes.add_type("model/gltf-binary", ".glb")
mimetypes.add_type("application/json", ".json")

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

# ---------------------------------------------------------------------------
# Servo physics constants (from the two-stage signal-chain theory)
# ---------------------------------------------------------------------------
SERVO_FAMILIES: dict[str, dict[str, float | str]] = {
    "gobilda": {
        "label": "goBILDA 2000 Series",
        "K": 0.150,        # deg / us
        "R_full": 300.0,   # deg per 1.0 span of setPosition at 500-2500 us
        "R_default": 270.0,# deg per 1.0 span at 600-2400 us
    },
    "axon": {
        "label": "Axon MAX/MINI MK2",
        "K": 0.175,
        "R_full": 350.0,
        "R_default": 315.0,
    },
}

PWM_RANGES: dict[str, dict[str, float | str]] = {
    "full":   {"T_min": 500.0, "T_max": 2500.0, "label": "500–2500 µs (Full Range)"},
    "default":{"T_min": 600.0, "T_max": 2400.0, "label": "600–2400 µs (Default)"},
}

T0 = 1500.0  # neutral pulse width, µs

IN_TO_M = 0.0254
FIELD_HALF_IN = 70.75
FIELD_HALF_M = FIELD_HALF_IN * IN_TO_M

# Turret pivot offset in robot-local metres (+x forward, +y left)
TURRET_OFFSET_LOCAL = {"x": 0.04, "y": 0.0}

# Hive / goal target in field coordinates (metres)
TARGET_FIELD = {"x": 0.0, "y": 2.5}

# Release height for ballistic calc (metres)
RELEASE_HEIGHT = 0.55
G = 9.81


def wrap_pi(a: float) -> float:
    return ((a + math.pi) % (2 * math.pi) + 2 * math.pi) % (2 * math.pi) - math.pi


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


# ---------------------------------------------------------------------------
# HTML client (served at /)
# ---------------------------------------------------------------------------
HTML_PATH = VIEWER_DIR / "turret_servo_lab.html"


def _read_html() -> str:
    return HTML_PATH.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# WebSocket helpers (mirror server.py so the two are self-consistent)
# ---------------------------------------------------------------------------
def _encode_ws_text(payload: str) -> bytes:
    data = payload.encode("utf-8")
    n = len(data)
    if n < 126:
        header = struct.pack("!BB", 0x81, n)
    elif n < 65536:
        header = struct.pack("!BBH", 0x81, 126, n)
    else:
        header = struct.pack("!BBQ", 0x81, 127, n)
    return header + data


async def _read_ws_frame(reader: asyncio.StreamReader) -> tuple[int, bytes] | None:
    try:
        b1, b2 = await reader.readexactly(2)
    except Exception:
        return None
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack("!H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", await reader.readexactly(8))[0]
    mask = await reader.readexactly(4) if masked else b""
    payload = await reader.readexactly(length) if length else b""
    if masked and length:
        payload = bytes(payload[i] ^ mask[i % 4] for i in range(length))
    return opcode, payload


class TurretServoServer:
    """Serves the turret servo lab HTML, GLB assets, and live WebSocket state."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        open_browser: bool = True,
    ) -> None:
        self.host = host
        self.requested_port = port
        self.port = port
        self._open_browser = open_browser
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._clients: set[asyncio.StreamWriter] = set()
        self._server: asyncio.AbstractServer | None = None
        self._last_state: dict[str, Any] | None = None

        # ----- mutable state (updated by WebSocket commands) -----
        self.family = "gobilda"
        self.pw_range = "full"
        self.pwm = 1500.0
        self.u0 = 0.5
        self.gear = 1.0
        self.dir = 1  # +1 CCW, -1 CW
        self.vx = 0.0
        self.vy = 0.0
        self.omega_deg_s = 0.0
        self.kv = 0.04
        self.lead = True
        self.exit_vel = 5.0
        self.hood_deg = 25.0
        self.path_show = True
        self.path_follow = True
        self.waypoints: list[dict[str, float]] = []
        self.robot = {"x": 0.0, "y": 0.0, "heading_deg": 0.0}
        self.target = {"x": TARGET_FIELD["x"], "y": TARGET_FIELD["y"]}

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    def start(self) -> str:
        if self._thread is not None and self._thread.is_alive():
            return self.url
        self._ready.clear()
        self._thread = threading.Thread(target=self._run_loop, name="TurretServoServer", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5.0)
        if self._open_browser:
            webbrowser.open(self.url)
        return self.url

    def stop(self) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return

        async def _shutdown() -> None:
            for writer in list(self._clients):
                writer.close()
            self._clients.clear()
            if self._server is not None:
                self._server.close()
                await self._server.wait_closed()
            cur = asyncio.current_task()
            pending = [t for t in asyncio.all_tasks() if t is not cur and not t.done()]
            for t in pending:
                t.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            loop.stop()

        fut = asyncio.run_coroutine_threadsafe(_shutdown(), loop)
        try:
            fut.result(timeout=2.0)
        except Exception:
            pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def broadcast_state(self, state: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed() or not self._clients:
            return
        frame = _encode_ws_text(json.dumps({"type": "state", "data": state}, separators=(",", ":")))
        loop.call_soon_threadsafe(self._send_frame_nowait, frame)

    def _send_frame_nowait(self, frame: bytes) -> None:
        dead: list[asyncio.StreamWriter] = []
        for writer in self._clients:
            if writer.is_closing():
                dead.append(writer)
                continue
            try:
                writer.write(frame)
            except Exception:
                dead.append(writer)
        for writer in dead:
            self._clients.discard(writer)

    def _run_loop(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
            self._loop.run_forever()
        finally:
            self._loop.close()

    async def _serve(self) -> None:
        self._server = await asyncio.start_server(self._handle_conn, self.host, self.requested_port)
        sock = self._server.sockets[0]
        self.port = int(sock.getsockname()[1])
        self._ready.set()

    # ------------------------------------------------------------------
    # connection handling
    # ------------------------------------------------------------------
    async def _handle_conn(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
        except Exception:
            writer.close()
            return

        lines = raw_head.decode("latin1").split("\r\n")
        if not lines or " " not in lines[0]:
            writer.close()
            return
        method, path, *_ = lines[0].split(" ")
        route = path.split("?", 1)[0]
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        if route == "/ws" and headers.get("upgrade", "").lower() == "websocket":
            await self._handle_ws(reader, writer, headers)
            return

        content_len = int(headers.get("content-length", "0") or "0")
        body = await reader.readexactly(content_len) if content_len > 0 else b""
        await self._handle_http(writer, method.upper(), route, body)

    async def _handle_ws(self, reader, writer, headers) -> None:
        key = headers.get("sec-websocket-key", "")
        accept = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
        resp = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        )
        writer.write(resp.encode("ascii"))
        await writer.drain()
        self._clients.add(writer)
        writer.write(_encode_ws_text(json.dumps({"type": "state", "data": self.compute_state()}, separators=(",", ":"))))
        await writer.drain()

        try:
            while True:
                frame = await _read_ws_frame(reader)
                if frame is None:
                    break
                opcode, payload = frame
                if opcode == 0x8:
                    break
                if opcode == 0x9:
                    writer.write(struct.pack("!BB", 0x8A, len(payload)) + payload)
                    await writer.drain()
                    continue
                if opcode == 0x1 and payload:
                    try:
                        cmd = json.loads(payload.decode("utf-8"))
                        self.handle_command(cmd)
                        self.broadcast_state(self.compute_state())
                    except Exception:
                        pass
        finally:
            self._clients.discard(writer)
            writer.close()

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------
    async def _handle_http(self, writer, method, route, body) -> None:
        try:
            if method == "GET" and route in ("/", "/index.html"):
                self._send_file(writer, HTML_PATH, "text/html; charset=utf-8")
            elif method == "GET" and route == "/assets/field.glb":
                self._send_file(writer, ASSETS_DIR / "field.glb", "model/gltf-binary", cache=True)
            elif method == "GET" and route == "/assets/field_lod_v2.glb":
                self._send_file(writer, ASSETS_DIR / "field_lod_v2.glb", "model/gltf-binary", cache=True)
            elif method == "GET" and route == "/assets/robot.glb":
                self._send_file(writer, ASSETS_DIR / "robot.glb", "model/gltf-binary", cache=True)
            elif method == "GET" and route == "/assets/robot_rig.json":
                self._send_file(writer, ASSETS_DIR / "robot_rig.json", "application/json; charset=utf-8")
            elif method == "GET" and route == "/api/state":
                self._send_json(writer, 200, self.compute_state())
            elif method == "POST" and route == "/api/command":
                cmd = json.loads(body.decode("utf-8") or "{}")
                self.handle_command(cmd)
                self.broadcast_state(self.compute_state())
                self._send_json(writer, 200, {"ok": True})
            else:
                self._send_json(writer, 404, {"error": "Not found"})
            await writer.drain()
        finally:
            writer.close()

    @staticmethod
    def _send_json(writer, status, data) -> None:
        raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
        hdr = (
            f"HTTP/1.1 {status} OK\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(raw)}\r\n"
            "Cache-Control: no-store\r\n"
            "Connection: close\r\n\r\n"
        )
        writer.write(hdr.encode("ascii") + raw)

    @staticmethod
    def _send_file(writer, path: Path, content_type: str, *, cache: bool = False) -> None:
        if not path.is_file():
            TurretServoServer._send_json(writer, 404, {"error": f"Missing {path.name}"})
            return
        raw = path.read_bytes()
        cache_hdr = "public, max-age=3600" if cache else "no-store"
        hdr = (
            "HTTP/1.1 200 OK\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(raw)}\r\n"
            f"Cache-Control: {cache_hdr}\r\n"
            "Connection: close\r\n\r\n"
        )
        writer.write(hdr.encode("ascii") + raw)

    # ------------------------------------------------------------------
    # command handling
    # ------------------------------------------------------------------
    def handle_command(self, cmd: dict[str, Any]) -> None:
        name = str(cmd.get("cmd", "")).strip()
        args = cmd.get("args", {}) or {}
        with self._lock:
            if name == "set_servo":
                if "family" in args:
                    self.family = str(args["family"])
                if "pw_range" in args:
                    self.pw_range = str(args["pw_range"])
                if "pwm" in args:
                    self.pwm = float(args["pwm"])
                if "u0" in args:
                    self.u0 = float(args["u0"])
                if "gear" in args:
                    self.gear = float(args["gear"])
                if "dir" in args:
                    self.dir = -1 if args["dir"] == -1 else 1
            elif name == "set_motion":
                if "vx" in args:
                    self.vx = float(args["vx"])
                if "vy" in args:
                    self.vy = float(args["vy"])
                if "omega" in args:
                    self.omega_deg_s = float(args["omega"])
                if "kv" in args:
                    self.kv = float(args["kv"])
                if "lead" in args:
                    self.lead = bool(args["lead"])
            elif name == "set_shot":
                if "exit_vel" in args:
                    self.exit_vel = float(args["exit_vel"])
                if "hood_deg" in args:
                    self.hood_deg = float(args["hood_deg"])
            elif name == "set_path":
                if "show" in args:
                    self.path_show = bool(args["show"])
                if "follow" in args:
                    self.path_follow = bool(args["follow"])
                if "add" in args:
                    self.waypoints.append({"x": float(args["add"][0]), "y": float(args["add"][1])})
                if args.get("clear"):
                    self.waypoints = []
            elif name == "set_pose":
                self.robot["x"] = float(args.get("x", self.robot["x"]))
                self.robot["y"] = float(args.get("y", self.robot["y"]))
                self.robot["heading_deg"] = float(args.get("heading_deg", self.robot["heading_deg"]))
            elif name == "set_target":
                if "x" in args:
                    self.target["x"] = float(args["x"])
                if "y" in args:
                    self.target["y"] = float(args["y"])
            elif name == "reset":
                self.family = "gobilda"
                self.pw_range = "full"
                self.pwm = 1500.0
                self.u0 = 0.5
                self.gear = 1.0
                self.dir = 1
                self.vx = 0.0
                self.vy = 0.0
                self.omega_deg_s = 0.0
                self.kv = 0.04
                self.lead = True
                self.exit_vel = 5.0
                self.hood_deg = 25.0
                self.path_show = True
                self.path_follow = True
                self.waypoints = []
                self.robot = {"x": 0.0, "y": 0.0, "heading_deg": 0.0}
                self.target = {"x": TARGET_FIELD["x"], "y": TARGET_FIELD["y"]}

    # ------------------------------------------------------------------
    # computation (servo + tracking + shot)
    # ------------------------------------------------------------------
    def compute_state(self) -> dict[str, Any]:
        with self._lock:
            family = SERVO_FAMILIES[self.family]
            pw = PWM_RANGES[self.pw_range]
            K = float(family["K"])
            R = float(family["R_full"] if self.pw_range == "full" else family["R_default"])
            T_min = float(pw["T_min"])
            T_max = float(pw["T_max"])
            u0 = self.u0
            gear = self.gear
            direction = self.dir
            pwm = self.pwm
            vx = self.vx
            vy = self.vy
            omega = self.omega_deg_s * math.pi / 180.0
            kv = self.kv
            lead = self.lead
            exit_vel = self.exit_vel
            hood_deg = self.hood_deg
            x_off = TURRET_OFFSET_LOCAL["x"]
            y_off = TURRET_OFFSET_LOCAL["y"]
            rx, ry, rpsi = self.robot["x"], self.robot["y"], self.robot["heading_deg"]
            tx, ty = self.target["x"], self.target["y"]
            waypoints = list(self.waypoints)

        # --- servo two-stage chain ---
        u = clamp((pwm - T_min) / (T_max - T_min), 0.0, 1.0)
        theta_shaft = K * (pwm - T0)  # deg relative to neutral
        theta_turret = direction * (u - u0) * R / gear  # deg

        # --- field-to-turret kinematics ---
        psi = rpsi * math.pi / 180.0
        x_t = rx + math.cos(psi) * x_off - math.sin(psi) * y_off
        y_t = ry + math.sin(psi) * x_off + math.cos(psi) * y_off

        dx = tx - x_t
        dy = ty - y_t
        dist = math.hypot(dx, dy)
        theta_field = math.atan2(dy, dx)
        theta_rel = wrap_pi(theta_field - psi)

        # turret pivot velocity (field frame)
        v_tx = vx - omega * (x_off * math.sin(psi) + y_off * math.cos(psi))
        v_ty = vy + omega * (x_off * math.cos(psi) - y_off * math.sin(psi))

        # target angular rate
        theta_dot_field = (dy * v_tx - dx * v_ty) / (dx * dx + dy * dy) if dist > 1e-4 else 0.0
        theta_dot_target = theta_dot_field - omega

        # velocity feedforward on position setpoint
        lead_rad = kv * theta_dot_target if lead else 0.0
        theta_cmd_rel = wrap_pi(theta_rel + lead_rad)

        # --- shot / exit velocity (ballistic, m/s not RPM) ---
        theta = hood_deg * math.pi / 180.0
        v0 = exit_vel
        t_flight = (v0 * math.sin(theta) + math.sqrt((v0 * math.sin(theta)) ** 2 + 2 * G * RELEASE_HEIGHT)) / G
        shot_range = v0 * math.cos(theta) * t_flight

        # --- path following (simple dead reckoning toward nearest waypoint) ---
        path_active = False
        if self.path_follow and waypoints:
            nearest = waypoints[0]
            min_d = math.hypot(rx - nearest["x"], ry - nearest["y"])
            for wp in waypoints:
                d = math.hypot(rx - wp["x"], ry - wp["y"])
                if d < min_d:
                    min_d = d
                    nearest = wp
            path_active = min_d > 0.15

        return {
            "servo": {
                "family": self.family,
                "family_label": str(family["label"]),
                "pw_range": self.pw_range,
                "pw_label": str(pw["label"]),
                "pwm": round(pwm, 1),
                "u": round(u, 4),
                "R": round(R, 1),
                "theta_shaft_deg": round(theta_shaft, 2),
                "theta_turret_deg": round(theta_turret, 2),
                "direction": direction,
                "u0": u0,
                "gear": gear,
            },
            "tracking": {
                "x_t": round(x_t, 3),
                "y_t": round(y_t, 3),
                "theta_rel_deg": round(theta_rel * 180 / math.pi, 2),
                "theta_cmd_rel_deg": round(theta_cmd_rel * 180 / math.pi, 2),
                "theta_dot_target_deg_s": round(theta_dot_target * 180 / math.pi, 2),
                "lead_rad": round(lead_rad, 4),
                "dist_m": round(dist, 3),
            },
            "shot": {
                "exit_vel_m_s": round(exit_vel, 2),
                "hood_deg": round(hood_deg, 1),
                "t_flight_s": round(t_flight, 3),
                "range_m": round(shot_range, 2),
            },
            "motion": {
                "vx": round(vx, 2),
                "vy": round(vy, 2),
                "omega_deg_s": round(self.omega_deg_s, 1),
                "kv": round(kv, 3),
                "lead": lead,
            },
            "robot": {"x": round(rx, 3), "y": round(ry, 3), "heading_deg": round(rpsi, 1)},
            "target": {"x": tx, "y": ty},
            "path": {"show": self.path_show, "follow": self.path_follow, "active": path_active, "waypoints": waypoints},
        }


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Turret Servo Lab — Python-hosted FTC shooter visualization")
    parser.add_argument("--no-browser", action="store_true", help="Start server without opening a browser tab")
    parser.add_argument("--port", type=int, default=0, help="HTTP/WebSocket port (default: ephemeral free port)")
    args = parser.parse_args()

    server = TurretServoServer(open_browser=not args.no_browser, port=args.port)
    try:
        url = server.start()
        print(f"Turret Servo Lab running at: {url}")
        print("Serving real field.glb and robot.glb from ./assets/")
        print("Press Ctrl+C to stop.")
        while True:
            import time
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.stop()


if __name__ == "__main__":
    main()
