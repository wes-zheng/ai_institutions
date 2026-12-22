import asyncio
import hmac
import json
import secrets
import signal
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, WebSocketException

import settings
from tunnel import SHUTDOWN_SECONDS, WINDOWS, QuickTunnel, Tunnel

HOST = "127.0.0.1"
OFFLINE = b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
CONTROL_ERRORS = (OSError, WebSocketException, ValueError, KeyError, TypeError)


def _proof(key, message):
    return hmac.digest(key.encode(), message.encode(), "sha256").hex()


async def _copy(reader, writer):
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()


class TunnelHelper:
    def __init__(self, path, provider, metrics_port):
        self.path = path
        self.key = secrets.token_hex(32)
        self.owner = None
        self.port = None
        self.losses = 0
        self.stopping = False
        self.changed = asyncio.Event()
        self.tunnel = QuickTunnel(0, self._event, self._lost, provider)
        self.tunnel.metrics_port = metrics_port

    def _event(self, *args, **kwargs):
        self.changed.set()

    async def _lost(self):
        self.losses += 1
        self.changed.set()

    async def forward(self, incoming, client):
        owner = self.owner
        upstream = None
        tasks = []
        try:
            if owner and owner.close_code is None and self.tunnel.url and not self.stopping:
                reader, upstream = await asyncio.open_connection(HOST, self.port)
                # Verify the dashboard is still alive after connecting, before sending any public bytes
                await asyncio.wait_for(await owner.ping(), 2)
                if self.owner is owner and self.tunnel.url and not self.stopping:
                    tasks = [
                        asyncio.create_task(_copy(incoming, upstream)),
                        asyncio.create_task(_copy(reader, client)),
                        asyncio.create_task(owner.wait_closed()),
                    ]
                    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    return
            client.write(OFFLINE)
            await client.drain()
        except (OSError, ConnectionClosed):
            pass
        finally:
            client.close()
            if upstream:
                upstream.close()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def control(self, socket):
        try:
            async with asyncio.timeout(3):
                # Authenticate both peers without sending the local secret to a reused port
                nonce = secrets.token_hex(32)
                await socket.send(nonce)
                request = json.loads(await socket.recv())
                proof = _proof(self.key, f"{nonce}:{request['port']}:{request['challenge']}")
                if not secrets.compare_digest(proof, request["proof"]):
                    return
                if self.owner or self.stopping:
                    await socket.send("busy")
                    return
                self.port = int(request["port"])
                self.owner = socket
                await socket.send(_proof(self.key, request["challenge"]))
            self.changed.set()
            async for command in socket:
                if command == "stop":
                    self.stop()
                    await socket.wait_closed()
                    return
        except CONTROL_ERRORS:
            pass
        finally:
            if self.owner is socket:
                self.owner = None

    def stop(self):
        self.stopping = True
        self.changed.set()

    def _publish_address(self, port):
        # A single atomic create elects one helper even if two servers try starting together
        record = json.dumps({"port": port, "key": self.key})
        with TemporaryDirectory(dir=self.path.parent) as folder:
            draft = Path(folder) / ".tunnel"
            draft.write_text(record)
            draft.chmod(0o600)
            self.path.hardlink_to(draft)

    async def _send_state(self, ended=False):
        if self.owner:
            state = self.tunnel.state() | {
                "ingress_port": self.tunnel.port,
                "losses": self.losses,
                "ended": ended,
            }
            with suppress(ConnectionClosed):
                await self.owner.send(json.dumps(state))

    async def run(self):
        loop = asyncio.get_running_loop()
        if not WINDOWS:
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(sig, self.stop)
        async with (
            await asyncio.start_server(self.forward, HOST, 0) as ingress,
            serve(self.control, HOST, 0, origins=[None], max_size=1024, close_timeout=1) as control,
        ):
            self.tunnel.port = ingress.sockets[0].getsockname()[1]
            self._publish_address(control.sockets[0].getsockname()[1])
            try:
                # Never request a hostname without an authenticated dashboard
                try:
                    await asyncio.wait_for(self.changed.wait(), 15)
                except TimeoutError:
                    return
                if self.stopping:
                    return
                try:
                    await self.tunnel.start(self.tunnel.provider)
                except (RuntimeError, OSError) as error:
                    self.tunnel.error = (
                        str(error) if isinstance(error, RuntimeError) else "Tunnel launch failed."
                    )
                    return
                self.tunnel.reader.add_done_callback(self._event)
                while not self.stopping and not self.tunnel.reader.done():
                    self.changed.clear()
                    await self._send_state()
                    await self.changed.wait()
            finally:
                self.stopping = True
                await self.tunnel.stop()
                with suppress(FileNotFoundError):
                    if json.loads(self.path.read_text()).get("key") == self.key:
                        self.path.unlink()
                await self._send_state(ended=True)


def _launch(path, provider, metrics_port):
    child = subprocess.Popen(
        [sys.executable, "-B", __file__, path, provider, str(metrics_port)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=not WINDOWS,
        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0,
    )
    # Reap the helper if it exits first, without making dashboard exit wait for it
    Thread(target=child.wait, daemon=True).start()
    return child


class PersistentTunnel(Tunnel):
    def __init__(self, port, log, on_loss, provider):
        super().__init__(port, log, on_loss, provider)
        self.path = settings.CONFIG_FILE.with_name(".tunnel")
        self.socket = None
        self.ingress_port = None
        self.pending = None
        self.losses = 0

    async def restore(self):
        async with self._lock:
            try:
                self.error = ""
                await self._attach()
            except RuntimeError as error:
                self.error = str(error)
                self.log("tunnel", "Tunnel unavailable", "error", {"error": self.error})

    async def start(self, provider="cloudflare"):
        self._check_start(provider)
        async with self._lock:
            if await self._attach():
                return
            self.provider = provider
            self.error = ""
            self.tail.clear()
            self._stop.clear()
            child = await asyncio.to_thread(_launch, self.path, provider, self.port + 1)
            for _ in range(100):
                await asyncio.sleep(0.05)
                if child.returncode is not None:
                    break
                if await self._attach():
                    return
            raise RuntimeError("Could not start the local tunnel helper. Check access to the local folder.")

    async def _attach(self):
        if not self.path.exists():
            return False
        try:
            record = self.path.read_text()
            info = json.loads(record)
            port = info["port"]
            if type(port) is not int or not 1 <= port <= 65535 or not isinstance(info["key"], str):
                raise ValueError
            socket = await connect(f"ws://{HOST}:{port}", proxy=None, open_timeout=2, close_timeout=1)
            try:
                await self._authenticate(socket, info["key"])
                return True
            except BaseException:
                await socket.close()
                raise
        except ConnectionRefusedError:
            # A reboot or a killed helper can leave a stale discovery file
            with suppress(FileNotFoundError):
                if self.path.read_text() == record:
                    self.path.unlink()
            return False
        except CONTROL_ERRORS:
            raise RuntimeError(
                "Could not verify the local tunnel. Check local/.tunnel and restart the dashboard."
            ) from None

    async def _authenticate(self, socket, key):
        async with asyncio.timeout(6):
            nonce = await socket.recv()
            challenge = secrets.token_hex(32)
            proof = _proof(key, f"{nonce}:{self.port}:{challenge}")
            await socket.send(json.dumps({"port": self.port, "challenge": challenge, "proof": proof}))
            reply = await socket.recv()
            if reply == "busy":
                raise RuntimeError("Another dashboard is using this tunnel. Close it before reconnecting.")
            if not secrets.compare_digest(reply, _proof(key, challenge)):
                raise RuntimeError("Could not authenticate the local tunnel helper.")
            state = json.loads(await socket.recv())
        self._stop.clear()
        self.provider = state["provider"]
        self.ingress_port = state.get("ingress_port")
        self.losses = state["losses"]
        if state["starting"]:
            self.pending = self.log("tunnel", "Starting tunnel", "pending", {"provider": self.provider})
        await self._update(state)
        if state["ended"]:
            raise RuntimeError(self.error or "Tunnel closed during startup.")
        self.socket = socket
        self.reader = asyncio.create_task(self._watch(socket))

    async def _update(self, state):
        if self.url and (state["losses"] != self.losses or self.url != state["url"]):
            await self._offline(reconnecting=not state["ended"])
        self.losses = state["losses"]
        self.error = state["error"]
        self.tail.clear()
        self.tail.extend(state["diagnostics"])
        if state["url"] and self.provider == "hostc" and not self.ingress_port:
            self.error = "Missing hostc forwarding port. Choose Cancel connection, then Start tunnel."
            return
        if state["url"] and not self.url and not self._stop.is_set():
            self.url = state["url"]
            self.log("tunnel", "Tunnel ready", "success", {"url": self.url}, pending=self.pending)
            self.pending = None

    async def _watch(self, socket):
        try:
            try:
                while True:
                    state = json.loads(await socket.recv())
                    await self._update(state)
                    if state["ended"]:
                        break
            finally:
                await self._offline()
        except CONTROL_ERRORS:
            if self.socket:
                self.error = "Lost contact with the tunnel helper. Reconnect from Setup."
        except RuntimeError:
            self.error = "Tunnel cleanup unconfirmed. Check the arm and phone camera before reconnecting."
        finally:
            await socket.close()
            if self.socket:
                self.socket = None
                outcome = "error" if self.error else "cancelled" if self.pending else "success"
                self.log("tunnel", "Tunnel stopped", outcome, {"error": self.error}, pending=self.pending)
                self.pending = None

    async def detach(self):
        async with self._lock:
            if self.socket:
                socket, self.socket = self.socket, None
                await socket.close()
            if self.reader:
                await self.reader

    async def stop(self):
        async with self._lock:
            if self.socket:
                self._stop.set()
                socket = self.socket
                try:
                    await self._offline()
                finally:
                    with suppress(ConnectionClosed):
                        await socket.send("stop")
                    await asyncio.wait_for(asyncio.shield(self.reader), SHUTDOWN_SECONDS + 5)
                if self.error:
                    raise RuntimeError(self.error)


if __name__ == "__main__":
    asyncio.run(TunnelHelper(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])).run())
