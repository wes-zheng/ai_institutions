import asyncio
import os
import signal
import sys
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import pytest_asyncio

import tunnel
from server import dashboard_app
from settings import Settings
from station import Station
from tunnel import QuickTunnel

pytestmark = pytest.mark.asyncio
HOST = "https://camera-arm-example-test.trycloudflare.com"
HOSTC = "https://r2d2.hostc.app"


class Process:
    def __init__(self):
        self.pid = 12345
        self.stdin = Mock()
        self.stdout = asyncio.StreamReader()
        self.returncode = None
        self.finished = asyncio.Event()
        self.terminate = Mock(side_effect=lambda: self.exit(-15))
        self.kill = Mock(side_effect=lambda: self.exit(-9))

    def exit(self, code):
        self.returncode = code
        self.finished.set()
        self.stdout.feed_eof()

    def line(self, text):
        self.stdout.feed_data((text + "\n").encode())

    async def wait(self):
        await self.finished.wait()
        return self.returncode


async def until(condition):
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0.003)


@pytest_asyncio.fixture
async def bridge(monkeypatch):
    def job(_):
        handle = Mock()
        handle.Close.side_effect = lambda: (
            bridge.process.terminate() if bridge.process.returncode is None else None
        )
        return handle

    monkeypatch.setattr(tunnel, "_windows_job", job)
    monkeypatch.setattr(tunnel.shutil, "which", lambda name: name == "cloudflared")
    monkeypatch.setattr(os, "killpg", Mock(), raising=False)
    monkeypatch.setattr(tunnel, "CHECK_SECONDS", 0.005)
    monkeypatch.setattr(tunnel, "SHUTDOWN_SECONDS", 0.03)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(side_effect=lambda *a, **k: Process()))
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=httpx.Response(503)))
    bridge = QuickTunnel(8766, Mock(), AsyncMock(), "cloudflare")
    try:
        yield bridge
    finally:
        await bridge.stop()


async def test_start_only_publishes_ready_hostname_and_revokes_on_edge_loss(bridge):
    await bridge.start()
    process = bridge.process
    args = asyncio.create_subprocess_exec.call_args.args
    assert args[args.index("--metrics") + 1] == "127.0.0.1:8767"
    assert args[args.index("--url") + 1] == "http://127.0.0.1:8766"
    process.line(f"INF |  {HOST} |")
    await until(lambda: httpx.AsyncClient.get.await_count > 0)
    httpx.AsyncClient.get.assert_awaited_with("http://127.0.0.1:8767/ready")
    assert bridge.state()["starting"]
    assert bridge.endpoint == ""
    httpx.AsyncClient.get.return_value = httpx.Response(200, json={"readyConnections": 1})
    await until(lambda: bridge.endpoint == HOST + "/mcp")
    assert not bridge.state()["starting"]
    httpx.AsyncClient.get.side_effect = httpx.ConnectError("temporarily unreachable")
    await until(lambda: bridge.on_loss.await_count == 1)
    assert not bridge.url
    assert bridge.state()["starting"] and bridge.error
    httpx.AsyncClient.get.side_effect = None
    await until(lambda: bridge.url == HOST)
    assert not bridge.error
    assert process is bridge.process
    process.exit(1)
    await bridge.reader
    assert not bridge.endpoint and bridge.error
    assert bridge.on_loss.await_count == 2
    process.terminate.assert_not_called()
    await bridge.start()
    assert bridge.process is not process


async def test_stop_while_spawning_never_leaves_an_orphan(bridge):
    spawning = asyncio.Event()
    release = asyncio.Event()
    process = Process()

    async def spawn(*args, **kwargs):
        spawning.set()
        await release.wait()
        return process

    asyncio.create_subprocess_exec.side_effect = spawn
    first = asyncio.create_task(bridge.start())
    await spawning.wait()
    assert bridge.state()["starting"]
    with pytest.raises(RuntimeError, match="already"):
        await bridge.start()
    stop = asyncio.create_task(bridge.stop())
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(first, stop)
    process.terminate.assert_called_once()
    assert not bridge.url and not bridge.error and not bridge.state()["starting"]
    assert asyncio.create_subprocess_exec.await_count == 1


async def test_timeout_terminates_stuck_process_and_diagnostics_omit_secrets(bridge, monkeypatch):
    monkeypatch.setattr(tunnel, "CONNECT_SECONDS", 0.04)
    await bridge.start()
    process = bridge.process
    process.terminate.side_effect = None
    process.line("ERR address already in use, token=private-token")
    process.line("WRN DNS lookup error bearer secret")
    process.line("INF https://bad.trycloudflare.com.evil.example")
    process.line(f"INF {HOST}")
    await asyncio.wait_for(bridge.reader, 2)
    state = bridge.state()
    assert not state["url"] and not state["starting"]
    assert "timed out" in state["error"]
    assert state["diagnostics"] == ["Metrics port 8767 is in use.", "Cloudflare DNS lookup failed."]
    process.terminate.assert_called_once()
    process.kill.assert_called_once()
    assert bridge.process is None


async def test_manual_stop_during_probe_prevents_late_online_update(bridge):
    probing = asyncio.Event()
    answered = asyncio.Event()

    async def late_response(*args, **kwargs):
        probing.set()
        await answered.wait()
        return httpx.Response(200, json={"readyConnections": 1})

    httpx.AsyncClient.get.side_effect = late_response
    await bridge.start()
    bridge.process.line(f"INF {HOST}")
    await asyncio.wait_for(probing.wait(), 1)
    stop = asyncio.create_task(bridge.stop())
    await asyncio.sleep(0)
    answered.set()
    await stop
    assert not bridge.url and not bridge.error
    assert all(
        call.args[2] != "success" or call.args[1] != "Tunnel ready" for call in bridge.log.call_args_list
    )


async def test_bad_metrics_cannot_enable_tunnel_and_explicit_stop_revokes(bridge):
    httpx.AsyncClient.get.return_value = httpx.Response(200, text="wrong server")
    await bridge.start()
    bridge.process.line(f"INF {HOST}")
    await until(lambda: httpx.AsyncClient.get.await_count >= 2)
    assert not bridge.url
    httpx.AsyncClient.get.return_value = httpx.Response(200, json={"readyConnections": 1})
    await until(lambda: bridge.url == HOST)
    await bridge.stop()
    await bridge.stop()
    bridge.on_loss.assert_awaited_once()
    assert not bridge.url and not bridge.state()["starting"] and not bridge.error


async def test_stop_reaps_process_even_when_loss_handler_raises(bridge):
    await bridge.start()
    process = bridge.process
    httpx.AsyncClient.get.return_value = httpx.Response(200, json={"readyConnections": 1})
    process.line(f"INF {HOST}")
    await until(lambda: bridge.url == HOST)
    bridge.on_loss.side_effect = RuntimeError("release failed")
    with pytest.raises(RuntimeError, match="release failed"):
        await bridge.stop()
    process.terminate.assert_called_once()
    assert bridge.process is None and not bridge.state()["stopping"]


@pytest.mark.parametrize(
    "line, expected",
    [
        ("quick tunnel provisioning failed with status 429: token=private", "HTTP 429"),
        ("quick tunnel provisioning failed with status 503", "HTTP 503"),
        ("failed to request quick Tunnel: lookup api.trycloudflare.com: no such host", "DNS lookup"),
        ("failed to request quick Tunnel: x509: missing certificate", "TLS certificate"),
        ("failed to request quick Tunnel: i/o timeout", "timed out"),
        ("failed to request quick Tunnel: network unreachable", "Quick Tunnel API"),
        ("failed to unmarshal quick Tunnel", "could not provision"),
        ("Incorrect Usage: flag provided but not defined", "startup options"),
        ("unrecognized output", "No specific warning"),
    ],
)
async def test_early_exit_preserves_safe_reason_and_exit_code(bridge, line, expected):
    await bridge.start()
    bridge.process.line(line + " /private/path?key=secret")
    bridge.process.exit(1)
    await bridge.reader
    state = bridge.state()
    assert not state["url"] and not state["starting"]
    assert "code 1" in state["error"] and expected in state["error"]
    assert expected in state["diagnostics"][-1]
    assert "private" not in str(state) and "secret" not in str(state)
    bridge.log.assert_called_with(
        "tunnel",
        "Tunnel stopped",
        "error",
        {"exit_code": 1, "error": state["error"]},
        pending=bridge.log.return_value,
    )


async def test_output_error_is_not_misreported_as_an_exit(bridge):
    await bridge.start()
    process = bridge.process
    process.stdout.set_exception(ValueError("private information"))
    process.exit(1)
    await bridge.reader
    assert "Could not read cloudflared output" in bridge.error
    assert "private" not in str(bridge.state())


async def test_overlong_output_is_drained_before_waiting_for_exit(bridge):
    await bridge.start()
    process = bridge.process

    async def wait():
        # asyncio may keep an exit waiter pending until the paused pipe reaches EOF
        await process.finished.wait()
        await until(process.stdout.at_eof)
        return process.returncode

    process.wait = wait
    process.stdout.feed_data(b"x" * 70000 + b"\n" + b"x" * 262144)
    await asyncio.wait_for(bridge.reader, 1)
    assert "Could not read cloudflared output" in bridge.error
    assert process.stdout.at_eof() and bridge.process is None


async def test_dashboard_replaces_pending_start_on_early_exit(bridge):
    station = Station(Settings(), True, 8766)
    original = station.tunnel
    station.tunnel = bridge
    bridge.log = station.log
    origin = "http://127.0.0.1:8765"
    transport = httpx.ASGITransport(app=dashboard_app(station, 8765))
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url=origin, headers={"Origin": origin}
        ) as client:
            response = await client.post("/api/start-tunnel", json={})
            assert response.status_code == 200
            assert [event["outcome"] for event in station.events] == ["pending"]
            process = bridge.process
            process.wait = AsyncMock(wraps=process.wait)
            process.stdout.feed_eof()
            await until(lambda: process.wait.await_count)
            process.exit(1)
            process.terminate.assert_not_called()
            await bridge.reader
            assert [event["outcome"] for event in station.events] == ["error"]
            assert station.events[0]["details"]["exit_code"] == 1
    finally:
        await bridge.stop()
        station.tunnel = original
        await station.close()


@pytest.mark.parametrize("provider, url", [("cloudflare", HOST), ("hostc", HOSTC)])
async def test_tunnel_start_resolves_once_per_attempt(bridge, monkeypatch, provider, url):
    station = Station(Settings(), True, 8766)
    bridge.log = station.log
    monkeypatch.setattr(tunnel, "tunnel_providers", lambda: {"hostc": True})
    await bridge.start(provider)
    await bridge.stop()
    assert [event["outcome"] for event in station.events] == ["cancelled"]

    await bridge.start(provider)
    startup = station.events[0]
    assert startup["outcome"] == "pending"
    httpx.AsyncClient.get.return_value = httpx.Response(200, json={"readyConnections": 1})
    bridge.process.line(f"{url} → http://127.0.0.1:8766")
    await until(lambda: bridge.url == url)
    ready, cancelled = station.events
    assert ready["action"] == "Tunnel ready" and ready["outcome"] == "success"
    assert ready["details"] == {"provider": provider, "started_at": startup["at"], "url": url}
    assert cancelled["outcome"] == "cancelled"
    await bridge.stop()
    assert [e["action"] for e in station.events] == ["Tunnel stopped", "Tunnel ready", "Tunnel startup"]


async def test_missing_executable_does_not_leave_pending_state(bridge, monkeypatch):
    monkeypatch.setattr(tunnel.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="Install cloudflared"):
        await bridge.start()
    asyncio.create_subprocess_exec.assert_not_called()
    assert not bridge.url and not bridge.state()["starting"]


@pytest.mark.parametrize(
    "programs,version,expected",
    [
        ([], b"", (False, False)),
        (["cloudflared", "node"], b"v24.1.0", (True, False)),
        (["node", "npx"], b"v22.0.9", (False, False)),
        (["node", "npx"], b"v22.1.0", (False, True)),
        (["cloudflared", "node", "npx"], b"v23.0.0", (True, True)),
        (["cloudflared", "node", "npx"], OSError(), (True, False)),
    ],
)
async def test_provider_detection(monkeypatch, programs, version, expected):
    monkeypatch.setattr(tunnel.shutil, "which", programs.__contains__)
    probe = Mock(side_effect=[version])
    monkeypatch.setattr(tunnel.subprocess, "check_output", probe)
    assert tunnel.tunnel_providers() == {"cloudflare": expected[0], "hostc": expected[1]}
    assert probe.call_count == int("npx" in programs)


@pytest.mark.parametrize(
    "system,manager,cpu,cloudflare,node",
    [
        ("darwin", "", "arm64", "brew install cloudflared", "brew install node"),
        ("win32", "", "AMD64", "Cloudflare.cloudflared", "OpenJS.NodeJS.LTS"),
        ("linux", "snap", "aarch64", "cloudflared-linux-arm64", "snap install node"),
        ("linux", "apt", "x86_64", "cloudflared-linux-amd64", "linux-x64.tar.xz"),
        ("linux", "pacman", "x86_64", "pacman -S cloudflared", "pacman -S nodejs npm"),
        ("linux", "dnf", "x86_64", "cloudflared-linux-amd64", "dnf install nodejs24"),
        ("linux", "apk", "armv7l", "cloudflared-linux-arm", "apk add nodejs npm"),
        ("linux", "", "unknown", None, None),
    ],
)
async def test_install_commands_follow_host(monkeypatch, system, manager, cpu, cloudflare, node):
    monkeypatch.setattr(tunnel, "sys", Mock(platform=system))
    monkeypatch.setattr(tunnel.shutil, "which", lambda name: name == manager)
    monkeypatch.setattr(tunnel.platform, "machine", lambda: cpu)
    monkeypatch.delenv("NVM_DIR", raising=False)
    instructions = tunnel.tunnel_installation()
    for provider, expected in (("cloudflare", cloudflare), ("hostc", node)):
        command = instructions[provider]["command"]
        assert instructions[provider]["url"].startswith("https://")
        assert expected in command if expected else not command


async def test_windows_hostc_job_scoped_to_spawned_process(bridge, monkeypatch):
    monkeypatch.setattr(tunnel, "WINDOWS", True)
    monkeypatch.setattr(tunnel.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, raising=False)
    monkeypatch.setattr(tunnel, "tunnel_providers", lambda: {"hostc": True})
    job = Mock()
    job.Close.side_effect = lambda: bridge.process.exit(0)
    launch = Mock(return_value=job)
    monkeypatch.setattr(tunnel, "_windows_job", launch)
    await bridge.start("hostc")
    process = bridge.process
    spawn = asyncio.create_subprocess_exec.call_args
    assert "npx.cmd" in spawn.args and spawn.kwargs["creationflags"] == 512
    assert spawn.kwargs["stdin"] == asyncio.subprocess.PIPE
    process.line(f"{HOSTC} → http://127.0.0.1:8766")
    await until(lambda: bridge.url == HOSTC)
    await bridge.stop()
    launch.assert_called_once_with(process.pid)
    process.stdin.write.assert_called_once_with(b"1")
    job.Close.assert_called_once()
    os.killpg.assert_not_called()
    assert bridge.process is None and bridge.reader.done()


async def test_failed_windows_isolation_reaps_tree_before_publication(bridge, monkeypatch):
    monkeypatch.setattr(tunnel, "WINDOWS", True)
    monkeypatch.setattr(tunnel.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, raising=False)
    monkeypatch.setattr(tunnel, "_windows_job", Mock(return_value=None))
    await bridge.start()
    process = bridge.process
    await bridge.reader
    process.stdin.write.assert_not_called()
    process.terminate.assert_called_once()
    assert not bridge.url and "isolate" in bridge.error
    assert bridge.process is None


async def test_unavailable_and_unknown_providers_do_not_spawn(bridge, monkeypatch):
    monkeypatch.setattr(tunnel, "tunnel_providers", lambda: {"hostc": False})
    for invalid in ("other", None, ["hostc"]):
        with pytest.raises(ValueError):
            await bridge.start(invalid)
    with pytest.raises(RuntimeError, match="Node.js"):
        await bridge.start("hostc")
    asyncio.create_subprocess_exec.assert_not_called()
    assert not bridge.state()["starting"]


async def test_hostc_disconnect_reconnect_rotation_and_switch(bridge, monkeypatch):
    monkeypatch.setattr(tunnel, "tunnel_providers", lambda: {"hostc": True})
    await bridge.start("hostc")
    process = bridge.process
    spawn = asyncio.create_subprocess_exec.call_args
    assert ("npx.cmd" if os.name == "nt" else "npx") in spawn.args
    assert "127.0.0.1:8766" in spawn.args
    assert spawn.kwargs["start_new_session"] == (os.name != "nt")
    with pytest.raises(RuntimeError, match="already"):
        await bridge.start("cloudflare")
    for url, port in [(HOST, 8766), (HOSTC + ".evil.example", 8766), (HOSTC, 8765)]:
        process.line(f"{url}  → http://127.0.0.1:{port}")
    await asyncio.sleep(0.02)
    assert not bridge.url
    process.line(f"  \x1b[1m{HOSTC}\x1b[0m  → http://127.0.0.1:8766")
    await until(lambda: bridge.endpoint == HOSTC + "/mcp")
    httpx.AsyncClient.get.assert_not_called()
    process.line("Connection lost (private). Reconnecting…")
    process.line("Reconnected.")
    await until(lambda: bridge.on_loss.await_count == 1 and bridge.url == HOSTC)
    process.line("Connection lost (private). Reconnecting…")
    await until(lambda: not bridge.endpoint)
    assert bridge.state()["starting"] and bridge.error
    process.line("The tunnel expired while offline. It has a new URL:")
    process.line("https://new.hostc.app  → http://127.0.0.1:8766")
    await until(lambda: bridge.url == "https://new.hostc.app")
    # A new address is authoritative even without a preceding loss notification
    process.line("https://new.hostc.app  → http://127.0.0.1:8766")
    process.line("https://rotated.hostc.app  → http://127.0.0.1:8766")
    await until(lambda: bridge.url == "https://rotated.hostc.app")
    assert bridge.on_loss.await_count == 3
    process.line("error Too many tunnels created. Try again in a minute. token=private")
    process.exit(1)
    await bridge.reader
    assert not bridge.url and bridge.on_loss.await_count == 4
    assert "request limit" in bridge.error and "private" not in str(bridge.state())
    await bridge.start("cloudflare")
    assert bridge.provider == "cloudflare" and not bridge.error and not bridge.tail


async def test_stop_during_hostc_disconnect_finishes_cleanup(bridge, monkeypatch):
    monkeypatch.setattr(tunnel, "tunnel_providers", lambda: {"hostc": True})
    entered, finish = asyncio.Event(), asyncio.Event()

    async def revoke():
        entered.set()
        await finish.wait()

    bridge.on_loss.side_effect = revoke
    await bridge.start("hostc")
    process = bridge.process
    monkeypatch.setattr(
        os, "killpg", lambda pid, sig: process.exit(0) if process.returncode is None else None
    )
    process.line(f"{HOSTC} → http://127.0.0.1:8766")
    await until(lambda: bridge.url == HOSTC)
    process.line("Connection lost (offline). Reconnecting…")
    await asyncio.wait_for(entered.wait(), 1)
    stop = asyncio.create_task(bridge.stop())
    await until(lambda: process.returncode is not None)
    assert bridge.state()["stopping"] and not stop.done()
    finish.set()
    await asyncio.wait_for(stop, 1)
    assert not bridge.error and not bridge.state()["stopping"]
    bridge.on_loss.assert_awaited_once()


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
@pytest.mark.parametrize("provider", ["hostc", "cloudflare"])
@pytest.mark.parametrize("shutdown", ["normal", "wrapper", "crash"])
async def test_helper_shutdown_reaps_tunnel_descendants(tmp_path, monkeypatch, provider, shutdown):
    # A local stand-in leaves a stubborn child holding the output pipe
    launcher = tmp_path / ("npx" if provider == "hostc" else "cloudflared")
    url = HOSTC if provider == "hostc" else HOST
    (tmp_path / "python").symlink_to(sys.executable)
    launcher.write_text(
        "#!/usr/bin/env python\n"
        "import os, signal, time\n"
        "if os.fork() == 0:\n"
        "    signal.signal(signal.SIGHUP, signal.SIG_IGN)\n"
        "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"    print('{url}  → http://127.0.0.1:8766', flush=True)\n"
        "time.sleep(10)\n"
    )
    launcher.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(tunnel, "tunnel_providers", lambda: {"hostc": True})
    monkeypatch.setattr(QuickTunnel, "_ready", AsyncMock(return_value=True))
    monkeypatch.setattr(tunnel, "CHECK_SECONDS", 0.01)
    monkeypatch.setattr(tunnel, "SHUTDOWN_SECONDS", 0.05)
    station = Station(Settings(), True, 8766)
    bridge = QuickTunnel(8766, station.log, station.lost_tunnel, provider)
    try:
        await bridge.start(provider)
        process = bridge.process
        await until(lambda: bridge.url == url)
        await station.camera.pair(bridge.url)
        if shutdown == "crash":
            # Simulate the kernel closing the helper's end of the pipe without calling stop
            process.stdin.close()
            await until(bridge.reader.done)
            assert process.returncode == -signal.SIGKILL
        elif shutdown == "wrapper":
            process.terminate()
            await until(bridge.reader.done)
    finally:
        await asyncio.wait_for(bridge.stop(), 3)
        await asyncio.wait_for(station.close(), 3)
    assert bridge.reader.done() and bridge.process is None and process.returncode is not None
    assert not bridge.url and station.camera.state()["source"] is None
    # EOF proves the descendant holding the pipe open is gone, even before init reaps it
    assert process.stdout.at_eof()
