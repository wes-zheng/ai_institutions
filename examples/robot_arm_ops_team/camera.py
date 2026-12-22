import asyncio
import base64
import secrets
import time
from collections.abc import Callable
from io import BytesIO

import qrcode
from PIL import Image
from starlette.websockets import WebSocket, WebSocketDisconnect

PAIR_SECONDS = 120
CAPTURE_SECONDS = 5
PREVIEW_SECONDS = 4
IDLE_SECONDS = 12


def _validate_frame(data: bytes, preview: bool) -> None:
    dimension = 640 if preview else 1600
    if len(data) > (256 * 1024 if preview else 3 * 1024 * 1024):
        raise ValueError("camera frame too large")
    with Image.open(BytesIO(data), formats=["JPEG"]) as image:
        if max(image.size) > dimension:
            raise ValueError("camera resolution too large")
        image.load()


class Camera:
    def __init__(self, log: Callable):
        self.log = log
        self._code = self._session = ""
        self._expires = self._last_frame = 0.0
        self._socket: WebSocket | None = None
        self._detached = asyncio.Event()
        self._preview: bytes | None = None
        self._pending: asyncio.Future[bytes] | None = None
        self._request = ""

    @property
    def preview(self) -> bytes | None:
        if time.monotonic() - self._last_frame <= PREVIEW_SECONDS:
            return self._preview
        return None

    def state(self) -> dict:
        source = "webcam" if self._socket else None
        if self._session or (self._code and time.monotonic() < self._expires):
            source = "phone"
        return {"source": source, "connected": self.preview is not None}

    async def pair(self, public_url: str) -> dict:
        if not public_url.startswith("https://"):
            raise RuntimeError("Start a tunnel in Setup before pairing your phone.")
        previous = self._reset()
        self._code = secrets.token_urlsafe(32)
        self._expires = time.monotonic() + PAIR_SECONDS
        png = BytesIO()
        qrcode.make(f"{public_url.rstrip('/')}/camera#{self._code}", box_size=6).save(png)
        if previous:
            await previous.close()
        return {
            "qr": "data:image/png;base64," + base64.b64encode(png.getvalue()).decode(),
            "expires_in": PAIR_SECONDS,
        }

    def _detach(self) -> None:
        self._socket = self._preview = None
        self._detached.set()
        if self._pending and not self._pending.done():
            self._pending.set_exception(RuntimeError("camera disconnected during capture"))

    def _reset(self) -> WebSocket | None:
        self._code = self._session = ""
        socket = self._socket
        self._detach()
        return socket

    async def disconnect(self) -> None:
        socket = self._reset()
        if socket:
            await socket.close()

    async def webcam(self, socket: WebSocket) -> None:
        await socket.accept()
        previous = self._reset()
        await self._stream(socket, "webcam", previous)

    async def phone(self, socket: WebSocket) -> None:
        await socket.accept()
        try:
            message = await asyncio.wait_for(socket.receive(), timeout=5)
        except TimeoutError:
            await socket.close(code=1008)
            return
        if message["type"] == "websocket.disconnect":
            return
        token = message.get("text") or ""
        if not token.isascii() or not token:
            await socket.close(code=1008)
            return
        if time.monotonic() < self._expires and secrets.compare_digest(token, self._code):
            self._code = ""
            self._session = secrets.token_urlsafe(32)
        else:
            # A camera flip may reach us before the previous WebSocket closes
            if self._socket and secrets.compare_digest(token, self._session):
                try:
                    await asyncio.wait_for(self._detached.wait(), timeout=0.5)
                except TimeoutError:
                    await socket.close(code=1013)
                    return
            if self._socket or not secrets.compare_digest(token, self._session):
                await socket.close(code=1008)
                return
        await self._stream(socket, "phone")

    async def _stream(self, socket: WebSocket, source: str, previous: WebSocket | None = None) -> None:
        self._socket = socket
        self._detached.clear()
        try:
            if previous:
                await previous.close()
                if self._socket is not socket:
                    return
            self.log("camera", "Camera connected", "success", {"source": source})
            await socket.send_json({"type": "ready", "session": self._session})
            while self._socket is socket:
                message = await asyncio.wait_for(socket.receive(), timeout=IDLE_SECONDS)
                if message["type"] == "websocket.disconnect":
                    return
                data = message.get("bytes") or b""
                # Previews are JPEGs. A still carries the 16-byte capture ID first.
                preview = data.startswith(b"\xff\xd8")
                pending = self._pending
                if not preview:
                    if not pending or not data.startswith(self._request.encode()):
                        continue
                    data = data[16:]
                await asyncio.to_thread(_validate_frame, data, preview)
                if self._socket is not socket:
                    return
                if preview:
                    self._last_frame = time.monotonic()
                    self._preview = data
                elif pending and pending is self._pending and not pending.done():
                    pending.set_result(data)
        except TimeoutError:
            if self._socket is socket:
                self.log("camera", "Camera timed out", "error", {"source": source})
                await socket.close(code=1001)
        except (OSError, ValueError, Image.DecompressionBombError):
            if self._socket is socket:
                self.log("camera", "Invalid camera frame", "error", {"source": source})
                await socket.close(code=1003)
        except WebSocketDisconnect:
            pass
        finally:
            if self._socket is socket:
                self._detach()
            self.log("camera", "Camera disconnected", "success", {"source": source})

    async def capture(self) -> tuple[bytes, str]:
        state = self.state()
        if not self._socket or not state["connected"]:
            raise RuntimeError("camera offline or stale, reconnect and check the preview")
        if self._pending:
            raise RuntimeError("another camera capture is in progress")
        self._request = secrets.token_hex(8)
        self._pending = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(CAPTURE_SECONDS):
                await self._socket.send_json({"type": "capture", "id": self._request})
                return await self._pending, state["source"]
        except TimeoutError:
            raise RuntimeError("camera timed out waiting for a fresh frame") from None
        except (OSError, WebSocketDisconnect):
            raise RuntimeError("camera disconnected during capture") from None
        finally:
            self._pending = None
