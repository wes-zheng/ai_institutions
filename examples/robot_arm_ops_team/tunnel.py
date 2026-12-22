import asyncio
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import time
from collections import deque
from contextlib import suppress
from pathlib import Path

import httpx

CHECK_SECONDS = 2
CONNECT_SECONDS = 30
SHUTDOWN_SECONDS = 4
WINDOWS = sys.platform == "win32"
HOSTS = {
    "cloudflare": r"https://[a-z0-9-]+\.trycloudflare\.com",
    "hostc": r"https://[a-z0-9-]+\.hostc\.app",
}


def is_tunnel_endpoint(url):
    return any(re.fullmatch(host + "/mcp", url) for host in HOSTS.values())


def tunnel_installation():
    cloudflare = node = ""
    if sys.platform == "darwin":
        cloudflare, node = "brew install cloudflared", "brew install node"
    elif sys.platform == "win32":
        cloudflare = "winget install --id Cloudflare.cloudflared --exact"
        node = "winget install --id OpenJS.NodeJS.LTS --exact"
    elif sys.platform == "linux":
        arch = {"x86_64": "amd64", "aarch64": "arm64", "armv7l": "arm", "i686": "386"}.get(platform.machine())
        if arch:
            cloudflare = (
                "mkdir -p ~/.local/bin && curl -fL https://github.com/cloudflare/cloudflared/releases/"
                f"latest/download/cloudflared-linux-{arch} -o ~/.local/bin/cloudflared "
                '&& chmod +x ~/.local/bin/cloudflared && export PATH="$HOME/.local/bin:$PATH"'
            )
        if shutil.which("pacman"):
            cloudflare, node = "sudo pacman -S cloudflared", "sudo pacman -S nodejs npm"
        elif shutil.which("apk"):
            node = "sudo apk add nodejs npm"
        elif shutil.which("dnf"):
            node = "sudo dnf install nodejs24 nodejs24-npm"
        elif shutil.which("snap"):
            node = "sudo snap install node --classic --channel=24/stable"
        elif os.getenv("NVM_DIR"):
            node = "nvm install --lts"
        elif arch in ("amd64", "arm64"):
            # Debian and Ubuntu repositories can still ship Node versions older than hostc requires
            release = "v24.24.0"
            archive = f"node-{release}-linux-{'x64' if arch == 'amd64' else 'arm64'}"
            node = (
                f"mkdir -p ~/.local && curl -fL https://nodejs.org/dist/{release}/{archive}.tar.xz "
                f"-o ~/.local/{archive}.tar.xz && tar -xf ~/.local/{archive}.tar.xz -C ~/.local "
                f'&& export PATH="$HOME/.local/{archive}/bin:$PATH"'
            )
    return {
        "cloudflare": {"command": cloudflare, "url": "https://developers.cloudflare.com/tunnel/downloads/"},
        "hostc": {"command": node, "url": "https://nodejs.org/en/download"},
    }


def tunnel_providers():
    available = {"cloudflare": bool(shutil.which("cloudflared")), "hostc": False}
    if shutil.which("npx") and shutil.which("node"):
        try:
            version = subprocess.check_output(["node", "--version"], timeout=2, stderr=subprocess.DEVNULL)
            match = re.match(rb"v(\d+)\.(\d+)\.", version)
            available["hostc"] = bool(match and tuple(map(int, match.groups())) >= (22, 1))
        except (OSError, subprocess.SubprocessError):
            pass
    return available


def _windows_job(pid):
    import pywintypes
    import win32api
    import win32con
    import win32job

    # Windows closes the job on helper exit, including children that outlive npx
    with suppress(pywintypes.error):
        job = win32job.CreateJobObject(None, None)
        kind = win32job.JobObjectExtendedLimitInformation
        info = win32job.QueryInformationJobObject(job, kind)
        info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, kind, info)
        child = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, pid)
        win32job.AssignProcessToJobObject(job, child)
        return job


class Tunnel:
    def __init__(self, port, log, on_loss, provider):
        self.port = port
        self.log = log
        self.on_loss = on_loss
        self.provider = provider
        self.url = ""
        self.reader = None
        self.error = ""
        self.tail = deque(maxlen=6)
        self._lock = asyncio.Lock()
        self._stop = asyncio.Event()

    @property
    def endpoint(self):
        return self.url + "/mcp" if self.url else ""

    @property
    def _running(self):
        return self._lock.locked() or (self.reader is not None and not self.reader.done())

    def state(self):
        running = self._running
        return {
            "provider": self.provider,
            "url": self.url,
            "starting": running and not self.url and not self._stop.is_set(),
            "stopping": running and self._stop.is_set(),
            "error": self.error,
            "diagnostics": list(self.tail),
        }

    def _check_start(self, provider):
        if not isinstance(provider, str) or provider not in HOSTS:
            raise ValueError("Choose Cloudflare or hostc.")
        if self._running:
            raise RuntimeError("The tunnel is already running or stopping.")

    async def _offline(self, *, reconnecting=False):
        if not self.url:
            return
        self.url = ""
        if reconnecting:
            self.error = "Tunnel connection lost. Reconnecting…"
            self.log("tunnel", "Tunnel lost", "error", {"provider": self.provider})
        await self.on_loss()


class QuickTunnel(Tunnel):
    def __init__(self, port, log, on_loss, provider):
        super().__init__(port, log, on_loss, provider)
        self.metrics_port = port + 1
        self.process = None
        self._hostname = ""

    async def start(self, provider="cloudflare"):
        self._check_start(provider)
        async with self._lock:
            self.provider = provider
            self._stop.clear()
            self._hostname = self.error = ""
            self.tail.clear()
            target = f"127.0.0.1:{self.port}"
            if provider == "hostc":
                if not (await asyncio.to_thread(tunnel_providers))["hostc"]:
                    raise RuntimeError("Install Node.js 22.1 or newer with npx, then check again.")
                command = (
                    "npx.cmd" if WINDOWS else "npx",
                    "--yes",
                    "--ignore-scripts",
                    "hostc@2.2.0",
                    target,
                    "--server",
                    "https://hostc.dev",
                )
            else:
                if not shutil.which("cloudflared"):
                    raise RuntimeError("Install cloudflared and check again.")
                command = (
                    "cloudflared",
                    "tunnel",
                    "--no-autoupdate",
                    "--loglevel",
                    "info",
                    "--metrics",
                    f"127.0.0.1:{self.metrics_port}",
                    "--url",
                    f"http://{target}",
                )
            self.process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-S",
                Path(__file__).with_name("tunnel_launcher.py"),
                *command,
                start_new_session=not WINDOWS,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            startup = self.log("tunnel", "Starting tunnel", "pending", {"provider": provider})
            self.reader = asyncio.create_task(self._watch(self.process, startup))

    async def _read_output(self, stream):
        hostc_url = ""
        async for line in stream:
            message = re.sub(r"\x1b\[[0-9;]*m", "", line.decode(errors="replace")).strip()
            if self.provider == "hostc":
                # hostc announces the URL after connecting and may replace it on reconnect
                url, _, target = message.partition("→")
                if target.strip() == f"http://127.0.0.1:{self.port}" and re.fullmatch(
                    HOSTS["hostc"], url.strip()
                ):
                    if self.url and self.url != url.strip():
                        self._hostname = ""
                        await self._offline(reconnecting=True)
                    hostc_url = self._hostname = url.strip()
                elif message.startswith(("Connection lost (", "Still reconnecting:")):
                    self._hostname = ""
                    await self._offline(reconnecting=True)
                elif message == "Reconnected.":
                    self._hostname = hostc_url
            elif not self._hostname and (match := re.search(HOSTS["cloudflare"] + r"(?=\s|$|\|)", message)):
                self._hostname = match.group()
            warning = self._diagnostic(message.lower())
            if warning and (not self.tail or self.tail[-1] != warning):
                self.tail.append(warning)
                self.log("tunnel", "Connection warning", "error", {"warning": warning})

    def _diagnostic(self, message):
        # Startup errors can be plain text. Never retain raw URLs, tokens or local paths
        if self.provider == "hostc":
            if message.startswith("error too many tunnels"):
                return "hostc’s request limit was reached. Wait a minute or try Cloudflare."
            if message.startswith("npm error"):
                return "npx could not start hostc. Check npm and your network."
            if message.startswith("error "):
                return "hostc could not keep the tunnel open. Retry or choose Cloudflare."
            return
        if match := re.search(r"quick tunnel provisioning failed with status (\d{3})\b", message):
            status = match[1]
            if status == "429":
                return "Cloudflare’s request limit was reached (HTTP 429). Wait before trying again."
            return f"Cloudflare could not create the tunnel (HTTP {status})."
        if "incorrect usage" in message or "flag provided but not defined" in message:
            return "cloudflared rejected the startup options. Check the installed version."
        if "address already in use" in message:
            return f"Metrics port {self.metrics_port} is in use."
        if "lookup " in message or "no such host" in message or "dns lookup" in message:
            return "Cloudflare DNS lookup failed."
        if "x509:" in message or "certificate verify failed" in message:
            return "Cloudflare TLS certificate verification failed."
        if "timeout" in message or "timed out" in message:
            return "Cloudflare connection timed out."
        if "failed to request quick tunnel" in message:
            return "Could not reach the Cloudflare Quick Tunnel API."
        if "quick tunnel provisioning failed" in message or "failed to unmarshal quick tunnel" in message:
            return "Cloudflare could not provision a Quick Tunnel."
        if re.search(r"\b(err|wrn|fatal)\b", message):
            return "Cloudflared reported a connection warning."

    async def _ready(self, client):
        try:
            result = await client.get(f"http://127.0.0.1:{self.metrics_port}/ready")
            return result.status_code == 200 and result.json().get("readyConnections", 0) > 0
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            return False

    async def _watch(self, process, startup):
        output = asyncio.create_task(self._read_output(process.stdout))
        stopping = asyncio.create_task(self._stop.wait())
        failure = ""
        job = None
        try:
            if WINDOWS and process.returncode is None:
                job = _windows_job(process.pid)
                if job is None:
                    failure = "Windows could not isolate the tunnel process."
                    return
                if not self._stop.is_set():
                    process.stdin.write(b"1")
                process.stdin.close()
            async with httpx.AsyncClient(timeout=1, trust_env=False) as client:
                deadline = time.monotonic() + CONNECT_SECONDS
                while not self._stop.is_set() and not output.done():
                    ready = self._hostname and (self.provider == "hostc" or await self._ready(client))
                    if self._stop.is_set() or output.done() or process.returncode is not None:
                        break
                    if ready:
                        deadline = time.monotonic() + CONNECT_SECONDS
                        if not self.url:
                            self.url, self.error = self._hostname, ""
                            self.log("tunnel", "Tunnel ready", "success", {"url": self.url}, pending=startup)
                            startup = None
                    elif self.url:
                        await self._offline(reconnecting=True)
                    if not self.url and time.monotonic() >= deadline:
                        failure = "Tunnel connection timed out."
                        break
                    await asyncio.wait(
                        (output, stopping), timeout=CHECK_SECONDS, return_when=asyncio.FIRST_COMPLETED
                    )
        finally:
            try:
                await self._offline()
            finally:
                stopping.cancel()
                if not self._stop.is_set() and not failure:
                    # The last line and process exit can arrive in either order
                    with suppress(TimeoutError):
                        await asyncio.wait_for(process.wait(), 0.25)
                await self._shutdown(process, job)
                read_error, _ = await asyncio.gather(output, stopping, return_exceptions=True)
                # An overlong line can stop the reader and leave process.wait() blocked on a full pipe
                if isinstance(read_error, Exception) and process.stdout.exception() is None:
                    while await process.stdout.read(64 * 1024):
                        pass
                await process.wait()
                self.process = None
                if self._stop.is_set():
                    if startup is not None:
                        self.log("tunnel", "Tunnel startup", "cancelled", {}, pending=startup)
                    else:
                        self.log("tunnel", "Tunnel stopped", "success", {})
                else:
                    if isinstance(read_error, Exception):
                        executable = "hostc" if self.provider == "hostc" else "cloudflared"
                        failure = f"Could not read {executable} output."
                    if not self.tail:
                        stage = "Hostname received." if self._hostname else "No hostname received."
                        self.tail.append(f"{stage} No specific warning captured.")
                    failure = failure or f"Tunnel exited (code {process.returncode})."
                    self.error = f"{failure} {self.tail[-1]}"
                    self.log(
                        "tunnel",
                        "Tunnel stopped",
                        "error",
                        {"exit_code": process.returncode, "error": self.error},
                        pending=startup,
                    )

    async def _shutdown(self, process, job):
        if job is not None:
            job.Close()
        elif process.returncode is None:
            with suppress(ProcessLookupError):
                if self.provider == "hostc" and not WINDOWS:
                    os.killpg(process.pid, signal.SIGHUP)
                else:
                    process.terminate()
        with suppress(TimeoutError):
            await asyncio.wait_for(process.wait(), SHUTDOWN_SECONDS)
        # Close the watchdog pipe even when npx exited before its shell or hostc
        if not WINDOWS:
            process.stdin.close()
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()

    async def stop(self):
        async with self._lock:
            if self.reader and not self.reader.done():
                self._stop.set()
                self.error = ""
                try:
                    await self._offline()
                finally:
                    await asyncio.shield(self.reader)
