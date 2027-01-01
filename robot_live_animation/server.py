"""Zero-dependency asyncio HTTP + RFC-6455 WebSocket server for the live 3D robot viewer."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import mimetypes
import struct
import threading
from pathlib import Path
from typing import Any, Callable

VIEWER_DIR = Path(__file__).resolve().parent / "viewer"
ASSETS_DIR = Path(__file__).resolve().parent / "assets"
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

# Ensure .glb MIME type is known on Windows
mimetypes.add_type("model/gltf-binary", ".glb")
mimetypes.add_type("application/json", ".json")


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
    except (asyncio.IncompleteReadError, ConnectionError):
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


class LiveViewerServer:
    """Serves the 3D WebGL2 viewer, GLB asset, and live WebSocket state stream."""

    def __init__(
        self,
        get_state: Callable[[], dict[str, Any]],
        on_command: Callable[[dict[str, Any]], Any],
        host: str = "127.0.0.1",
        port: int = 0,
    ) -> None:
        self._get_state = get_state
        self._on_command = on_command
        self.host = host
        self.requested_port = port
        self.port: int = port
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._clients: set[asyncio.StreamWriter] = set()
        self._server: asyncio.AbstractServer | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    def start(self) -> str:
        if self._thread is not None and self._thread.is_alive():
            return self.url
        self._ready.clear()
        self._thread = threading.Thread(target=self._run_loop, name="RobotLiveViewerServer", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5.0)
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
        """Push a state frame to all connected WebSocket viewers without blocking."""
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

    async def _handle_ws(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        headers: dict[str, str],
    ) -> None:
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
        # Send immediate initial state
        init_payload = json.dumps({"type": "state", "data": self._get_state()}, separators=(",", ":"))
        writer.write(_encode_ws_text(init_payload))
        await writer.drain()

        try:
            while True:
                frame = await _read_ws_frame(reader)
                if frame is None:
                    break
                opcode, payload = frame
                if opcode == 0x8:  # Close
                    break
                if opcode == 0x9:  # Ping -> Pong
                    writer.write(struct.pack("!BB", 0x8A, len(payload)) + payload)
                    await writer.drain()
                    continue
                if opcode == 0x1 and payload:
                    try:
                        cmd = json.loads(payload.decode("utf-8"))
                        self._on_command(cmd)
                    except Exception:
                        pass
        finally:
            self._clients.discard(writer)
            writer.close()

    async def _handle_http(
        self,
        writer: asyncio.StreamWriter,
        method: str,
        route: str,
        body: bytes,
    ) -> None:
        try:
            if method == "GET" and route in ("/", "/index.html"):
                self._send_file(writer, VIEWER_DIR / "index.html", "text/html; charset=utf-8")
            elif method == "GET" and route == "/assets/robot.glb":
                self._send_file(writer, ASSETS_DIR / "robot.glb", "model/gltf-binary", cache=True)
            elif method == "GET" and route == "/assets/field_lod_v2.glb":
                self._send_file(writer, ASSETS_DIR / "field_lod_v2.glb", "model/gltf-binary", cache=True)
            elif method == "GET" and route == "/assets/field_lod.glb":
                self._send_file(writer, ASSETS_DIR / "field_lod.glb", "model/gltf-binary", cache=True)
            elif method == "GET" and route == "/assets/field.glb":
                self._send_file(writer, ASSETS_DIR / "field.glb", "model/gltf-binary", cache=True)
            elif method == "GET" and route == "/assets/robot_rig.json":
                self._send_file(writer, ASSETS_DIR / "robot_rig.json", "application/json; charset=utf-8")
            elif method == "GET" and route == "/api/state":
                self._send_json(writer, 200, self._get_state())
            elif method == "POST" and route == "/api/command":
                cmd = json.loads(body.decode("utf-8") or "{}")
                result = self._on_command(cmd)
                self._send_json(writer, 200, {"ok": True, "result": result})
            else:
                self._send_json(writer, 404, {"error": "Not found"})
            await writer.drain()
        finally:
            writer.close()

    @staticmethod
    def _send_json(writer: asyncio.StreamWriter, status: int, data: Any) -> None:
        raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
        reason = "OK" if status == 200 else "Not Found"
        hdr = (
            f"HTTP/1.1 {status} {reason}\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(raw)}\r\n"
            "Cache-Control: no-store\r\n"
            "Connection: close\r\n\r\n"
        )
        writer.write(hdr.encode("ascii") + raw)

    @staticmethod
    def _send_file(
        writer: asyncio.StreamWriter,
        path: Path,
        content_type: str,
        *,
        cache: bool = False,
    ) -> None:
        if not path.is_file():
            LiveViewerServer._send_json(writer, 404, {"error": f"Missing {path.name}"})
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
