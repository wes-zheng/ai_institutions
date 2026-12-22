import asyncio
import json
import os
import random
import shutil
import signal
import socket
import sys
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import pytest_asyncio
from dotenv import dotenv_values
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

import settings
from organization import ROLE_TOOLS, robot_token
from tunnel_service import PersistentTunnel, TunnelHelper

pytestmark = pytest.mark.asyncio

HOST = "127.0.0.1"

# Each fake provider announces a process-specific hostname and records the actual forwarding target
PROVIDER = """#!/usr/bin/env python
import os, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

program = Path(__file__)
if program.name == "node":
    print("v24.0.0")
    sys.exit()

class Ready(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"readyConnections":1}')

if program.name == "cloudflared":
    target = sys.argv[sys.argv.index("--url") + 1]
    metrics = sys.argv[sys.argv.index("--metrics") + 1]
    server = HTTPServer(("127.0.0.1", int(metrics.split(":")[1])), Ready)
    server.timeout = 0.1
    domain = "trycloudflare.com"
else:
    target = "http://" + next(arg for arg in sys.argv if arg.startswith("127.0.0.1:"))
    domain = "hostc.app"
    server = None

with program.with_name("starts").open("a") as output:
    print(os.getpid(), target, file=output)
print(f"https://lab-{os.getpid()}.{domain} → {target}", flush=True)
deadline = time.monotonic() + 60
while time.monotonic() < deadline and not program.with_name("finish").exists():
    if server:
        server.handle_request()
    else:
        time.sleep(0.1)
"""


def _dashboard_port():
    for _ in range(20):
        with socket.socket() as local, socket.socket() as public, socket.socket() as metrics:
            # Keep the three ports outside the usual ephemeral range used by concurrent browsers
            port = random.randrange(12000, 30000)
            try:
                local.bind((HOST, port))
                public.bind((HOST, port + 1))
                metrics.bind((HOST, port + 2))
                return port
            except OSError:
                continue
    pytest.fail("No free dashboard port range")


async def _ready(port):
    async with (
        asyncio.timeout(12),
        connect(f"ws://{HOST}:{port}/live", origin=f"http://{HOST}:{port}", proxy=None) as live,
    ):
        while True:
            await live.send("state")
            tunnel = json.loads(await live.recv())["tunnel"]
            assert not tunnel["error"]
            if tunnel["url"]:
                return tunnel
            await asyncio.sleep(0.05)


@pytest_asyncio.fixture
async def app(tmp_path):
    root = shutil.copytree(
        Path(__file__).parents[1],
        tmp_path / "app",
        ignore=shutil.ignore_patterns("local", "tests", "__pycache__", ".pytest_cache", ".venv"),
    )
    (tmp_path / "python").symlink_to(sys.executable)
    for name in ("node", "npx", "cloudflared"):
        executable = tmp_path / name
        executable.write_text(PROVIDER, encoding="utf-8")
        executable.chmod(0o700)
    yield root
    # Even on failed assertions, ask only this fixture's fake provider to exit
    (tmp_path / "finish").touch()
    async with asyncio.timeout(18):
        while (root / "local" / ".tunnel").exists():
            await asyncio.sleep(0.05)


@asynccontextmanager
async def _dashboard(app, port):
    server = await asyncio.create_subprocess_exec(
        sys.executable,
        "server.py",
        "--simulate",
        "--no-browser",
        "--port",
        str(port),
        cwd=app,
        env={"PATH": str(app.parent), "HOME": str(app.parent)},
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        assert f"http://{HOST}:{port}".encode() in await asyncio.wait_for(server.stdout.readline(), 15)
        yield server
    finally:
        if server.returncode is None:
            server.kill()
            await server.wait()


@pytest.mark.skipif(os.name == "nt", reason="POSIX fake executables and process signals")
@pytest.mark.parametrize("provider, shutdown", [("hostc", "SIGKILL"), ("cloudflare", "SIGINT")])
async def test_tunnel_survives_dashboard_restart_and_stops_on_request(app, tmp_path, provider, shutdown):
    port = _dashboard_port()
    origin = f"http://{HOST}:{port}"
    runtime = app / "local" / ".tunnel"
    starts = tmp_path / "starts"
    async with httpx.AsyncClient(base_url=origin, headers={"Origin": origin}, trust_env=False) as client:
        async with _dashboard(app, port) as server:
            (await client.post("/api/start-tunnel", json={"provider": provider})).raise_for_status()
            first = await _ready(port)
            assert runtime.exists() and first["provider"] == provider
            pid, target = starts.read_text().split()
            assert target.startswith(f"http://{HOST}:")
            url = first["url"]
            assert url.startswith(f"https://lab-{pid}.")
            # hostc rewrites matching Host and Origin to the provider's local forwarding target
            forwarded = target if provider == "hostc" else url
            headers = {"Host": forwarded.split("://")[1], "Origin": forwarded, "Connection": "close"}
            key = dotenv_values(app / "local" / ".config", interpolate=False)["ROBOT_MCP_API_KEY"]

            key = robot_token(key, "manipulation")

            async def check_tools():
                response = await client.post(
                    target + "/mcp",
                    headers={
                        **headers,
                        "Authorization": f"Bearer {key}",
                        "Accept": "application/json, text/event-stream",
                    },
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                )
                assert response.status_code == 200
                tools = response.json()["result"]["tools"]
                assert sorted(tool["name"] for tool in tools) == sorted(ROLE_TOOLS["manipulation"])

            camera = await client.get(target + "/camera", headers=headers)
            assert camera.status_code == 200 and "data-phone" in camera.text
            assert (await client.post(target + "/mcp", headers=headers, json={})).status_code == 401
            await check_tools()
            for path in ("/", "/api/activity", "/api/tasks", "/api/task"):
                assert (await client.get(target + path, headers=headers)).status_code == 404
            async with connect(
                f"ws://{headers['Host']}/camera/stream",
                origin=forwarded,
                proxy=None,
                host=HOST,
                port=int(target.rsplit(":", 1)[1]),
            ) as stream:
                await stream.send("unpaired")
                with pytest.raises(ConnectionClosed):
                    await stream.recv()
                assert stream.close_code == 1008
            server.send_signal(signal.Signals[shutdown])
            assert await asyncio.wait_for(server.wait(), 10) == (
                0 if shutdown == "SIGINT" else -signal.SIGKILL
            )

        if shutdown == "SIGKILL":
            # Let the helper observe the abruptly closed control socket
            await asyncio.sleep(0.25)
        # The same local port may now belong to a completely unrelated service
        with socket.create_server((HOST, port + 1)) as other:
            with suppress(httpx.NetworkError, httpx.RemoteProtocolError):
                offline = await client.get(target + "/camera", headers=headers)
                assert offline.status_code == 503
            other.setblocking(False)
            with pytest.raises(BlockingIOError):
                other.accept()
        os.kill(int(pid), 0)  # Signal 0 only checks that the original process still exists

        async with _dashboard(app, port):
            restored = await _ready(port)
            assert restored["provider"] == provider and restored["url"] == url
            assert starts.read_text().split() == [pid, target]
            assert (await client.get(target + "/camera", headers=headers)).content == camera.content
            await check_tools()
            (await client.post("/api/stop-tunnel", json={})).raise_for_status()
            assert not runtime.exists()
            with pytest.raises(ProcessLookupError):
                os.kill(int(pid), 0)


async def test_stale_or_invalid_record_does_not_start_a_provider(monkeypatch):
    launch = Mock()
    monkeypatch.setattr("tunnel_service._launch", launch)
    client = PersistentTunnel(8766, Mock(), AsyncMock(), "cloudflare")
    client.path.write_text("invalid")
    await client.restore()
    assert "Could not verify" in client.error and not client.url
    assert client.path.read_text() == "invalid"
    monkeypatch.setattr("tunnel_service.connect", AsyncMock(side_effect=ConnectionRefusedError))
    client.path.write_text(json.dumps({"port": 45678, "key": "stale"}))
    await client.restore()
    assert not client.path.exists() and not client.url and not client.error
    launch.assert_not_called()


@pytest_asyncio.fixture
async def helper(monkeypatch):
    service = TunnelHelper(settings.CONFIG_FILE.with_name(".tunnel"), "hostc", 8767)

    async def launch(provider):
        service.tunnel.url = "https://one.hostc.app"
        service.tunnel.reader = asyncio.create_task(service.tunnel._stop.wait())

    monkeypatch.setattr(service.tunnel, "start", AsyncMock(side_effect=launch))
    task = asyncio.create_task(service.run())
    try:
        async with asyncio.timeout(3):
            while not service.path.exists():
                await asyncio.sleep(0.01)
        yield service
    finally:
        service.stop()
        await asyncio.wait_for(task, 3)


async def test_only_authenticated_dashboard_can_attach_and_transfer_to_another_port(helper):
    record = json.loads(helper.path.read_text())
    if os.name != "nt":
        assert helper.path.stat().st_mode & 0o077 == 0
    address = f"ws://{HOST}:{record['port']}"
    with pytest.raises(InvalidStatus):
        async with connect(address, origin="https://example.com", proxy=None):
            pytest.fail("The control channel must not accept browser origins")
    async with connect(address, proxy=None) as attacker:
        await attacker.recv()
        await attacker.send(json.dumps({"port": 8765, "challenge": "test", "proof": "incorrect"}))
        with pytest.raises(ConnectionClosed):
            await attacker.recv()
    helper.tunnel.start.assert_not_awaited()

    first = PersistentTunnel(8766, Mock(), AsyncMock(), "cloudflare")
    second = PersistentTunnel(9001, Mock(), AsyncMock(), "hostc")
    await first.restore()
    assert first.url == helper.tunnel.url and first.provider == "hostc"
    assert record["key"] not in json.dumps(first.state())
    await second.restore()
    assert "Another dashboard" in second.error and not second.url
    assert helper.port == 8766
    await first.detach()
    assert not first.url and helper.path.exists()
    await second.restore()
    assert second.url == helper.tunnel.url and helper.port == 9001
    helper.tunnel.start.assert_awaited_once()
    await second.stop()
    assert not helper.path.exists()


async def test_loss_and_explicit_stop_revoke_access_even_if_local_cleanup_fails(helper):
    lost = AsyncMock()
    client = PersistentTunnel(8766, Mock(), lost, "hostc")
    await client.restore()
    await helper.tunnel._offline(reconnecting=True)
    helper.tunnel.url = "https://two.hostc.app"
    helper.tunnel.error = ""
    async with asyncio.timeout(2):
        while client.url != helper.tunnel.url:
            await asyncio.sleep(0.01)
    lost.assert_awaited_once()
    lost.side_effect = RuntimeError("Could not stop the arm")
    with pytest.raises(RuntimeError, match="Could not stop the arm"):
        await client.stop()
    assert not helper.path.exists() and helper.tunnel.reader.done()
    assert not client.url and not client.state()["stopping"]


async def test_hostc_without_a_forwarding_port_can_be_stopped_but_never_reports_ready(helper):
    helper.tunnel.port = None
    client = PersistentTunnel(8766, Mock(), AsyncMock(), "hostc")
    await client.restore()
    assert "Cancel connection" in client.error and client.state()["starting"]
    assert not client.url and not client.endpoint
    await client.stop()
    assert not helper.path.exists() and not client.state()["starting"]


async def test_failed_launch_reports_error_and_removes_record(helper):
    helper.tunnel.start.side_effect = RuntimeError("Install cloudflared and check again.")
    client = PersistentTunnel(8766, Mock(), AsyncMock(), "cloudflare")
    await client.restore()
    assert "Install cloudflared" in client.error
    assert not client.url and not client.state()["starting"] and not helper.path.exists()


async def test_provider_exit_while_detached_clears_address_without_restarting(helper):
    client = PersistentTunnel(8766, Mock(), AsyncMock(), "hostc")
    await client.restore()
    await client.detach()
    helper.tunnel._stop.set()
    async with asyncio.timeout(2):
        while helper.path.exists():
            await asyncio.sleep(0.01)
    await client.restore()
    assert not client.url and not client.state()["starting"]
    helper.tunnel.start.assert_awaited_once()


async def test_lost_control_connection_revokes_authority_and_restores_same_helper(helper):
    client = PersistentTunnel(8766, Mock(), AsyncMock(), "hostc")
    await client.restore()
    await helper.owner.close()
    await asyncio.wait_for(client.reader, 2)
    client.on_loss.assert_awaited_once()
    assert not client.url and "Lost contact" in client.error
    await client.restore()
    assert client.url == helper.tunnel.url and not client.error
    helper.tunnel.start.assert_awaited_once()
    await client.stop()


@pytest.mark.parametrize("control_lost", [True, False])
async def test_tunnel_loss_reports_unconfirmed_cleanup(control_lost):
    log = Mock()
    revoke = AsyncMock(side_effect=RuntimeError("Hold unconfirmed"))
    client = PersistentTunnel(8766, log, revoke, "hostc")
    client.url = "https://one.hostc.app"
    client.socket = AsyncMock()
    state = {"url": "", "ended": True, "losses": 1, "error": "", "diagnostics": []}
    client.socket.recv.side_effect = [OSError() if control_lost else json.dumps(state)]
    await client._watch(client.socket)
    revoke.assert_awaited_once()
    assert not client.url and client.socket is None
    assert "unconfirmed" in client.error
    log.assert_called_with("tunnel", "Tunnel stopped", "error", {"error": client.error}, pending=None)
