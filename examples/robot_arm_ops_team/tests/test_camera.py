import asyncio
import json
from io import BytesIO
from unittest.mock import Mock

import pytest
from PIL import Image
from starlette.websockets import WebSocket

import camera
from camera import Camera

pytestmark = pytest.mark.asyncio


def jpeg(color="blue", width=80):
    buffer = BytesIO()
    Image.new("RGB", (width, 40), color).save(buffer, "JPEG")
    return buffer.getvalue()


class Browser:
    def __init__(self, handler):
        self.incoming = asyncio.Queue()
        self.outgoing = asyncio.Queue()
        self.incoming.put_nowait({"type": "websocket.connect"})
        socket = WebSocket({"type": "websocket"}, self.incoming.get, self.outgoing.put)
        self.task = asyncio.create_task(handler(socket))

    async def receive(self):
        return await asyncio.wait_for(self.outgoing.get(), timeout=1)

    async def start(self, token=None, *, close_code=1008):
        assert (await self.receive())["type"] == "websocket.accept"
        if token is not None:
            self.incoming.put_nowait({"type": "websocket.receive", "text": token})
        message = await self.receive()
        if message["type"] == "websocket.close":
            assert message["code"] == close_code
            await self.task
            return None
        return json.loads(message["text"])["session"]

    async def preview(self, device):
        self.send(jpeg())
        async with asyncio.timeout(1):
            while not device.preview:
                await asyncio.sleep(0.001)

    def send(self, data):
        self.incoming.put_nowait({"type": "websocket.receive", "bytes": data})

    async def close(self):
        self.incoming.put_nowait({"type": "websocket.disconnect", "code": 1000})
        await self.task


@pytest.fixture
def device():
    return Camera(Mock())


async def test_pairing_is_single_use_with_revocable_resume(device):
    pairing = await device.pair("https://phone.example")
    assert pairing["qr"].startswith("data:image/png;base64,")
    assert pairing["expires_in"] == 120
    code = device._code
    phone = Browser(device.phone)
    session = await phone.start(code)
    assert session and session != code
    assert await Browser(device.phone).start(code) is None
    assert await Browser(device.phone).start(session, close_code=1013) is None
    await phone.close()
    assert device.state() == {"source": "phone", "connected": False}
    assert await Browser(device.phone).start(code) is None
    resumed = Browser(device.phone)
    assert await resumed.start(session) == session
    await resumed.preview(device)
    assert device.state() == {"source": "phone", "connected": True}
    await device.disconnect()
    await resumed.close()
    assert device.state() == {"source": None, "connected": False}
    assert await Browser(device.phone).start(session) is None


@pytest.mark.parametrize("revoke", [False, True])
async def test_phone_flip_while_old_connection_is_closing(device, revoke):
    await device.pair("https://phone.example")
    original = Browser(device.phone)
    session = await original.start(device._code)
    await original.preview(device)
    replacement = Browser(device.phone)
    resume = asyncio.create_task(replacement.start(session))
    # The new connection can arrive before the old close crosses the tunnel
    await asyncio.sleep(0.02)
    if revoke:
        await device.disconnect()
    await original.close()
    assert await resume == (None if revoke else session)
    assert not device.state()["connected"]
    if not revoke:
        await replacement.preview(device)
        await replacement.close()


async def test_expired_replaced_and_invalid_pairing(device):
    with pytest.raises(RuntimeError, match="tunnel"):
        await device.pair("")
    await device.pair("https://phone.example")
    old = device._code
    await device.pair("https://phone.example")
    for token in (old, "", "🔓", "guess"):
        assert await Browser(device.phone).start(token) is None
    device._expires = 0
    assert await Browser(device.phone).start(device._code) is None
    assert device.state()["source"] is None


@pytest.mark.parametrize("source", ["webcam", "phone"])
async def test_capture_waits_for_matching_still_ignores_preview_and_replay(device, source):
    with pytest.raises(RuntimeError, match="offline"):
        await device.capture()
    browser = Browser(getattr(device, source))
    if source == "phone":
        await device.pair("https://phone.example")
    await browser.start(device._code or None)
    await browser.preview(device)
    capture = asyncio.create_task(device.capture())
    request = json.loads((await browser.receive())["text"])
    assert request["type"] == "capture"
    with pytest.raises(RuntimeError, match="in progress"):
        await device.capture()
    browser.send(jpeg("green"))
    browser.send(b"old-request-id!!" + jpeg())
    full = jpeg("red", 1600)
    browser.send(request["id"].encode() + full)
    assert await capture == (full, source)
    assert device.preview == jpeg("green")
    await browser.close()
    assert device.preview is None


async def test_stale_preview_timeout_and_disconnect(device, monkeypatch):
    browser = Browser(device.webcam)
    await browser.start()
    await browser.preview(device)
    device._last_frame -= 10
    assert device.preview is None
    with pytest.raises(RuntimeError, match="stale"):
        await device.capture()
    await browser.preview(device)
    monkeypatch.setattr(camera, "CAPTURE_SECONDS", 0.02)
    with pytest.raises(RuntimeError, match="timed out"):
        await device.capture()
    await browser.receive()
    monkeypatch.setattr(camera, "CAPTURE_SECONDS", 5)
    capture = asyncio.create_task(device.capture())
    await browser.receive()
    await browser.close()
    with pytest.raises(RuntimeError, match="disconnected"):
        await capture


@pytest.mark.parametrize("invalid_frame", [b"\xff\xd8broken", jpeg(width=641), b"\xff\xd8" + bytes(262144)])
async def test_invalid_frame_never_reaches_dashboard(device, invalid_frame):
    browser = Browser(device.webcam)
    await browser.start()
    browser.send(invalid_frame)
    assert (await browser.receive())["code"] == 1003
    await browser.close()
    assert device.preview is None


async def test_switching_to_webcam_revokes_phone_and_clears_last_preview(device):
    await device.pair("https://phone.example")
    phone = Browser(device.phone)
    session = await phone.start(device._code)
    await phone.preview(device)
    webcam = Browser(device.webcam)
    await webcam.start()
    await phone.close()
    assert device.state() == {"source": "webcam", "connected": False}
    await webcam.close()
    assert await Browser(device.phone).start(session) is None


async def test_phone_idle_timeout_allows_explicit_resume_but_never_reuses_a_frame(device, monkeypatch):
    monkeypatch.setattr(camera, "IDLE_SECONDS", 0.1)
    await device.pair("https://phone.example")
    phone = Browser(device.phone)
    session = await phone.start(device._code)
    await phone.preview(device)
    assert (await phone.receive())["code"] == 1001
    await phone.task
    resumed = Browser(device.phone)
    assert await resumed.start(session) == session
    assert device.preview is None
    with pytest.raises(RuntimeError, match="offline"):
        await device.capture()
    await resumed.preview(device)
    assert device.state()["connected"]
    await resumed.close()
