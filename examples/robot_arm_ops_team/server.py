import argparse
import asyncio
import contextlib
import logging
import re
import secrets
import signal
import sys
import time
import webbrowser
from difflib import SequenceMatcher
from html import escape
from pathlib import Path
from threading import Thread

import uvicorn
from markdown_it import MarkdownIt
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocketDisconnect

from organization import robot_credentials
from robot_mcp import inspect_tool, mcp_app
from settings import Settings, discover_arm
from station import Station
from tunnel import tunnel_installation, tunnel_providers

logger = logging.getLogger(__name__)
STATIC = Path(__file__).with_name("static")
STAMP = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+)?(?:\*\*)?\[(?:PLANNING|EXECUTION) STAMP\]", re.I | re.M)
# Escape raw HTML and never load embedded images from employee content
MARKDOWN = MarkdownIt("js-default")
MARKDOWN.add_render_rule("image", lambda _renderer, tokens, index, *_: escape(tokens[index].content))
HOST = "127.0.0.1"
DASHBOARD_KEEPALIVE = {"ws_ping_interval": 2, "ws_ping_timeout": 3}
SHUTDOWN_ERROR = {"error": "Server is shutting down."}


def asset(path, name, **options):
    async def serve(request):
        return FileResponse(STATIC / name, **options)

    return Route(path, serve)


class Boundary:
    def __init__(self, app, station, port, *, public):
        self.app = app
        self.station = station
        self.port = port
        self.public = public

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        origin = headers.get("origin")
        websocket = scope["type"] == "websocket"
        if self.station.closing:
            if websocket:
                return await send({"type": "websocket.close", "code": 1001})
            return await JSONResponse(SHUTDOWN_ERROR, status_code=503)(scope, receive, send)
        local = host in (f"{HOST}:{self.port}", f"localhost:{self.port}")
        tunnel = self.station.tunnel
        # hostc rewrites Host and matching Origin to the helper's loopback address
        if self.public and tunnel.url and tunnel.provider == "hostc" and tunnel.ingress_port:
            local = local or host == f"{HOST}:{tunnel.ingress_port}"
        remote = self.public and tunnel.url == f"https://{host}"
        expected = f"http://{host}" if local else f"https://{host}"
        protected = websocket or (not self.public and scope["method"] != "GET")
        if not (local or remote) or (origin != expected and (origin is not None or protected)):
            if websocket:
                return await send({"type": "websocket.close", "code": 1008})
            return await Response(status_code=403)(scope, receive, send)
        if self.public and scope["path"] == "/mcp":
            if websocket:
                return await send({"type": "websocket.close", "code": 1008})
            token = headers.get("authorization", "")
            if token.lower().startswith("bearer "):
                token = token[7:]
            robot_key = self.station.settings.robot_key
            for credential, role in robot_credentials(robot_key).items():
                if secrets.compare_digest(token.encode(), credential.encode()):
                    scope["robot_role"] = role
                    break
            else:
                return await Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})(
                    scope, receive, send
                )
            if self.station.organization_disconnected:
                return await Response(status_code=403)(scope, receive, send)
            if scope["method"] != "POST":
                return await Response(status_code=405, headers={"Allow": "POST"})(scope, receive, send)

            # A slow POST may finish after the operator disconnects or switches organizations
            endpoint, incoming = tunnel.url, receive

            async def receive_mcp():
                message = await incoming()
                if self.station.closing:
                    raise HTTPException(503)
                if (
                    self.station.organization_disconnected
                    or self.station.settings.robot_key != robot_key
                    or tunnel.url != endpoint
                ):
                    raise HTTPException(403)
                return message

            receive = receive_mcp

        async def secure_send(message):
            if message["type"] == "http.response.start":
                message["headers"].extend(
                    [
                        (b"cache-control", b"no-store"),
                        (b"referrer-policy", b"no-referrer"),
                        (b"x-content-type-options", b"nosniff"),
                        (
                            b"content-security-policy",
                            b"default-src 'self'; connect-src 'self' ws://127.0.0.1:* ws://localhost:* wss:; media-src 'self' blob:; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
                        ),
                    ]
                )
            await send(message)

        await self.app(scope, receive, secure_send)


def public_app(station, port):
    app = mcp_app(station)
    app.router.redirect_slashes = False
    app.routes.extend(
        [
            asset("/camera", "phone.html"),
            asset("/camera.js", "camera.js"),
            asset("/phone.css", "phone.css"),
            WebSocketRoute("/camera/stream", station.camera.phone),
        ]
    )
    return Boundary(app, station, port, public=True)


def _render_markdown(records, *fields):
    for record in records:
        for field in fields:
            source = record.get(field)
            record[field + "_html"] = MARKDOWN.render(source) if source else ""


def _render_task_history(entries):
    for entry in entries:
        if entry["role"] in ("owner", "system"):
            continue
        note = entry["note"]
        if match := STAMP.search(note):
            entry["note"] = note[: match.start()].rstrip()
            entry["stamps_html"] = MARKDOWN.render(note[match.start() :])


def _version(value):
    if not value.isdecimal() or len(value) > 10 or int(value) < 1:
        raise ValueError("Select a positive version number.")
    return int(value)


def _inline_changes(before, after):
    # Keep long lines and substantial rewrites readable as whole-line changes
    if not before or not after or max(len(before), len(after)) > 4096:
        return None
    old, new = (re.findall(r"\w+|\s+|[^\w\s]", line) for line in (before, after))
    words = SequenceMatcher(str.isspace, old, new)
    if words.ratio() < 0.6:
        return None

    removed, added = [], []
    for tag, i, end_i, j, end_j in words.get_opcodes():
        if i < end_i:
            removed.append(("".join(old[i:end_i]), tag != "equal"))
        if j < end_j:
            added.append(("".join(new[j:end_j]), tag != "equal"))
    return removed, added


def _highlight_edits(removed, added):
    a = b = 0
    while a < len(removed) and b < len(added):
        pair = _inline_changes(removed[a], added[b])
        if pair:
            removed[a], added[b] = pair
        # Skip an extra unmatched line without shifting every subsequent comparison
        left, right = len(removed) - a, len(added) - b
        if pair or left >= right:
            a += 1
        if pair or right >= left:
            b += 1


def _changes(before, after):
    # Limit comparison work independently of the size supported by the reader
    if max(len(before), len(after)) > 250_000:
        raise ValueError("These versions are too long to compare. Use Read to view each version.")
    old, new = before.splitlines(), after.splitlines()
    if max(len(old), len(new)) > 4_000:
        raise ValueError("Too many lines to compare. Use Read to view each version.")
    groups = []
    for group in SequenceMatcher(None, old, new).get_grouped_opcodes(2):
        rows = []
        for tag, i, end_i, j, end_j in group:
            if tag == "equal":
                rows.extend((a + 1, b + 1, old[a]) for a, b in zip(range(i, end_i), range(j, end_j)))
            else:
                removed, added = old[i:end_i], new[j:end_j]
                _highlight_edits(removed, added)
                rows.extend((a, None, line) for a, line in enumerate(removed, i + 1))
                rows.extend((None, b, line) for b, line in enumerate(added, j + 1))
        groups.append(rows)
    return groups


def dashboard_app(station, port):
    controller = station.controller
    camera = station.camera
    arm_setup = asyncio.Lock()

    async def live(socket):
        await socket.accept()
        try:
            while await socket.receive_text() == "state":
                station.dashboards.add(socket)
                station.last_heartbeat = time.monotonic()
                await socket.send_json(station.state())
        except WebSocketDisconnect:
            pass
        finally:
            station.dashboards.discard(socket)

    async def get(request):
        action = request.path_params["action"]
        params = request.query_params
        if action == "tunnel-providers":
            return {"available": await asyncio.to_thread(tunnel_providers), "install": tunnel_installation()}
        if action == "devices":
            if controller.simulated:
                return {"ports": [], "robot_ids": []}
            return await asyncio.to_thread(discover_arm)
        if action == "tasks":
            tickets = [] if station.organization_disconnected else station.board.list_tasks()
            for ticket in tickets:
                if ticket["status"] in ("completed", "blocked"):
                    summary = STAMP.split(ticket["summary"], maxsplit=1)[0].rstrip()
                    ticket["summary"] = summary or "See the decision in task history."
            return tickets
        if action == "task":
            if station.organization_disconnected:
                raise ValueError("Reconnect this organization to view tasks.")
            return station.board.read(params["id"])
        if action in ("activity", "history", "task-messages"):
            history = station.history
            team = station.history_team
            if action == "activity":
                task = params.get("task")
                events = await history.read(history.events, team, task, params.get("before"))
                if events is None:
                    if params.get("before"):
                        return []
                    return [
                        e
                        for e in station.events
                        if not task
                        or task == (e["details"].get("task_id") or e["details"].get("active_task_id"))
                    ]
                return events
            if action == "task-messages":
                return await history.read(history.messages, team, params["id"]) or []
            before = int(params["before"]) if "before" in params else None
            if before is not None and not 0 < before < 2**63:
                raise ValueError("Invalid capture page.")
            data = await history.read(history.overview, team, before)
            if data is None:
                raise ValueError(history.warning)
            data["tasks"] = 0 if station.organization_disconnected else len(station.board.list_tasks())
            data["files"] = {
                name: path.stat().st_size
                for name in ("history.sqlite3", "tasks.sqlite3", ".config", ".tunnel")
                if (path := history.path.with_name(name)).is_file() and not path.is_symlink()
            }
            return data
        if action == "credits":
            return {"credits": await station.organization.credits()}
        if action == "employee-names":
            employees = station.team["employees"] if station.team else await station.organization.employees()
            return {employee["employee_id"]: employee["name"] for employee in employees}
        if action in ("inbox", "message"):
            org = station.organization
            # The message API scopes reads to the account. Check the selected team separately
            result = await org.message(params["id"]) if action == "message" else None
            employee_id = result["employee_id"] if action == "message" else params["id"]
            if station.team:
                if not any(e["employee_id"] == employee_id for e in station.team["employees"]):
                    raise ValueError("This inbox is outside the selected team. Verify setup again.")
            elif employee_id != station.manager_id:
                await org.role(employee_id)
            if action == "inbox":
                result = await org.inbox(employee_id, params.get("cursor"))
            return result
        if action in ("role", "playbook"):
            version = _version(params["version"]) if "version" in params else None
            org = station.organization
            read = org.role if action == "role" else org.playbook
            if "compare_to" not in params:
                return await read(params["id"], version)
            older = _version(params["compare_to"])
            if version is None or older >= version:
                raise ValueError("Choose an earlier version to compare.")
            before, after = await asyncio.gather(read(params["id"], older), read(params["id"], version))
            field = "role" if action == "role" else "content"
            return {"before": before[field], "after": after[field]}
        raise ValueError("Unknown resource.")

    async def post(action, data):
        settings = station.settings
        if action in (
            "connect",
            "disconnect",
            "read-gains",
            "tune-motor",
        ):
            station.require_dashboard()
            revision = data.get("state_revision")
            controller.check_revision(revision)
            if controller.transitioning or controller.motion_active:
                raise RuntimeError("Stop motion and wait for the arm to settle before changing motor state.")
        elif action in ("move", "test-joints", "calibrate-gripper"):
            station.require_dashboard()
        match action:
            case "inspector":
                return await inspect_tool(station, data)
            case "arm-settings" | "connect" | "disconnect" | "read-gains" | "tune-motor":
                if arm_setup.locked():
                    raise RuntimeError("Another arm connection is in progress.")
                async with arm_setup:
                    if action == "disconnect":
                        return await controller.disconnect(release=True)
                    if action in ("read-gains", "tune-motor"):
                        port, robot_id = ("", "") if controller.simulated else settings.arm_selection(data)
                        return await controller.motor_settings(
                            port,
                            robot_id,
                            revision,
                            data if action == "tune-motor" else None,
                        )
                    if not controller.simulated:
                        await station.setup("arm-settings", data)
                    if action == "connect":
                        try:
                            await controller.connect(settings.port, settings.robot_id)
                            # Opening the bus advances the revision once. A stop invalidates consent.
                            station.require_dashboard()
                            controller.check_revision(
                                revision + 1, "Connection interrupted. Motors not engaged."
                            )
                            await controller.engage()
                        except BaseException:
                            state = controller.state()
                            if (
                                state["state_revision"] != revision
                                and not state["engaged"]
                                and not state["fault"]
                            ):
                                await controller.disconnect()
                            raise
            case "stop":
                return {"hold": await controller.stop("Operator stop")}
            case "revoke-control":
                if not controller.team_task_id or data.get("task_id") != controller.team_task_id:
                    raise RuntimeError("The motion grant ended or changed. Check the current task.")
                return {"hold": await controller.stop("Control revoked by operator")}
            case "preview":
                return await controller.preview_joint_move(
                    data["joint"], data["target"], data["state_revision"]
                )
            case "move":
                return await controller.move(
                    data["joint"],
                    data["target"],
                    data["state_revision"],
                    start_encoders=data.get("start_encoders"),
                )
            case "calibrate-gripper":
                return await controller.calibrate_gripper(data["state_revision"])
            case "test-joints":
                return await controller.test_joints(data["joint"], data["state_revision"])
            case "start-tunnel":
                provider = data.get("provider", settings.tunnel_provider)
                await station.tunnel.start(provider)
                try:
                    await asyncio.to_thread(settings.save_tunnel_provider, station.tunnel.provider)
                except OSError:
                    await station.tunnel.stop()
                    raise
            case "stop-tunnel":
                await station.tunnel.stop()
            case "pair":
                return await camera.pair(station.tunnel.url)
            case "camera-off":
                await camera.disconnect()
            case "capture":
                photo, _ = await station.capture(upload=False)
                return photo
            case "organizations" | "create-organization" | "settings" | "verify":
                return await station.setup(action, data)
            case (
                "disconnect-organization"
                | "forget-organization"
                | "provider-keys"
                | "send"
                | "bind"
                | "install"
                | "update-templates"
                | "staff"
                | "configure"
                | "reconnect"
            ):
                if data.get("organization_id") != settings.organization_id:
                    raise ValueError("The active organization changed. Review the selected team in Setup.")
                if action == "send":
                    if data.get("motion") is True and data.get("arm_context") != station.arm_context:
                        raise ValueError(
                            "Arm or session changed. Review the draft and select Allow motion again."
                        )
                    return await station.send(data)
                return await station.setup(action, data)
            case _:
                raise ValueError("Unknown action.")

    async def api(request):
        action = request.path_params["action"]
        organization_read = action in (
            "credits",
            "employee-names",
            "task",
            "task-messages",
            "inbox",
            "message",
            "role",
            "playbook",
            "verify",
        )
        selection = station.organization_context
        scope = station.history_team
        try:
            if request.method == "GET":
                result = await get(request)
            else:
                data = await request.json()
                # A slow body can finish arriving after the tunnel and arm have closed
                if station.closing:
                    return JSONResponse(SHUTDOWN_ERROR, status_code=503)
                if not isinstance(data, dict):
                    raise ValueError("Expected a JSON object.")
                result = await post(action, data)
                if action == "preview":
                    station.log("dashboard", action, "success", result)
                elif action not in (
                    "verify",
                    "capture",
                    "move",
                    "tune-motor",
                    "start-tunnel",
                    "stop-tunnel",
                    "revoke-control",
                    "send",
                    "inspector",
                ):
                    station.log("dashboard", action, "success", {})
            if action in ("activity", "history", "task-messages") and scope != station.history_team:
                raise ValueError("Organization changed. Open the view again.")
            is_message = action in ("inbox", "message", "send", "staff", "task-messages")
            result = station.redact(
                {} if result is None else result,
                show_task_ids=is_message or action in ("activity", "history", "inspector", "task", "tasks"),
            )
            if is_message:
                if selection != station.organization_context or station.organization_disconnected:
                    raise ValueError("The organization changed. Refresh the selected team.")
                messages = (
                    result
                    if action == "task-messages"
                    else result["result"] if action == "inbox" else [result]
                )
                await station.prepare_messages(messages, remember=action != "task-messages")
                await asyncio.to_thread(_render_markdown, messages, "text", "response")
            elif action == "task":
                await asyncio.to_thread(_render_task_history, result["entries"])
            elif action == "verify":
                await asyncio.to_thread(_render_markdown, result["employees"], "role")
                for book in result.get("playbooks", []):
                    book.pop("body", None)
                for item in result.get("template_changes", []):
                    try:
                        item["changes"] = await asyncio.to_thread(_changes, item.pop("hosted"), item.pop("local"))
                    except ValueError as exc:
                        item["error"] = str(exc)
            elif action in ("role", "playbook"):
                if "before" in result:
                    result = {"changes": await asyncio.to_thread(_changes, result["before"], result["after"])}
                else:
                    await asyncio.to_thread(
                        _render_markdown, [result], "role" if action == "role" else "content"
                    )
            # A different account may be selected while fetching or rendering hosted content
            if organization_read and (
                station.organization_disconnected or selection != station.organization_context
            ):
                raise ValueError("The organization changed. Refresh the selected team.")
            return JSONResponse(result)
        except (ValueError, RuntimeError) as exc:
            error = str(exc)
        except (KeyError, TypeError, AttributeError):
            error = "Invalid request. Check the fields and try again."
        except OSError as exc:
            error = f"{type(exc).__name__} during {action}. Check the connection and settings."
            logger.error("%s", error)
        if action not in ("history", "activity"):
            station.log("dashboard", action, "error", {"error": error})
        payload = {"error": error}
        if action == "send" and not (station.team and station.team.get("ready")):
            payload["team_changed"] = True
        return JSONResponse(station.redact(payload), status_code=400)

    async def image(request):
        name = request.path_params["name"]
        try:
            jpeg = camera.preview if name == "preview" else station.find_photo(name)[1]
        except ValueError:
            team = station.history_team
            jpeg = await station.history.read(station.history.image, team, name)
            if team != station.history_team:
                jpeg = None
        if not jpeg:
            return Response(status_code=404)
        return Response(jpeg, media_type="image/jpeg")

    app = Starlette(
        routes=[
            asset("/", "index.html"),
            asset("/camera.js", "camera.js"),
            asset("/studio.css", "studio.css"),
            asset("/studio.js", "studio.js"),
            asset("/tasks.js", "tasks.js"),
            asset("/follower.js", "follower.js"),
            asset("/arm.js", "arm.js"),
            asset("/so101.glb", "so101.glb"),
            asset("/ui.js", "ui.js"),
            asset("/team.js", "team.js"),
            asset("/diagrams.js", "diagrams.js"),
            asset(
                "/diagram-worker.js",
                "diagram-worker.js",
                headers={"Content-Security-Policy": "default-src 'none'; script-src 'self'"},
            ),
            asset(
                "/mermaid.min.js",
                "mermaid.min.js.gz",
                media_type="application/javascript",
                headers={"Content-Encoding": "gzip"},
            ),
            asset("/inspector.js", "inspector.js"),
            Route("/api/{action}", api, methods=["GET", "POST"]),
            Route("/images/{name}", image),
            WebSocketRoute("/live", live),
            WebSocketRoute("/camera/stream", camera.webcam),
        ]
    )
    return Boundary(app, station, port, public=False)


class AppServer(uvicorn.Server):
    # Both listeners share one process and one shutdown sequence
    def capture_signals(self):
        return contextlib.nullcontext()

    async def listen(self):
        try:
            await self.serve()
        except SystemExit:
            # Uvicorn exits on a failed bind. Let the other listener and the station close first
            raise RuntimeError(
                f"Could not start the server on port {self.config.port}. Check the error above or change --port."
            ) from None


async def main(settings, simulate, no_browser):
    port = settings.dashboard_port
    public_port = port + 1
    station = Station(settings, simulate, public_port)
    apps = [(dashboard_app(station, port), port), (public_app(station, public_port), public_port)]
    servers = [
        AppServer(
            uvicorn.Config(
                app,
                host=HOST,
                port=port,
                access_log=False,
                log_level="warning",
                proxy_headers=False,
                ws="websockets-sansio",
                **({} if app.public else DASHBOARD_KEEPALIVE),
                ws_max_size=3 * 1024 * 1024,
                timeout_graceful_shutdown=3,
            )
        )
        for app, port in apps
    ]
    loop = asyncio.get_running_loop()
    quitting = asyncio.Event()
    if sys.platform == "win32":
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGBREAK):
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(quitting.set))
    else:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            loop.add_signal_handler(sig, quitting.set)
    watcher = asyncio.create_task(station.watch_operator())
    listeners = [asyncio.create_task(server.listen()) for server in servers]
    for task in [*listeners, watcher]:
        task.add_done_callback(lambda _: quitting.set())
    try:
        while not quitting.is_set() and not all(server.started for server in servers):
            await asyncio.sleep(0.05)
        if not quitting.is_set():
            settings.save_dashboard_port()
            await station.tunnel.restore()
            url = f"http://{HOST}:{port}"
            print(f"Robot Arm Operations  {url}", flush=True)
            if not no_browser:
                # A foreground browser on Linux can block until its window closes
                Thread(target=webbrowser.open, args=(url,), daemon=True).start()
            await quitting.wait()
    finally:
        watcher.cancel()
        try:
            await station.close()
        finally:
            # Keep the public port reserved until the tunnel helper has detached
            for server in servers:
                server.should_exit = True
            results = await asyncio.gather(*listeners, watcher, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception):
                raise result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Open the local SO-101 dashboard and robot MCP.")
    parser.add_argument(
        "--simulate", action="store_true", help="Use a virtual arm without opening a serial port."
    )
    parser.add_argument(
        "--port",
        type=int,
        help="Set and remember the dashboard port (default 8765). The bridge uses the next port.",
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="Print the dashboard URL without opening it."
    )
    args = parser.parse_args()
    try:
        settings = Settings.load(dashboard_port=args.port)
    except ValueError as error:
        parser.error(str(error))
    except OSError:
        parser.error("Check that local/.config and its directory are readable and writable.")
    asyncio.run(main(settings, args.simulate, args.no_browser))
