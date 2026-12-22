import asyncio
import os
import socket
from io import BytesIO
from pathlib import Path

import pytest
import uvicorn
from PIL import Image

from server import AppServer, public_app
from settings import Settings
from station import Station

pytestmark = [
    pytest.mark.skipif(os.getenv("ROBOT_BROWSER_TESTS") != "1", reason="opt-in Chrome test"),
    pytest.mark.asyncio,
]


async def test_phone_preview_capture_pause_and_switch(page):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        station = Station(Settings(), True, port)
        camera = station.camera
        server = AppServer(
            uvicorn.Config(public_app(station, port), log_level="error", ws="websockets-sansio")
        )
        listener = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(5):
                while not server.started:
                    await asyncio.sleep(0.01)
            await camera.pair("https://phone.example")
            await page.set_viewport_size({"width": 390, "height": 844})
            await page.goto(f"http://127.0.0.1:{port}/camera#{camera._code}")
            assert "#" not in page.url
            assert await page.evaluate("document.body.scrollWidth <= innerWidth")
            await page.get_by_role("button", name="Start camera").click()
            await page.wait_for_selector("body.live")
            async with asyncio.timeout(5):
                while not camera.preview:
                    await asyncio.sleep(0.02)
            photo, jpeg = await station.capture(upload=False)
            assert photo["source"] == "phone"
            assert "key" not in photo
            with Image.open(BytesIO(camera.preview)) as preview:
                assert max(preview.size) <= 640
            assert station.find_photo(photo["id"])[1] == jpeg
            with Image.open(BytesIO(jpeg)) as still:
                assert max(still.size) > 640
            await page.get_by_role("button", name="Pause camera").click()
            async with asyncio.timeout(3):
                while camera.state()["connected"]:
                    await asyncio.sleep(0.02)
            await page.get_by_role("button", name="Resume camera").click()
            await page.wait_for_selector("body.live")
            await page.get_by_role("button", name="Flip").click()
            await page.wait_for_selector("body.live")
        finally:
            server.should_exit = True
            await station.close()
            await listener


@pytest.mark.parametrize("domain", ["hostc.app", "trycloudflare.com"])
async def test_phone_capture_message_limit(domain, page):
    capture = asyncio.get_running_loop().create_future()

    def mock_phone(socket):
        def receive(data):
            if data == "test":
                socket.send('{"type":"ready"}')
                socket.send('{"type":"capture","id":"0123456789abcdef"}')
            elif data.startswith(b"0123456789abcdef"):
                capture.set_result(data)

        socket.on_message(receive)

    static = Path(__file__).parents[1] / "static"
    await page.route("**/*", lambda route: route.fulfill(path=static / "phone.html"))
    await page.route("**/camera.js", lambda route: route.fulfill(path=static / "camera.js"))
    await page.route_web_socket("**/camera/stream", mock_phone)
    await page.goto(f"https://test.{domain}/camera#test")
    await page.evaluate("""() => {
      const encode = HTMLCanvasElement.prototype.toBlob;
      HTMLCanvasElement.prototype.toBlob = function(callback, type, quality) {
        // Adding the capture ID makes this JPEG exceed hostc's message limit
        if (quality === 0.9) return callback(new Blob([new Uint8Array(1024 * 1024)]));
        encode.call(this, callback, type, quality);
      };
    }""")
    await page.get_by_role("button", name="Start camera").click()
    message = await asyncio.wait_for(capture, 5)
    if domain == "hostc.app":
        assert len(message) <= 1024 * 1024
        assert message[16:].startswith(b"\xff\xd8")
    else:
        assert len(message) == 1024 * 1024 + 16
