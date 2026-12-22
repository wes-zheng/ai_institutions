import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from markdown_it import MarkdownIt

import settings
from controller import JOINTS
from organization import robot_token
from server import public_app
from station import Station


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "CONFIG_FILE", tmp_path / ".config")
    for name in (
        "PROMPT_FUNCTIONS_API_KEY",
        "ROBOT_MCP_API_KEY",
        "ROBOT_ACCESS",
        "DASHBOARD_PORT",
        "TUNNEL_PROVIDER",
        "ARM_PORT",
        "ARM_ID",
        "PROMPT_FUNCTIONS_ORGANIZATION_ID",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest_asyncio.fixture
async def page():
    from playwright.async_api import async_playwright

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            channel="chrome",
            args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
        )
        try:
            context = await browser.new_context()
            page = await context.new_page()
            page.set_default_timeout(5500)
            errors = []
            page.on("pageerror", errors.append)
            yield page
            assert not errors
        finally:
            await browser.close()


@pytest.fixture(scope="module")
def playbook_example(tmp_path_factory):
    # Execute only Python fences from bundled files, never from hosted guides or messages
    def load(name):
        guide = Path(__file__).parents[1] / "playbooks" / f"{name}.md"
        tokens = MarkdownIt().parse(guide.read_text(encoding="utf-8"))
        source = "\n".join(t.content for t in tokens if t.type == "fence" and t.info == "python")
        path = tmp_path_factory.mktemp("playbook") / f"{name}.py"
        path.write_text(source, encoding="utf-8")
        return SimpleNamespace(**run_path(str(path)))

    return load


@pytest_asyncio.fixture
async def station():
    station = Station(settings.Settings(), True, 8766)
    station.tunnel.url = "https://test-session.trycloudflare.com"
    yield station
    await station.close()


def assign_task(station):
    task = station.controller.grant()
    station.board.open(task, "Exercise the assigned joints. Empty arm only.")
    station.board.update(
        task,
        "manager",
        1,
        "Assign positioning",
        owner="manipulation",
        next_action="Move to the target and verify it",
        criteria="Measured joint positions match the targets",
        limits="Empty arm only",
    )
    return task


class MCPClient(httpx.AsyncClient):
    async def rpc(self, method, params):
        payload = {"jsonrpc": "2.0", "id": 4, "method": method, "params": params}
        response = await self.post("/mcp", json=payload)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/json")
        result = response.json()
        assert result["id"] == 4
        assert "error" not in result
        return result["result"]

    async def call(self, name, *, error=False, **arguments):
        result = await self.rpc("tools/call", {"name": name, "arguments": arguments})
        assert result["isError"] is error
        text = result["content"][0]["text"]
        if error:
            assert "structuredContent" not in result
            return text
        assert json.loads(text) == result["structuredContent"]
        return result["structuredContent"]


@pytest.fixture
def mcp_client():
    @asynccontextmanager
    async def connect(station, role="manipulation"):
        public = public_app(station, station.tunnel.port)
        headers = {
            "Authorization": f"Bearer {robot_token(station.settings.robot_key, role)}",
            "Accept": "application/json, text/event-stream",
        }
        async with (
            public.app.router.lifespan_context(public.app),
            MCPClient(
                transport=httpx.ASGITransport(app=public), base_url=station.tunnel.url, headers=headers
            ) as client,
        ):
            yield client

    return connect


class Bus:
    def __init__(self):
        self.is_calibrated = True
        self.motors = {joint: SimpleNamespace(id=id_) for id_, joint in enumerate(JOINTS, 1)}
        self.raw = dict.fromkeys(JOINTS, 2000)
        self.goals = self.raw.copy()
        self.p = dict.fromkeys(JOINTS, 16)
        self.torque = False
        self.status = 0
        self.calls = []

    def sync_read(self, register, *, normalize, num_retry=0):
        assert not normalize
        if register == "P_Coefficient":
            return self.p.copy()
        if register == "Goal_Position":
            return self.goals.copy()
        if register == "Present_Position":
            return self.raw.copy()
        return dict.fromkeys(
            JOINTS,
            {
                "Status": self.status,
                "Present_Voltage": 121,
                "Max_Torque_Limit": 1000,
                "Protection_Current": 500,
                "Overload_Torque": 80,
                "D_Coefficient": 32,
                "Torque_Enable": self.torque,
            }.get(register, 0),
        )

    def sync_write(self, register, values, *, normalize):
        assert not normalize and register == "Goal_Position"
        self.calls.append(values.copy())
        self.goals.update(values)
        self.raw.update(values)

    def connect(self):
        self.calls.append("connect")

    def disconnect(self, *, disable_torque):
        assert not disable_torque
        self.calls.append("disconnect")

    def enable_torque(self):
        self.calls.append("engage")
        self.torque = True

    def write(self, register, joint, value, *, normalize):
        assert register == "P_Coefficient" and not normalize and not self.torque
        self.calls.append((register, joint, value))
        self.p[joint] = value

    def disable_torque(self, joint=None, *, num_retry=0):
        if joint:
            assert not self.torque
            self.calls.append(("unlock", joint))
            return
        self.calls.append("release")
        self.torque = False


@pytest.fixture
def bus(monkeypatch):
    bus = Bus()
    bus.calibration = {
        name: SimpleNamespace(id=motor.id, range_min=1000, range_max=3000, drive_mode=0)
        for name, motor in bus.motors.items()
    }
    monkeypatch.setitem(
        sys.modules,
        "lerobot.robots.so_follower",
        SimpleNamespace(
            SO101FollowerConfig=SimpleNamespace,
            SO101Follower=lambda config: SimpleNamespace(bus=bus, calibration=bus.calibration),
        ),
    )
    return bus
