import asyncio
import json
import os
import re
import socket
import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import uvicorn

import settings
from conftest import assign_task
from controller import JOINTS
from organization import (
    PLAYBOOKS,
    ROBOT_LABEL,
    ROLE_TOOLS,
    SPECIALTIES,
    Organization,
    robot_token,
    role_text,
)
from server import DASHBOARD_KEEPALIVE, AppServer, dashboard_app
from settings import Settings
from station import Station

BROWSER_TESTS = os.getenv("ROBOT_BROWSER_TESTS") == "1"
if BROWSER_TESTS:
    from playwright.async_api import expect

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not BROWSER_TESTS, reason="opt-in Chrome tests"),
]


@pytest_asyncio.fixture
async def studio(monkeypatch, page):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        settings = Settings(organization_id="test", owner_key="owner-for-virtual-lab")
        station = Station(settings, True, port + 1)
        station.tunnel.url = "https://virtual-lab.trycloudflare.com"
        app = dashboard_app(station, port)
        server = AppServer(
            uvicorn.Config(app, log_level="error", ws="websockets-sansio", **DASHBOARD_KEEPALIVE)
        )
        listener = asyncio.create_task(server.serve(sockets=[sock]))
        transport = AsyncMock(side_effect=AssertionError("Unexpected service request"))
        monkeypatch.setattr(Organization, "_request", transport)
        monkeypatch.setattr(Organization, "credits", AsyncMock(return_value=1000))
        try:
            async with asyncio.timeout(5):
                while not server.started:
                    await asyncio.sleep(0.01)
            await page.set_viewport_size({"width": 1366, "height": 900})
            await page.goto(f"http://127.0.0.1:{port}")
            await page.wait_for_selector("#axes .axis")
            yield station, page, transport
        finally:
            server.should_exit = True
            await station.close()
            await listener


async def open_all_events(page):
    await page.get_by_role("link", name="Server Inspector").click()
    await page.get_by_role("link", name="All events").click()


async def test_manual_and_responsive_dashboard(studio):
    station, page, _ = studio
    await expect(page.locator(".brand")).to_have_text("Robot Arm Operations")
    await expect(page).to_have_title("Robot Arm Operations · SO-101")
    await expect(page.locator("#mode")).to_have_text("Arm offline")
    await expect(page.get_by_role("button", name="Emergency stop")).to_have_count(1)
    await expect(page.locator("#stop")).to_have_attribute("aria-keyshortcuts", "Escape")
    await expect(page.locator("#stop")).to_contain_text("Shortcut · Esc")
    for width in (320, 375, 390, 640, 901, 1050, 1150):
        await page.set_viewport_size({"width": width, "height": 812})
        brand = await page.locator(".brand").bounding_box()
        stop = await page.locator("#stop").bounding_box()
        assert brand["x"] + brand["width"] <= stop["x"]
        assert stop["x"] + stop["width"] <= width
        if width > 500:
            assert abs(brand["y"] + brand["height"] / 2 - stop["y"] - stop["height"] / 2) <= 1
        else:
            mode = await page.locator("#mode").bounding_box()
            assert mode["y"] >= brand["y"] + brand["height"] and mode["x"] + mode["width"] <= stop["x"]
    await page.set_viewport_size({"width": 1366, "height": 900})
    await page.get_by_role("link", name="Task Board").click()
    await expect(page.locator("#boardIntro")).to_contain_text("Allow motion")
    await expect(page.locator("#board")).to_be_hidden()
    await expect(page.locator("#activity #events")).to_be_hidden()
    await open_all_events(page)
    await expect(page.locator("#allEvents #events .empty")).to_be_visible()
    await expect(page.locator("#toast")).to_be_hidden()
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    assert await page.locator("#axes .axis").count() == 6
    shoulder = page.locator("#axis-shoulder_pan")
    assert await shoulder.is_disabled()
    await page.locator("#motors").click()
    await page.wait_for_selector("#axis-shoulder_pan:enabled")
    await expect(page.locator("#mode")).to_have_text("Manual mode")
    await page.get_by_label("Increase Shoulder pan").click()
    await expect(shoulder).to_have_value("5")
    await expect(shoulder).to_be_enabled()
    async with page.expect_response("**/api/move") as step:
        await shoulder.press("ArrowRight")
    assert (await step.value).ok
    await expect(shoulder).to_be_enabled()
    await expect(shoulder).to_have_value(re.compile(r"5\.[1-9]"))
    revision = station.controller.state()["state_revision"]
    await shoulder.evaluate("""slider => {
        slider.value = 10;
        for (const type of ["input", "pointercancel", "change"]) slider.dispatchEvent(new Event(type));
    }""")
    await expect(shoulder).to_have_value(re.compile(r"5\.[1-9]"))
    assert station.controller.state()["state_revision"] == revision
    target = page.get_by_label("Wrist roll target")
    await target.fill("35")
    await page.locator("#stop").click()
    await page.get_by_text("Motion stopped.", exact=False).wait_for()
    assert station.controller.state()["state_revision"] == revision + 1
    await expect(target).to_be_enabled()
    await target.fill("35")
    await target.press("Enter")
    await expect(page.locator("#axis-wrist_roll")).to_be_disabled()
    await expect(page.locator(".axis.moving label")).to_have_text("Wrist roll")
    await page.locator("#axis-elbow_flex").hover()
    await expect(page.locator("#viewLabel")).to_have_text("Wrist roll")
    await expect(page.locator(".axis.moving label")).to_have_text("Wrist roll")
    await page.keyboard.press("Escape")
    await expect(page.locator(".axis.moving")).to_have_count(0)
    await expect(page.locator("#viewLabel")).to_have_text("Joint diagram")
    await page.wait_for_selector("#axis-wrist_roll:enabled")
    assert station.controller.state()["joints"]["wrist_roll"]["position"] < 35
    await page.locator("#telemetry summary").click()
    await page.wait_for_selector("#sensors td")
    assert await page.locator("#sensors tr").count() == 6
    await open_all_events(page)
    await page.locator("#jointFilter").select_option("shoulder_pan")
    await page.wait_for_selector("#events details")
    assert "Shoulder pan" in await page.locator("#events").inner_text()
    for width in (390, 768, 1280):
        await page.set_viewport_size({"width": width, "height": 820})
        for tab, panel in (
            ("Setup", "setup"),
            ("Robot Control", "control"),
            ("AI Organization", "organization"),
            ("Task Board", "activity"),
            ("Server Inspector", "inspector"),
        ):
            await page.locator("nav").get_by_text(tab, exact=True).click()
            await page.wait_for_selector("#" + panel)
            assert await page.evaluate("document.body.scrollWidth <= innerWidth")
            assert await page.locator("section:visible h1").evaluate(
                "el => el.getBoundingClientRect().top >= document.querySelector('header').offsetHeight - 1"
            )
    await page.locator('nav a[href="#control"]').click()
    await page.locator("#motors").click()
    await page.locator("#modalActions").get_by_text("Release and disconnect").click()
    await page.wait_for_selector("#axis-shoulder_pan:disabled")
    assert not station.controller.state()["engaged"]


async def test_tuning_in_setup_requires_disconnect_for_edits_and_restore(studio):
    station, page, transport = studio
    await page.get_by_role("link", name="Setup").click()
    await page.locator("#motorTuning summary").click()
    await expect(
        page.locator("#telemetry #motorTuning,#telemetry #gripFeedback,#selfClearance")
    ).to_have_count(0)
    for width in (1366, 1280):
        await page.set_viewport_size({"width": width, "height": 900})
        assert await page.locator("#tuningForm").evaluate("e => e.scrollWidth <= e.clientWidth")
        for status in ("tuningStatus", "gripStatus"):
            badge = page.locator("#" + status)
            await expect(badge).to_have_css("text-align", "center")
            await expect(badge).to_have_css("justify-content", "center")
            gap = await badge.evaluate(
                "badge => badge.parentElement.getBoundingClientRect().right - badge.getBoundingClientRect().right"
            )
            assert 12 <= gap <= 26
    joint = page.locator("#tuningJoint")
    value = page.locator("#newP")
    apply = page.locator("#applyP")
    restore = page.locator("#restoreP")
    confirm = page.locator("#modalActions .primary")
    await expect(joint.locator("option")).to_have_count(6)
    await joint.select_option("elbow_flex")
    await expect(restore).to_be_disabled()
    for invalid in ("", "0", "33", "16.5", "16"):
        await value.fill(invalid)
        await expect(apply).to_be_disabled()
    await value.fill("24")
    await value.press("Enter")
    await expect(page.locator("#modalTitle")).to_have_text("Elbow flex · P 16 → 24?")
    await page.locator("#modalActions").get_by_text("Cancel").click()
    await expect(value).to_have_value("24")
    await expect(page.locator("#currentP")).to_have_text("16")
    await apply.click()
    await confirm.click()
    await expect(page.locator("#currentP")).to_have_text("24")
    await expect(restore).to_be_enabled()
    await joint.select_option("gripper")
    await expect(value).to_have_value("16")
    await joint.select_option("elbow_flex")
    await expect(value).to_have_value("24")
    await page.locator("#connect").click()
    await expect(page.locator("#connect")).to_have_text("Disconnect arm")
    await expect(value).to_be_disabled()
    await expect(restore).to_be_disabled()
    await page.locator("#connect").click()
    await expect(confirm).to_have_text("Release and disconnect")
    await confirm.click()
    await restore.click()
    await expect(page.locator("#modalTitle")).to_have_text("Elbow flex · P 24 → 16?")
    await confirm.click()
    await expect(value).to_have_value("16")
    await expect(restore).to_be_disabled()
    assert not station.state()["connected"] and not station.state()["engaged"]
    transport.assert_not_awaited()


async def test_disconnected_gain_session_never_enables_hardware(studio, bus, monkeypatch):
    station, page, _ = studio
    arm = station.controller
    await arm.disconnect()
    arm.simulated = False
    monkeypatch.setattr("server.discover_arm", lambda: {"ports": ["mock"], "robot_ids": ["so101"]})
    await page.reload()
    await page.locator('nav a[href="#setup"]').click()
    await page.locator("#motorTuning summary").click()
    await page.locator("#readGains").click()
    await expect(page.locator("#currentP")).to_have_text("16")
    assert bus.calls == ["connect", "disconnect"]
    await page.locator("#tuningJoint").select_option("elbow_flex")
    await page.locator("#newP").fill("20")
    await page.locator("#applyP").click()
    await page.locator("#modalActions .primary").click()
    await expect(page.locator("#currentP")).to_have_text("20")
    assert bus.p["elbow_flex"] == 20 and not bus.torque
    assert not arm.state()["connected"] and bus.calls[-1] == "disconnect"
    await page.locator("#connect").click()
    async with page.expect_response("**/api/connect") as response:
        await page.locator("#modalActions .primary").click()
    assert (await response.value).ok, await (await response.value).text()
    await expect(page.locator("#connect")).to_have_text("Disconnect arm")
    await expect(page.locator("#readGains")).to_be_hidden()
    await expect(page.locator("#newP")).to_be_disabled()
    await expect(page.locator("#restoreP")).to_be_disabled()
    await page.locator("#connect").click()
    await page.locator("#modalActions .primary").click()
    await expect(page.locator("#readGains")).to_be_visible()
    await page.locator("#readGains").click()
    await expect(page.locator("#restoreP")).to_be_enabled()
    await page.locator("#ports").select_option("custom")
    await expect(page.locator("#tuningForm")).to_be_hidden()
    assert bus.calls.count("engage") == 1 and not bus.torque


async def test_expand_camera_preserves_stream_and_escape_still_stops_active_control(studio, monkeypatch):
    station, page, transport = studio
    expand = page.get_by_role("button", name="Expand camera view")
    await expect(expand).to_be_disabled()
    await page.locator("#source").select_option("webcam")
    await expect(page.locator("#capture")).to_be_enabled()
    preview = page.locator("#preview")
    size = await preview.bounding_box()
    await preview.evaluate("el => window.livePreview = el")
    await expand.click()
    await expect(page.locator(".viewer.expanded")).to_have_count(1)
    assert (await preview.bounding_box())["width"] > size["width"]
    await expect(preview).to_have_css("object-fit", "contain")
    assert await preview.evaluate("el => window.livePreview === el")
    assert not station.photos
    await page.locator("#capture").click()
    await expect(page.locator("#photos button")).to_have_count(1)
    await page.keyboard.press("Escape")
    await expect(expand).to_be_visible()
    await page.set_viewport_size({"width": 375, "height": 812})
    await expand.click()
    await expect(page.locator("#capture")).to_be_in_viewport()
    await expect(page.locator("#stop")).to_be_in_viewport()
    assert await page.evaluate("document.body.scrollWidth <= innerWidth")
    await page.locator("#source").select_option("")
    await expect(expand).to_be_disabled()
    assert await preview.get_attribute("src") is None
    await expect(page.locator(".viewer.expanded")).to_have_count(0)
    await expect(page.locator("#source")).to_be_focused()
    feed = {"source": "phone", "connected": False}
    monkeypatch.setattr(station.camera, "state", lambda: feed)
    await expand.click()
    await expect(page.locator("#resume")).to_be_visible()
    feed["connected"] = True
    await expect(preview).to_be_visible()
    await station.controller.engage()
    station.controller.grant()
    await expect(page.locator("#mode")).to_have_text("AI control active")
    await page.keyboard.press("Escape")
    await expect(page.locator("#grantEnded")).to_contain_text("Operator stop")
    await expect(page.get_by_role("button", name="Collapse camera view")).to_be_in_viewport()
    await page.get_by_role("link", name="Task Board").click()
    await expect(page.get_by_role("link", name="Task Board")).to_be_focused()
    await expect(page.locator(".viewer.expanded")).to_have_count(0)
    transport.assert_not_awaited()


@pytest.mark.parametrize("width", [1366, 768])
async def test_expanded_views_exclude_hidden_controls_and_restore_focus(studio, width):
    station, page, transport = studio
    await page.set_viewport_size({"width": width, "height": 900})
    await station.controller.engage()
    await page.locator("#source").select_option("webcam")
    await expect(page.locator("#capture")).to_be_enabled()
    shoulder = page.locator("#axis-shoulder_pan")
    stop = page.locator("#stop")
    await expect(shoulder).to_be_enabled()
    moves = []
    page.on(
        "request", lambda request: moves.append(request.url) if request.url.endswith("/api/move") else None
    )
    for selector, first in (("#expand", "#expand"), ("#expandCamera", "#source")):
        opener = page.locator(selector)
        await opener.click()
        await stop.focus()
        await page.keyboard.press("Tab")
        await expect(page.locator(first)).to_be_focused()
        await page.keyboard.press("Shift+Tab")
        await expect(stop).to_be_focused()
        await shoulder.evaluate("slider => { slider.scrollIntoView({block:'center'}); slider.focus(); }")
        await expect(stop).to_be_focused()
        await page.keyboard.press("ArrowRight")
        for _ in range(7):
            await page.keyboard.press("Tab")
            assert await page.evaluate(
                "!document.activeElement.closest('#control > :not(.workspace),.joints,.viewer:not(.expanded)')"
            )
        box = await shoulder.bounding_box()
        await page.mouse.click(box["x"] + box["width"] / 3, box["y"] + box["height"] / 2)
        await expect(page.locator(".viewer.expanded")).to_have_count(1)
        await page.keyboard.press("Escape")
        await expect(opener).to_be_focused()
    assert not moves
    async with page.expect_response("**/api/move") as step:
        await shoulder.press("ArrowRight")
    assert (await step.value).ok and len(moves) == 1
    await page.locator("#expand").click()
    station.controller._fault = "Motion locked"
    await expect(page.locator(".viewer.expanded")).to_have_count(0)
    await expect(stop).to_be_focused()
    transport.assert_not_awaited()


async def test_diagnostics_do_not_resize_the_workspace(studio):
    _, page, _ = studio
    await page.locator("#source").select_option("webcam")
    await expect(page.locator("#preview")).to_be_visible()
    views = page.locator("#arm, #preview, .joints")
    summary = page.locator("#telemetry summary")
    dimensions = "nodes => nodes.map(n => [n.offsetWidth, n.offsetHeight])"
    for width in (1366, 1024, 375):
        await page.set_viewport_size({"width": width, "height": 900})
        before = await views.evaluate_all(dimensions)
        await summary.click()
        await expect(page.locator("#sensors td:first-child")).to_have_count(6)
        assert await views.evaluate_all(dimensions) == before
        assert await page.evaluate("document.body.scrollWidth <= innerWidth")
        if width > 900:
            assert await page.locator("#telemetry .scroll").evaluate("e => e.scrollWidth <= e.clientWidth")
        else:
            table = page.locator("#telemetry .scroll")
            await table.evaluate("e => e.scrollLeft = e.scrollWidth")
            assert await table.evaluate(
                "e => e.scrollLeft > 0 && e.querySelector('td').getBoundingClientRect().left"
                " >= e.getBoundingClientRect().left - 1"
            )
        await summary.press("Space")
        assert await views.evaluate_all(dimensions) == before


async def test_release_confirmation_expires_on_state_change_or_dashboard_disconnect(studio):
    station, page, _ = studio
    await station.controller.engage()
    motors = page.locator("#motors")
    await expect(motors).to_have_text("Disconnect arm")
    await motors.click()
    await station.controller.stop("Operator stop")
    await page.locator("#modalActions .primary").click()
    await expect(page.locator("#toast")).to_contain_text("stale state revision")
    await motors.click()
    await expect(page.locator("#modal")).to_be_visible()
    await next(iter(station.dashboards)).close(code=1001)
    await expect(page.locator("#offline")).to_be_visible()
    await expect(page.locator("#recipient")).to_be_disabled()
    await expect(page.locator("#send")).to_be_disabled()
    await expect(page.locator("#modal")).to_be_hidden()
    assert station.controller.state()["engaged"]


async def test_inspector_local_discovery_preview_copy_and_errors(studio, monkeypatch):
    station, page, transport = studio
    station.tunnel.url = station.settings.owner_key = station.settings.organization_id = ""
    await station.controller.engage()
    await expect(page.locator("#mode")).to_have_text("Manual mode")
    await page.get_by_role("link", name="Server Inspector").click()
    picker, run = page.locator("#inspectorTool"), page.locator("#runTool")
    request, response = page.locator("#rpcRequest"), page.locator("#rpcResponse")
    await expect(picker).to_be_enabled()
    assert json.loads(await request.text_content())["method"] == "tools/list"
    tools = json.loads(await response.text_content())["result"]["tools"]
    assert await picker.locator("option").all_text_contents() == [tool["name"] for tool in tools]
    await picker.select_option("get_robot_state")
    await run.click()
    await expect(response).to_contain_text('"simulated": true')
    await picker.select_option("preview_joint_move")
    await expect(page.locator("#toolDescription")).to_contain_text("without moving")
    await page.locator("#inspectorArgs select").select_option("gripper")
    await expect(page.locator("#targetLabel")).to_contain_text("%")
    await page.locator("#inspectorArgs [name=target]").fill("68.5")
    async with page.expect_response("**/api/inspector") as result:
        await run.click()
    await expect(response).to_contain_text('"within_joint_limits": true')
    await expect(page.locator("#rpcMessage")).to_contain_text("Jaw axis changes 0°")
    exchange = await (await result.value).json()
    assert json.loads(await request.text_content()) == exchange["request"]
    assert json.loads(await response.text_content()) == exchange["response"]
    assert exchange["request"]["params"]["arguments"] == {
        "joint": "gripper",
        "target": 68.5,
        "state_revision": station.controller.state()["state_revision"],
    }
    await expect(page.locator("#rpcTiming")).to_contain_text("ms")
    await page.evaluate("navigator.clipboard.writeText = async text => { window.copied = text; }")
    for part in ("Request", "Response"):
        await page.locator("#copy" + part).click()
        assert json.loads(await page.evaluate("window.copied")) == exchange[part.lower()]
    await page.locator("#toolSchema summary").click()
    for width in (320, 390, 810, 1024, 1200):
        await page.set_viewport_size({"width": width, "height": 800})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.locator("#inspectorArgs [name=target]").fill(
        str(station.controller.state()["joints"]["gripper"]["position"])
    )
    await run.click()
    await expect(page.locator("#rpcStatus")).to_have_text("Rejected")
    await expect(page.locator("#rpcMessage")).to_contain_text("rounds to the current position")
    await picker.select_option("move_joint")
    await expect(run).to_be_disabled()
    await expect(page.locator("#toolHint")).to_contain_text("Run preview_joint_move")
    await picker.select_option("preview_joint_move")
    await page.locator("#inspectorArgs [name=target]").fill("68.5")
    monkeypatch.setattr(
        station.controller, "preview_joint_move", AsyncMock(side_effect=ValueError("Check limits"))
    )
    await run.click()
    await expect(page.locator("#rpcStatus")).to_have_text("Error")
    await expect(page.locator("#rpcMessage")).to_contain_text("Check limits")
    await expect(response).to_contain_text('"isError": true')
    transport.assert_not_awaited()


async def review_single(page):
    async with page.expect_response("**/api/inspector") as post:
        await page.locator("#runTool").click()
    plan = (await (await post.value).json())["response"]["result"]["structuredContent"]
    await expect(page.locator("#rpcResponse")).to_contain_text(plan["move_id"])
    await page.locator("#inspectorTool").select_option("move_joint")
    await page.locator("#runTool").click()
    return plan


async def test_inspector_confirms_a_single_move_and_stops_without_borrowing_an_ai_grant(studio):
    station, page, transport = studio
    arm = station.controller
    await page.get_by_role("link", name="Server Inspector").click()
    picker, run = page.locator("#inspectorTool"), page.locator("#runTool")
    await picker.select_option("move_joint")
    await expect(run).to_be_disabled()
    await arm.engage()
    await picker.select_option("preview_joint_move")
    await expect(page.locator("#mode")).to_have_text("Manual mode")
    target = page.locator("#inspectorArgs [name=target]")
    revision = page.locator("#inspectorArgs [name=state_revision]")
    await expect(revision).not_to_be_editable()
    await expect(page.locator("#inspectorForm [name=task_id]")).to_have_count(0)
    await target.fill("5")
    await page.locator("#inspectorArgs select").select_option("wrist_roll")
    await expect(target).to_have_value("")
    await target.fill("4")
    await review_single(page)
    await expect(page.locator("#modalBody")).to_contain_text("Simulation · Wrist roll")
    await expect(page.locator("#modalBody")).to_contain_text("to 4°")
    await arm.stop("Operator stop")
    await expect(page.locator("#toolHint")).to_contain_text("state changed")
    await page.get_by_role("button", name="Move once").click()
    await expect(page.locator("#toast")).to_contain_text("state changed")
    assert not arm.active_task_id and arm.state()["joints"]["wrist_roll"]["position"] != 4
    await picker.select_option("preview_joint_move")
    await review_single(page)
    async with page.expect_request("**/api/inspector") as post:
        await page.get_by_role("button", name="Move once").click()
    data = (await post.value).post_data_json
    assert data["confirmed"] and "task_id" not in data["params"]["arguments"]
    await expect(page.locator("#rpcResponse")).to_contain_text('"error_counts":')
    assert not arm.active_task_id
    assert arm.state()["joints"]["wrist_roll"]["position"] == pytest.approx(4, abs=0.1)
    task = arm.grant()
    await expect(page.locator("#toolHint")).to_contain_text("Revoke control")
    await expect(run).to_be_disabled()
    assert arm.active_task_id == task
    await picker.select_option("stop_motion")
    await run.click()
    await expect(page.locator("#rpcResponse")).to_contain_text('"mode": "manual"')
    assert not arm.active_task_id
    transport.assert_not_awaited()


async def test_inspector_detects_simulated_contact_only_when_requested(studio):
    station, page, _ = studio
    await station.controller.engage()
    await page.get_by_role("link", name="Server Inspector").click()
    await page.locator("#inspectorTool").select_option("preview_joint_move")
    await expect(page.locator("#runTool")).to_be_enabled()
    joint = page.locator("#inspectorArgs select")
    target = page.locator("#inspectorArgs [name=target]")
    detect = page.get_by_label("Detect contact", exact=True)
    await expect(detect).to_be_hidden()
    await joint.select_option("gripper")
    await expect(page.locator("#contactHint")).to_contain_text("virtual object")
    for value in ("0", "60"):
        await target.fill(value)
        await expect(detect).to_be_disabled()
    await target.fill("20")
    await detect.check()
    await joint.select_option("wrist_roll")
    await expect(detect).to_be_hidden()
    await joint.select_option("gripper")
    await target.fill("20")
    await detect.check()
    await target.fill("25")
    await expect(detect).not_to_be_checked()
    await detect.check()
    await page.set_viewport_size({"width": 320, "height": 800})
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    plan = await review_single(page)
    assert plan["contact_mode"] == "detect"
    await expect(page.locator("#modalBody")).to_contain_text("Detect contact is on")
    async with page.expect_request("**/api/inspector") as post:
        await page.get_by_role("button", name="Move once").click()
    assert (await post.value).post_data_json["params"]["arguments"] == {"move_id": plan["move_id"]}
    await expect(page.locator("#rpcStatus")).to_have_text("Contact")
    await expect(page.locator("#grantEnded")).to_be_hidden()
    await expect(page.locator("#rpcMessage")).to_contain_text("Contact detected")
    await expect(page.locator("#rpcMessage")).to_contain_text("retention are unconfirmed")
    await page.locator("#inspectorTool").select_option("get_joint_group")
    await page.locator("#runTool").click()
    await expect(page.locator("#rpcStatus")).to_have_text("Contact")
    await expect(page.locator("#rpcMessage")).to_contain_text("retention are unconfirmed")
    await expect(page.locator("#rpcResponse")).to_contain_text('"position_hold_verified": true')
    await page.locator("#inspectorTool").select_option("preview_joint_move")
    await target.fill("20")
    await expect(page.locator("#runTool")).to_be_disabled()
    await expect(page.locator("#toolHint")).to_contain_text("Further closing is locked")
    await page.get_by_role("link", name="Setup", exact=True).click()
    await page.locator("#gripFeedback summary").click()
    await expect(page.locator("#gripStatus")).to_have_text("Contact recorded")
    await expect(page.locator("#gripHistory")).to_contain_text("Contact detected")
    await expect(page.locator("#gripHistory")).to_contain_text("Peak current")
    await expect(page.locator("#calibrateGripper")).to_be_hidden()
    assert await page.locator("#gripFeedback").evaluate("e => e.scrollWidth <= e.clientWidth")
    await open_all_events(page)
    await expect(page.locator("#allEvents")).to_be_visible()
    await expect(page.locator("#events")).to_contain_text("Check object and retention")
    await expect(page.locator("#events .tag.contact")).to_have_text("Contact")
    await expect(
        page.locator("#events summary").filter(has_text="Check object and retention")
    ).not_to_contain_text("Unverified")

    # Reopen before another contact trial
    await page.get_by_role("link", name="Server Inspector").click()
    await target.fill("50")
    await expect(detect).not_to_be_checked()
    await review_single(page)
    await page.get_by_role("button", name="Move once").click()
    await expect(page.locator("#rpcStatus")).to_have_text("Success")
    await page.locator("#inspectorTool").select_option("preview_joint_move")
    await expect(page.locator("#contactHint")).to_contain_text("virtual object")
    await target.fill("25")
    await expect(detect).to_be_enabled()


def _show_physical_gripper(station, monkeypatch):
    state = station.state
    contact = {"ready": False, "protection_verified": True, "reason": "Empty jaws."}
    display = {"simulated": False, "gripper_contact": contact}
    monkeypatch.setattr(station, "state", lambda: {**state(), **display})
    return display


async def test_setup_checks_gripper_without_moving_and_keeps_pose_tasks_available(
    studio, verified_lab, monkeypatch
):
    station, page, _ = studio
    arm = station.controller
    await arm.engage()
    row = page.locator("#liveChecks .check").filter(has_text="Gripper contact")
    await expect(row.get_by_role("img", name="Ready")).to_be_visible()
    await expect(row.get_by_role("button")).to_have_count(0)

    display = _show_physical_gripper(station, monkeypatch)
    monkeypatch.setattr(station.camera, "state", lambda: {"source": "webcam", "connected": True})

    async def calibrate(state_revision):
        display["gripper_contact"].update(ready=True, min_position=10.12, max_position=89.88)

    monkeypatch.setattr(arm, "calibrate_gripper", AsyncMock(side_effect=calibrate))
    await expect(row.get_by_role("img", name="Pending")).to_be_visible()
    async with page.expect_response("**/api/verify") as verify:
        await page.locator("#verify").click()
    assert (await verify.value).ok
    await expect(page.locator("#verification")).to_have_text("Motion ready")
    await expect(page.locator("#send")).to_be_enabled()
    arm.calibrate_gripper.assert_not_awaited()

    await row.get_by_role("button", name="Calibrate contact", exact=True).click()
    await page.get_by_role("button", name="Start calibration").click()
    await expect(row.get_by_role("img", name="Ready")).to_be_visible()
    await expect(row).to_contain_text("10.12–89.88%")
    await expect(page.locator("#verification")).to_have_text("Ready")
    display["gripper_contact"]["contact_latched"] = True
    await expect(page.locator("#verification")).to_have_text("Contact recorded")
    await expect(row.get_by_role("img", name="Pending")).to_be_visible()
    await expect(row).to_contain_text("Further closing is locked")
    await expect(page.locator("#teamChecks")).not_to_contain_text("Coordinated moves")
    display["gripper_contact"]["contact_latched"] = False
    await expect(page.locator("#verification")).to_have_text("Ready")
    await expect(row.get_by_role("img", name="Ready")).to_be_visible()
    arm.calibrate_gripper.assert_awaited_once_with(arm.state()["state_revision"])
    await page.get_by_role("link", name="Setup", exact=True).click()
    await page.locator("#gripFeedback summary").click()
    badge = page.locator("#gripStatus")
    await expect(badge).to_have_text("Ready · 10.12–89.88%")
    assert await badge.evaluate("""el => {
        const range = document.createRange();
        range.selectNodeContents(el);
        return range.getClientRects().length === 1 && el.scrollWidth <= el.clientWidth;
    }""")
    await expect(page.locator("#calibrateGripper")).to_have_text("Recalibrate contact")


async def test_gripper_calibration_requires_confirmation_and_can_be_stopped(studio, monkeypatch):
    station, page, transport = studio
    station.settings = Settings()
    station.tunnel.url = ""
    arm = station.controller
    await arm.engage()
    revision = arm.state()["state_revision"]
    display = _show_physical_gripper(station, monkeypatch)
    finish = asyncio.Event()

    async def calibrate(state_revision):
        display.update(moving=True, gripper_calibration="Closing · Pass 1 of 2")
        await finish.wait()
        display.update(moving=False, gripper_calibration=None)

    monkeypatch.setattr(arm, "calibrate_gripper", AsyncMock(side_effect=calibrate))
    await page.get_by_role("link", name="Setup").click()
    await page.locator("#gripFeedback summary").click()
    start = page.locator("#calibrateGripper")
    await start.click()
    await expect(page.locator("#modalBody")).to_contain_text("90%")
    await expect(page.locator("#modalBody")).to_contain_text("10%")
    await page.get_by_role("button", name="Cancel").click()
    arm.calibrate_gripper.assert_not_awaited()
    await page.get_by_role("link", name="Setup").click()
    row = page.locator("#liveChecks .check").filter(has_text="Gripper contact")
    await row.get_by_role("button", name="Calibrate contact", exact=True).click()
    try:
        await page.get_by_role("button", name="Start calibration").click()
        await expect(row).to_contain_text("Pass 1 of 2")
        await expect(row.get_by_role("button", name="Stop calibration")).to_be_enabled()
        arm.calibrate_gripper.assert_awaited_once_with(revision)
        await expect(page.locator("#gripStatus")).to_contain_text("Pass 1 of 2")
        await expect(start).to_have_text("Stop calibration")
        async with page.expect_response("**/api/stop") as stop:
            await start.click()
        assert (await stop.value).ok
    finally:
        finish.set()
    await expect(start).to_be_enabled()
    await expect(page.locator("#gripStatus")).to_have_text("Not calibrated")
    transport.assert_not_awaited()


async def test_inspector_capture_requires_permission_to_upload_in_simulation(studio, monkeypatch):
    station, page, transport = studio
    station.organization_disconnected = True
    await page.locator("#source").select_option("webcam")
    await expect(page.locator("#capture")).to_be_enabled()
    await page.get_by_role("link", name="Server Inspector").click()
    await page.locator("#inspectorTool").select_option("capture_view")
    run = page.locator("#runTool")
    await expect(run).to_be_disabled()
    await expect(page.locator("#toolHint")).to_contain_text("Connect a Prompt Functions organization")
    station.organization_disconnected = False
    await run.click()
    await page.get_by_role("button", name="Cancel").click()
    await run.click()
    await expect(page.locator("#modalBody")).to_contain_text("computer camera")
    with monkeypatch.context() as patch:
        patch.setattr(station.camera, "state", lambda: {"source": "phone", "connected": True})
        await expect(page.locator("#cameraStatus")).to_have_text("Phone camera live")
        await page.get_by_role("button", name="Capture and upload").click()
        await expect(page.locator("#toast")).to_contain_text("Setup or arm state changed")
    await expect(page.locator("#cameraStatus")).to_have_text("Computer camera live")
    transport.assert_not_awaited()
    transport.side_effect = None
    transport.return_value = {"attachment_key": "fresh.jpg"}
    await run.click()
    async with page.expect_request("**/api/inspector") as post:
        await page.get_by_role("button", name="Capture and upload").click()
    data = (await post.value).post_data_json
    assert data["confirmed"] and data["organization_id"] == station.settings.organization_id
    assert data["camera_source"] == "webcam"
    await expect(page.locator("#rpcResponse")).to_contain_text("fresh.jpg")
    transport.assert_awaited_once()
    assert transport.await_args.args[0] == "attachment"


async def test_playbook_decision_diagrams_and_expanded_view(studio, team):
    _, page, transport = studio
    for name, filename in PLAYBOOKS.items():
        if filename not in ("geometry.md", "image_measurements.md"):
            team["playbooks"].append({"name": name, "playbook_id": filename, "content_version": 1})

    async def read(resource, **params):
        if resource == "message":
            return {"result": []}
        assert resource == "playbook"
        book = next(b for b in team["playbooks"] if b["playbook_id"] == params["playbook_id"])
        content = (Path(__file__).parents[1] / "playbooks" / book["playbook_id"]).read_text(encoding="utf-8")
        return {**book, "organization_id": "test", "content": content}

    transport.side_effect = read
    await page.get_by_role("link", name="AI Organization").click()
    diagram = page.locator("#reader .diagram")
    for book in team["playbooks"]:
        await page.locator(f'#books [data-id="{book["playbook_id"]}"]').click()
        await expect(page.locator("#reader > h2")).to_have_text(book["name"])
        image = diagram.locator("img")
        await expect(image).to_be_visible()
        assert await image.evaluate("img => img.naturalWidth > 0 && img.naturalHeight > 0")
        await diagram.get_by_role("button", name="Source").click()
        await expect(image).to_be_hidden()
        await expect(diagram.locator("pre")).to_contain_text("flowchart TD")
        await diagram.get_by_role("button", name="Diagram", exact=True).click()
        await expect(diagram.locator("pre")).to_be_hidden()

    expand = diagram.get_by_role("button", name="Expand diagram")
    await expand.click()
    modal = page.get_by_role("dialog")
    await expect(modal.locator("img")).to_have_attribute("src", await image.get_attribute("src"))
    await expect(page.locator("#stop")).to_be_enabled()
    fit = modal.get_by_role("button", name="Fit")
    if await fit.is_enabled():
        await fit.click()
    await expect(modal.locator("output")).to_have_text("100%")
    preview = modal.locator("img")
    width = await preview.evaluate("img => img.width")
    await modal.get_by_role("button", name="Zoom in").click()
    assert await preview.evaluate("img => img.width") > width
    await modal.get_by_role("button", name="Zoom out").click()
    await expect(modal.get_by_role("button", name="Zoom out")).to_be_disabled()
    await page.keyboard.press("Escape")
    await expect(expand).to_be_focused()
    await page.set_viewport_size({"width": 375, "height": 812})
    await expand.click()
    assert await preview.evaluate("img => img.width <= img.parentElement.clientWidth")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")


async def test_invalid_mermaid_keeps_source_and_untrusted_content_inert(studio, team):
    _, page, transport = studio
    team["employees"][0]["role"] = (
        "```mermaid\nflowchart TD\n A[broken\n```\n\n"
        "```mermaid\nflowchart TD\n"
        ' A["<img src=/images/preview>"] --> B[Review]\n click B "https://example.invalid"\n```\n\n'
        "```python\nprint(1)\n```"
    )
    transport.side_effect = None
    transport.return_value = {"result": []}
    await page.get_by_role("link", name="AI Organization").click()
    await page.locator("#reader .role summary").click()
    role = page.locator("#reader .role")
    await expect(role.get_by_text("Diagram unavailable.", exact=False)).to_be_visible()
    await expect(role.locator("pre:visible")).to_have_text(["flowchart TD A[broken", "print(1)"])
    await expect(role.locator(".diagram img")).to_have_attribute("src", re.compile(r"^data:image/svg\+xml"))
    await expect(role.locator("a, script, iframe, img:not([src^='data:'])")).to_have_count(0)


async def test_playbook_markdown_is_readable_and_inert(studio, monkeypatch):
    station, page, transport = studio
    book = {"name": "Task coordination", "playbook_id": "ops", "content_version": 4}
    team = {
        "manager_id": "manager",
        "model_providers": [],
        "employees": [],
        "playbooks": [book],
        "missing_playbooks": [],
        "missing_roles": list(SPECIALTIES),
        "duplicate_roles": [],
        "unassigned_robot": [],
        "policy_issues": [],
    }
    monkeypatch.setattr(station, "verify", AsyncMock(return_value=team))
    transport.side_effect = None
    transport.return_value = {
        **book,
        "organization_id": "test",
        "content": (
            "## Check the arm\n\n1. **Read** `get_robot_state`.\n\n"
            "| Joint | Role |\n| --- | --- |\n| `a_joint_with_a_very_long_identifier_to_test_overflow` | Rotate |\n\n"
            "[Guide](https://example.org/guide) [local](/api/activity) [unsafe](javascript:alert(1))\n\n"
            '<img src="/images/preview" onerror="alert(1)"> ![remote](https://example.org/image.png)'
        ),
    }
    await page.locator('nav a[href="#organization"]').click()
    await page.locator("#books button").click()
    body = page.locator("#reader .playbook")
    await expect(page.locator("#reader select[aria-label=Version]")).to_have_value("4")
    await expect(body.get_by_role("heading", name="Check the arm")).to_be_visible()
    await expect(body.locator("ol li strong")).to_have_text("Read")
    await expect(body.locator("li code")).to_have_text("get_robot_state")
    await expect(body.get_by_role("cell", name="Rotate")).to_be_visible()
    await expect(body.locator("img,script,iframe")).to_have_count(0)
    await expect(body).to_contain_text("remote")
    await expect(body.locator("a")).to_have_count(1)
    await expect(body.locator("a")).to_have_attribute("href", "https://example.org/guide")
    await expect(body.locator("a")).to_have_attribute("rel", "noopener noreferrer")
    await page.set_viewport_size({"width": 375, "height": 812})
    assert await body.locator(".scroll").evaluate("el => el.scrollWidth > el.clientWidth")
    assert await page.evaluate("document.body.scrollWidth <= innerWidth")


@pytest_asyncio.fixture
async def team(studio, monkeypatch):
    station, _, _ = studio
    manager = {
        "employee_id": "manager",
        "name": "Sam Chen",
        "title": "General Manager",
        "role": "Coordinate the three specialists.",
        "role_version": 1,
        "role_aligned": True,
        "tools": [ROBOT_LABEL],
        "functions": [],
        "robot": "ready",
    }
    roster = {
        "name": "Robotics lab",
        "manager_id": "manager",
        "model_providers": [],
        "employees": [manager],
        "playbooks": [],
        "missing_playbooks": [],
        "missing_roles": list(SPECIALTIES),
        "duplicate_roles": [],
        "unassigned_robot": [],
        "policy_issues": [],
        "ready": False,
    }

    def verified():
        station.team = roster
        return roster

    monkeypatch.setattr(station, "verify", AsyncMock(return_value=roster, side_effect=verified))
    return roster


@pytest.mark.parametrize(("resource", "field"), [("employee", "role"), ("playbook", "content")])
async def test_read_and_compare_versions(studio, team, resource, field):
    station, page, transport = studio
    versions = {
        1: "## Vision\n\n**Ask** for a frame.",
        2: "## Vision\n\n**Use** the last frame.",
        3: f"## Vision\n\n**Capture** a fresh frame.\n<img src=x> {station.settings.owner_key} " + "x" * 120,
    }
    for version in versions:
        versions[version] += "\n\n```mermaid\nflowchart LR\n  A --> B\n```"
    team["employees"][0].update(role=versions[3], role_version=3)
    team["playbooks"].append({"playbook_id": "guide", "name": "Vision", "content_version": 3})
    reads = []

    async def history(path, **params):
        if path == "message":
            return {"result": []}
        assert path == resource
        assert params[path + "_id"] == ("manager" if path == "employee" else "guide")
        version = params.get(field + "_version", 3)
        reads.append(version)
        return {
            **params,
            "organization_id": "test",
            "name": "Vision",
            field: versions[version],
            field + "_version": version,
        }

    transport.side_effect = history
    await page.get_by_role("link", name="AI Organization").click()
    await page.locator("#reader .role summary" if field == "role" else "#books button").click()
    viewer = page.locator("#reader .history")
    target = viewer.get_by_label("Version", exact=True)
    base = viewer.get_by_label("Compare from version", exact=True)
    await expect(target).to_have_value("3")
    await expect(target.locator("option")).to_have_count(3)
    await expect(viewer.locator(".markdown strong")).to_have_text("Capture")
    await expect(viewer.locator(".diagram img")).to_be_visible()
    assert reads == ([] if field == "role" else [3])
    reads.clear()

    await viewer.get_by_role("button", name="Compare", exact=True).click()
    await expect(base).to_have_value("2")
    diff = viewer.locator(".diff")
    await expect(diff.locator(".deletion mark")).to_have_text(["Use", "the last"])
    await expect(diff.locator(".addition mark")).to_have_text(["Capture", "a fresh"])
    await expect(diff.locator(".deletion div")).to_have_text("**Use** the last frame.")
    await expect(diff.locator(".addition div").first).to_have_text("**Capture** a fresh frame.")
    await expect(diff.locator(".addition")).to_have_count(2)
    await expect(diff).to_contain_text("Capture")
    await expect(diff).to_contain_text("<img src=x> [private]")
    await expect(diff.locator("img,script")).to_have_count(0)
    await expect(viewer).to_contain_text("+2")
    await expect(viewer).to_contain_text("−1")
    assert sorted(reads) == [2, 3]
    await page.set_viewport_size({"width": 375, "height": 812})
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    await base.select_option("1")
    await expect(diff.locator(".deletion mark")).to_have_text(["Ask", "for"])
    await expect(diff.locator(".addition mark")).to_have_text(["Capture", "fresh"])
    await expect(target).to_have_value("3")
    await viewer.get_by_role("button", name="Read", exact=True).click()
    await target.select_option("2")
    await expect(viewer.locator(".markdown strong")).to_have_text("Use")
    await expect(viewer.locator(".diagram img")).to_be_visible()
    await expect(diff).to_be_hidden()
    await expect(base).to_be_hidden()


async def test_retry_history_read_and_switch_away_during_another_read(studio, team):
    _, page, transport = studio
    team["employees"][0]["role_version"] = 3
    book = {"playbook_id": "guide", "name": "Coordination", "content_version": 1}
    team["playbooks"].append(book)
    attempts = []
    started, finish = asyncio.Event(), asyncio.Event()

    async def history(resource, **params):
        if resource == "message":
            return {"result": []}
        if resource == "playbook":
            return {**book, "organization_id": "test", "content": "Delegate to the team."}
        version = params["role_version"]
        attempts.append(version)
        if len(attempts) == 1:
            raise RuntimeError("History unavailable")
        if version == 1:
            started.set()
            await finish.wait()
        return {**params, "organization_id": "test", "role": f"Manager instructions {version}"}

    transport.side_effect = history
    await page.get_by_role("link", name="AI Organization").click()
    reader = page.locator("#reader")
    await reader.locator(".role summary").click()
    picker = reader.get_by_label("Version", exact=True)
    await picker.select_option("2")
    await reader.locator(".history").get_by_role("button", name="Try again").click()
    await expect(reader.locator(".markdown")).to_contain_text("Manager instructions 2")
    assert attempts == [2, 2]
    async with page.expect_response("**/api/role?*version=1") as delayed:
        try:
            await picker.select_option("1")
            await asyncio.wait_for(started.wait(), 4)
            await page.locator("#books button").click()
            await expect(reader.locator(".playbook")).to_contain_text("Delegate to the team.")
        finally:
            finish.set()
    await (await delayed.value).finished()
    await expect(reader.locator(".playbook")).to_contain_text("Delegate to the team.")
    await expect(reader).not_to_contain_text("Manager instructions")
    await expect(picker).to_have_count(0)
    await expect(reader.get_by_role("button", name="Compare", exact=True)).to_have_count(0)


async def test_playbook_retry_ignores_an_older_reply_for_same_book(studio, team):
    _, page, transport = studio
    book = {"playbook_id": "guide", "name": "Coordination", "content_version": 1}
    team["playbooks"].append(book)
    started, finish = asyncio.Event(), asyncio.Event()
    # Disable Chrome's identical GET coalescing so responses can arrive out of order
    await page.route("**/api/playbook?*", lambda route: route.continue_())
    attempts = iter(("Superseded", "Unavailable", "Latest"))

    async def history(resource, **params):
        if resource == "message":
            return {"result": []}
        content = next(attempts)
        if content == "Superseded":
            started.set()
            await finish.wait()
        if content == "Unavailable":
            raise RuntimeError(content)
        return {**book, "organization_id": "test", "content": content}

    transport.side_effect = history
    await page.get_by_role("link", name="AI Organization").click()
    reader = page.locator("#reader")
    playbook = page.locator("#books button")
    try:
        await playbook.click()
        await asyncio.wait_for(started.wait(), 4)
        await playbook.click()
        await expect(reader).to_contain_text("Unavailable")
        await reader.get_by_role("button", name="Try again").click()
        await expect(reader).to_contain_text("Latest")
        async with page.expect_response("**/api/playbook?*") as delayed:
            finish.set()
        await (await delayed.value).finished()
        await expect(reader).to_contain_text("Latest")
    finally:
        finish.set()


async def test_robot_access_waits_for_unique_specialists(studio, team):
    station, page, transport = studio
    await page.get_by_role("link", name="Setup").click()
    key = page.get_by_label("User API key")
    await expect(key).to_have_attribute("placeholder", "••••••••")
    await expect(key).to_have_value("")
    await expect(page.locator("#orgHint")).to_contain_text("Using your saved key")
    verify = page.locator("#verify")
    access = page.locator("#teamChecks .check").filter(has_text="Specialist roles and tools")
    await verify.click()
    await expect(access).to_contain_text("Missing · Manipulation")
    await expect(access.locator("[data-icon=wait]")).to_be_visible()
    await expect(access.get_by_role("button", name="Ask manager to staff")).to_be_enabled()

    for role in ("manipulation", "perception"):
        team["employees"].append({**team["employees"][0], "employee_id": role, "specialty": role})
    team["missing_roles"] = ["learning"]
    await verify.click()
    await expect(access.get_by_text("Missing · Learning", exact=True)).to_be_visible()
    team["duplicate_roles"] = ["perception"]
    await verify.click()
    await expect(access).to_contain_text("Missing · Learning")
    await expect(access).to_contain_text("Duplicates · Perception")
    await expect(access.get_by_role("button")).to_have_count(1)
    team["employees"].append(
        {**team["employees"][0], "employee_id": "learning", "specialty": "learning", "tools": []}
    )
    team["employees"].append({**team["employees"][-1], "employee_id": "other"})
    team["missing_roles"] = []
    team["duplicate_roles"] = ["learning"]
    await verify.click()
    await expect(access).to_contain_text("Duplicates · Learning")
    await expect(access.get_by_role("button", name="Ask manager to staff")).to_be_enabled()
    await expect(access.locator(".on")).to_have_count(0)

    team["duplicate_roles"] = []
    team["employees"].pop()
    team["employees"][1]["robot"] = "missing"
    team["missing_playbooks"] = list(PLAYBOOKS)
    await verify.click()
    await expect(access.get_by_role("button", name="Connect specialist tools")).to_be_enabled()
    await expect(access).to_contain_text("Robot MCP missing · Manipulation")
    team["missing_playbooks"] = []
    team["employees"][1]["robot"] = "stale"
    await verify.click()
    await expect(access.get_by_role("button", name="Reconnect organization")).to_be_enabled()
    await expect(access).to_contain_text("Review robot access · Manipulation")
    await access.get_by_role("button").click()
    station.tunnel.url = "https://new-endpoint.trycloudflare.com"
    await expect(page.locator("#liveChecks")).to_contain_text(station.tunnel.url)
    await page.locator("#modalActions .primary").click()
    await expect(page.locator("#toast")).to_contain_text("Setup changed")
    transport.assert_not_awaited()
    team["employees"][1]["robot"] = "ready"
    team["ready"] = True
    await verify.click()
    await expect(access.locator(".on")).to_be_visible()
    await expect(access.locator("p")).to_have_text("Three specialists assigned with the required tools.")
    await expect(page.locator("#teamChecks")).to_contain_text("Tools connected")
    await expect(page.locator("#verification")).to_have_text("Needs attention")


async def test_inbox_markdown_files_and_older_messages(studio, team):
    _, page, transport = studio
    record = {
        "message_id": "first",
        "created_timestamp": 1797188400,
        "updated_timestamp": 1797188470,
        "message_status": "done",
        "text": "Check **workspace clearance** against [the guide](https://example.org/guide).\n\n"
        "1. Inspect the left camera.\n2. Confirm the gripper is clear.",
        "attachments": [
            {"name": "Left camera", "key": "left.jpg", "context": {"direction": "left"}},
            {"name": "Calibration guide", "key": "guide.pdf"},
        ],
        "response": "### Workspace check\n\nThe gripper is **clear**. No movement requested.\n\n"
        "| Joint | Reading |\n| --- | --- |\n| `wrist_roll` | 4° |",
    }
    older = {
        **record,
        "message_id": "older",
        "message_status": "failed",
        "attachments": [{"key": "old.png"}],
        "text": "<img src='/images/preview'> ![empty](https://example.org/image) [local](/api/activity)",
        "response": "![external](https://example.org/img) <script>bad()</script>\n\n" + "q" * 150,
        "failure_reason": "Camera disconnected",
    }

    async def inbox(resource, **params):
        assert resource == "message" and params["employee_id"] == team["manager_id"]
        if params.get("pagination_token") == "next":
            return {"result": [older]}
        return {"result": [record], "pagination_token": "next"}

    transport.side_effect = inbox
    await page.evaluate("navigator.clipboard.writeText = async value => { window.copied = value; }")
    await page.get_by_role("link", name="AI Organization").click()
    profile = page.locator("#reader .role")
    await expect(profile.locator("summary")).to_contain_text("Version 1")
    await profile.get_by_text("View role").click()
    await expect(profile.locator(".markdown")).to_contain_text("Coordinate the three specialists.")
    await profile.get_by_text("Hide role").click()
    await expect(profile.locator(".markdown")).to_be_hidden()
    first = page.locator("#reader .inbox .message").first
    await expect(first.locator("summary .file-count")).to_have_text("2")
    await expect(first.locator(".incoming")).to_be_hidden()
    await first.locator("summary").press("Enter")
    await expect(first.locator(".incoming .markdown strong")).to_have_text("workspace clearance")
    await expect(first.get_by_role("link")).to_have_attribute("rel", "noopener noreferrer")
    await expect(first.locator("ol li")).to_have_count(2)
    await expect(first.get_by_role("heading", name="Workspace check")).to_be_visible()
    await expect(first.locator(".reply td code")).to_have_text("wrist_roll")
    await expect(first.locator(".attachment")).to_have_count(2)
    await first.get_by_role("button", name=re.compile("Left camera")).press("Enter")
    await page.get_by_text("Attachment context").click()
    await expect(page.locator("#modalBody pre")).to_contain_text("left")
    await page.get_by_role("button", name="Copy key").click()
    assert await page.evaluate("window.copied") == "left.jpg"
    await page.keyboard.press("Escape")
    await first.get_by_role("button", name=re.compile("Calibration guide")).click()
    await expect(page.locator(".file-key code")).to_have_text("guide.pdf")
    await page.keyboard.press("Escape")

    pager = page.locator("#reader .inbox-pages")
    newer = pager.get_by_role("button", name="Newer messages")
    oldest = pager.get_by_role("button", name="Older messages")
    await expect(newer).to_be_disabled()
    await oldest.click()
    await expect(pager).to_contain_text("Page 2")
    await expect(page.locator("#reader .inbox .message")).to_have_count(1)
    await expect(page.locator(".message-failure")).to_be_hidden()
    await page.locator("#reader .message").last.locator("summary").click()
    await expect(page.locator(".message-failure")).to_be_visible()
    await expect(page.locator(".message-failure")).to_have_text("Camera disconnected")
    await first.locator("summary").click()
    await expect(first.locator(".reply")).to_be_hidden()
    await expect(page.locator(".inbox .message").last.locator("img, script, a")).to_have_count(0)
    await expect(page.locator(".inbox .message").last.locator(".attachment")).to_contain_text("Attachment 1")
    await expect(oldest).to_be_disabled()
    await newer.click()
    await expect(pager).to_contain_text("Page 1")
    await expect(first.locator(".reply")).to_be_visible()
    for width in (375, 320):
        await page.set_viewport_size({"width": width, "height": 812})
        assert await page.evaluate("document.body.scrollWidth <= innerWidth")

    transport.side_effect = RuntimeError("Inbox unavailable")
    await expect(page.locator("#reader .inbox-bar button")).to_be_hidden()
    await advance_dashboard_clock(page, 6000)
    await expect(page.locator(".inbox .warning")).to_have_text("Inbox unavailable")
    transport.side_effect = None
    transport.return_value = {
        "result": [
            {
                "message_id": "new",
                "created_timestamp": 1797188500,
                "message_status": "delivered",
                "text": "Checking **readings**.",
            }
        ]
    }
    await page.locator("#reader .inbox-bar button").click()
    await expect(first.locator("summary")).to_contain_text("Checking readings.")
    await first.locator("summary").click()
    await expect(first.locator(".markdown strong")).to_have_text("readings")
    await expect(first.locator(".tag")).to_have_text("Delivered")
    await expect(first.locator(".attachments, .reply")).to_have_count(0)
    await expect(pager).to_be_hidden()


@pytest_asyncio.fixture
async def verified_lab(studio):
    station, page, transport = studio
    sent = []
    uploaded = []
    employees = {"manager": "General Manager", **SPECIALTIES}
    robot = {
        "type": "mcp",
        "server_label": ROBOT_LABEL,
        "server_url": station.tunnel.endpoint,
    }

    async def service(resource, body=None, **params):
        if resource == "organization":
            return {"manager_employee_id": "manager", "organization_id": "test", "name": "Robotics lab"}
        if resource == "employee":
            if "employee_id" not in params:
                return {"result": [{"employee_id": i} for i in employees]}
            name = params["employee_id"]
            tools = [{"type": "code_interpreter"}] if name in ("manipulation", "perception") else []
            if ROLE_TOOLS[name]:
                tools.append(
                    {
                        **robot,
                        "authorization": robot_token(station.settings.robot_key, name),
                        "allowed_tools": list(ROLE_TOOLS[name]),
                    }
                )
            return {
                "employee_id": name,
                "name": name,
                "title": employees[name],
                "organization_id": "test",
                "employee_tools": tools,
                "role_version": 1,
                "role": role_text(name),
            }
        if resource == "playbook":
            books = [
                {"name": name, "playbook_id": str(i), "content_version": 2}
                for i, name in enumerate(PLAYBOOKS)
            ]
            if "playbook_id" in params:
                book = books[int(params["playbook_id"])]
                path = Path(__file__).parents[1] / "playbooks" / PLAYBOOKS[book["name"]]
                return {**book, "organization_id": "test", "content": path.read_text(encoding="utf-8")}
            return {"result": books}
        if resource == "attachment":
            assert body["extension"] == "jpg" and body["content_base64"].startswith("/9j/")
            uploaded.append(body)
            return {"attachment_key": "capture.jpg"}
        assert resource == "message"
        if body:
            sent.append(body)
        if not sent:
            return {"result": []}
        reply = {
            "message_id": "one",
            "employee_id": "manager",
            "message_status": "done",
            "text": sent[-1]["text"],
            "created_timestamp": 1234567890,
            "response": "**Inspection complete**",
            "attachments": [{"key": "capture.jpg"}],
        }
        if body:
            return {**reply, "message_status": "sent", "response": ""}
        return reply if "message_id" in params else {"result": [reply]}

    transport.side_effect = service
    await page.locator('nav a[href="#setup"]').click()
    await page.locator("#verify").click()
    access = page.locator("#teamChecks .check").filter(has_text="Specialist roles and tools")
    await access.get_by_role("img", name="Ready").wait_for()
    return sent, uploaded


async def advance_dashboard_clock(page, milliseconds):
    await page.evaluate(
        "ms => { const now = performance.now() + ms; performance.now = () => now; }", milliseconds
    )


async def poll_inbox(page):
    await page.locator("#controlInbox").scroll_into_view_if_needed()
    await advance_dashboard_clock(page, 6000)


async def test_credits_refresh_every_30_seconds_while_connected(studio, verified_lab):
    station, page, _ = studio
    balance = page.locator("#balance")
    await expect(balance).to_contain_text("credits left")
    await page.evaluate("() => { window.testTime = 0; performance.now = () => window.testTime; }")
    await expect(page.locator("#refreshCredits")).to_be_hidden()
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    async with page.expect_response("**/api/credits"):
        await page.get_by_role("link", name="Setup").click()
    await page.locator('nav a[href="#control"]').click()
    reads = Organization.credits.await_count
    Organization.credits.return_value = 742
    await page.evaluate("window.testTime = 29999")
    station.log("manual", "Joint check", "success", {"joint": "gripper"})
    await open_all_events(page)
    await expect(page.locator("#events")).to_contain_text("Joint check")
    assert Organization.credits.await_count == reads
    await page.locator('nav a[href="#control"]').click()
    await page.evaluate("window.testTime = 30000")
    await expect(page.locator("#messageCost")).to_contain_text("742 credits left")
    await expect(balance).to_have_text("742 credits left")
    Organization.credits.return_value = 1
    await page.evaluate("window.testTime = 60000")
    await expect(page.locator("#messageCost")).to_contain_text("1 credit left")
    station.organization_disconnected = True
    await expect(page.locator(".chat")).to_be_hidden()
    await page.evaluate("window.testTime = 90000")
    await station.controller.engage()
    await expect(page.locator("#mode")).to_have_text("Manual mode")
    assert Organization.credits.await_count == reads + 2


async def test_credits_do_not_block_verification_or_local_controls(studio, verified_lab):
    _, page, _ = studio
    balance = page.locator("#balance")
    refresh = page.locator("#refreshCredits")
    await expect(balance).to_have_text(re.compile("1,?000 credits left"))
    await expect(page.locator("#messageCost")).to_contain_text("credits left")
    Organization.credits.side_effect = [RuntimeError("Unavailable"), 0, -3, 1]
    await advance_dashboard_clock(page, 31_000)
    await expect(balance).to_have_text("Balance unavailable")
    await expect(page.locator("#manageKeys")).to_be_enabled()
    await expect(page.locator("#verify")).to_be_enabled()
    await page.locator("#connect").click()
    await expect(page.locator("#mode")).to_have_text("Manual mode")
    await refresh.click()
    await expect(balance).to_have_text("0 credits left")
    await expect(page.locator("#billingHint")).to_contain_text("Add an OpenAI or Anthropic key")
    await expect(page.locator("#messageCost")).to_contain_text("Add a provider key in Setup")
    await advance_dashboard_clock(page, 31_000)
    await expect(balance).to_have_text("-3 credits")
    await expect(balance).to_have_class("warning")
    await advance_dashboard_clock(page, 31_000)
    await expect(balance).to_have_text("1 credit left")
    await expect(balance).not_to_have_class("warning")
    await expect(page.locator("#billingHint")).to_contain_text("track usage and costs")


async def test_slow_balance_lookup_does_not_block_key_setup_or_follow_a_new_connection(studio, verified_lab):
    station, page, _ = studio
    finish = asyncio.Event()

    async def previous_balance(route):
        await finish.wait()
        await route.fulfill(json={"credits": 12})

    await expect(page.locator("#balance")).to_contain_text("credits left")
    await page.route("**/api/credits", previous_balance, times=1)
    try:
        async with page.expect_request("**/api/credits"):
            await advance_dashboard_clock(page, 31_000)
        await expect(page.locator("#refreshCredits")).to_be_hidden()
        await page.locator("#manageKeys").click()
        await expect(page.get_by_label("OpenAI API key")).to_be_editable()
        Organization.credits.return_value = 460
        station.settings.organization_id = "another"
        station.team = None
        station.organization_name = "Another lab"
        await expect(page.locator("#modal")).to_be_hidden()
        await expect(page.locator("#balance")).to_have_text("460 credits left")
        async with page.expect_response("**/api/credits"):
            finish.set()
    finally:
        finish.set()
    await expect(page.locator("#balance")).to_have_text("460 credits left")
    await expect(page.locator("#refreshCredits")).to_be_hidden()


async def test_provider_billing_hides_account_balance_and_retry(studio, verified_lab):
    _, page, transport = studio
    service = transport.side_effect

    async def provider(resource, body=None, **params):
        record = await service(resource, body, **params)
        if resource == "organization":
            record["has_anthropic_key"] = True
        return record

    transport.side_effect = provider
    Organization.credits.return_value = 0
    await page.locator("#verify").click()
    await expect(page.locator("#billingHint")).to_have_text("Provider billing · Anthropic")
    await expect(page.locator("#balance")).to_be_hidden()
    await expect(page.locator("#messageCost")).to_contain_text("provider key")
    Organization.credits.side_effect = RuntimeError("Unavailable")
    await advance_dashboard_clock(page, 31_000)
    await expect(page.locator("#balance")).to_have_text("Balance unavailable")
    await expect(page.locator("#balance")).to_be_hidden()
    await expect(page.locator("#refreshCredits")).to_be_hidden()
    await expect(page.locator("#manageKeys")).to_be_enabled()


async def test_manage_provider_keys_after_trying_credits(studio, verified_lab):
    station, page, transport = studio
    service = transport.side_effect
    saved = {}
    writes = []

    async def provider(resource, body=None, **params):
        if resource != "organization":
            return await service(resource, body, **params)
        if body:
            writes.append(body)
            saved.update(body)
        return {
            "organization_id": "test",
            "manager_employee_id": "manager",
            "name": "Robotics lab",
            "has_openai_key": bool(saved.get("openai_key")),
            "has_anthropic_key": bool(saved.get("anthropic_key")),
        }

    transport.side_effect = provider
    manage = page.get_by_role("button", name="Manage provider keys")
    save = page.get_by_role("button", name="Save changes")
    openai = page.get_by_label("OpenAI API key")
    anthropic = page.get_by_label("Anthropic API key")
    balance = page.locator("#balance")
    await expect(balance).to_have_text(re.compile("1,?000 credits"))
    await manage.click()
    editor = page.get_by_role("dialog", name="Bring your own key (BYOK)")
    await expect(editor).to_contain_text("Robotics lab")
    await expect(page.locator(".billing-preview")).to_contain_text("credits left")
    await expect(save).to_be_disabled()
    await expect(openai).to_have_attribute("type", "password")
    await expect(anthropic).to_have_attribute("type", "password")
    await openai.fill("discarded")
    await page.get_by_role("button", name="Cancel").click()
    await manage.click()
    await expect(openai).to_have_value("")
    assert not writes
    await openai.fill(" test-openai ")
    await anthropic.fill("test-claude")
    await expect(page.locator(".billing-preview")).to_contain_text("OpenAI + Anthropic")
    await save.click()
    await expect(page.locator("#billingHint")).to_contain_text("Provider billing · OpenAI + Anthropic")
    await expect(balance).to_be_hidden()
    await expect(page.locator("#messageCost")).to_contain_text("provider key")
    await manage.click()
    await expect(anthropic).to_have_value("")
    await expect(anthropic).to_have_attribute("placeholder", re.compile("Saved"))
    await openai.fill("replacement")
    await save.click()
    await expect(page.locator("#modal")).to_be_hidden()
    await manage.click()
    await page.get_by_label("Remove OpenAI key").check()
    await expect(openai).to_be_disabled()
    await expect(page.locator(".billing-preview strong")).to_have_text("Provider billing · Anthropic")
    await page.get_by_label("Remove Anthropic key").check()
    await expect(page.locator(".billing-preview strong")).to_have_text(
        re.compile("Prompt Functions · 1,?000 credits left")
    )
    await save.click()
    await expect(balance).to_be_visible()
    await expect(balance).to_have_text(re.compile("1,?000 credits"))
    await expect(page.locator("#messageCost")).to_contain_text("use credits")
    assert writes == [
        {"organization_id": "test", "openai_key": "test-openai", "anthropic_key": "test-claude"},
        {"organization_id": "test", "openai_key": "replacement"},
        {"organization_id": "test", "openai_key": "", "anthropic_key": ""},
    ]
    for key in ("test-openai", "test-claude", "replacement"):
        assert key not in str((station.events, station.state()))
        assert not settings.CONFIG_FILE.exists() or key not in settings.CONFIG_FILE.read_text()


async def test_failed_provider_save_keeps_current_billing_and_clears_draft_on_close(studio, verified_lab):
    station, page, transport = studio
    transport.side_effect = RuntimeError("Could not confirm the provider changes")
    await page.set_viewport_size({"width": 850, "height": 750})
    await page.locator("#manageKeys").click()
    editor = page.locator("#providerEditor")
    key = page.get_by_label("OpenAI API key")
    await key.fill("unsaved-input")
    await key.press("Enter")
    await expect(editor.get_by_role("alert")).to_contain_text("Could not confirm")
    assert await editor.evaluate("e => e.scrollWidth <= e.clientWidth")
    await page.locator("#dismiss").click()
    await expect(key).to_have_value("")
    await expect(page.locator("#balance")).to_have_text(re.compile("1,?000 credits"))
    assert "unsaved-input" not in str(station.events)


async def test_staffing_requests_a_manager_reply_before_rechecking(studio, verified_lab):
    _, page, transport = studio
    sent, _ = verified_lab
    service = transport.side_effect

    async def staffing(resource, body=None, **params):
        record = await service(resource, body, **params)
        if resource == "employee" and "result" in record and not sent:
            record["result"].pop()
        return record

    transport.side_effect = staffing
    await page.locator("#verify").click()
    staff = page.get_by_role("button", name="Ask manager to staff")
    await staff.click()
    await expect(page.locator("#modal")).to_contain_text("uses account credits")
    async with page.expect_response("**/api/verify") as refreshed:
        await page.locator("#modalActions .primary").click()
        await expect(page.locator("#verification")).to_have_text("Awaiting reply")
        await expect(staff).to_be_disabled()
    assert (await refreshed.value).ok
    await expect(page.locator("#teamChecks")).to_contain_text("Three specialists assigned with the required tools.")
    await expect(page.locator("#teamChecks .assignments dt")).to_have_text(
        ["Manipulation", "Perception", "Learning"]
    )
    await expect(page.locator("#teamChecks .assignments dd")).to_have_text(list(SPECIALTIES))
    assert len(sent) == 1 and sent[0]["employee_id"] == "manager"


async def test_custom_functions_warn_without_blocking_readiness_or_revoking_control(studio, verified_lab):
    station, page, transport = studio
    await station.controller.engage()
    service = transport.side_effect
    functions = {"manager": ["lookup"], "perception": ["measure", "annotate"]}

    async def with_functions(resource, body=None, **params):
        record = await service(resource, body, **params)
        if resource == "employee" and "employee_tools" in record:
            tools = record["employee_tools"]
            tools.append({"type": "web_search"})
            tools.extend({"type": "function", "name": name} for name in functions.get(record["employee_id"], []))
        return record

    warning = page.locator("#functionWarning")
    await expect(warning).to_be_hidden()
    transport.side_effect = with_functions
    await page.locator("#verify").click()
    await expect(warning).to_be_visible()
    await expect(warning.locator("li")).to_have_text(["manager · lookup", "perception · measure, annotate"])
    await expect(page.locator("#verification")).to_have_text("Motion ready")
    await expect(page.locator("#send")).to_be_enabled()
    task = assign_task(station)
    functions.clear()
    await page.locator("#verify").click()
    await expect(warning).to_be_hidden()
    await expect(warning.locator("li")).to_have_count(0)
    assert station.controller.active_task_id == task and station.team["ready"]


async def test_role_access_is_clear_in_the_directory_and_tracks_tunnel_changes(studio, verified_lab):
    station, page, _ = studio
    await page.get_by_role("link", name="AI Organization").click()
    permission = page.locator("#reader > .between .tag")
    for employee, scope in (
        ("manager", "Observe & stop"),
        ("manipulation", "Motion control"),
        ("perception", "Observation only"),
        ("learning", "Task Board · Review"),
    ):
        await page.locator(f'#roster [data-id="{employee}"]').click()
        await expect(permission).to_have_text(scope)
    station.tunnel.url = "https://new-endpoint.trycloudflare.com"
    await expect(page.locator("#liveChecks")).to_contain_text(station.tunnel.url)
    await expect(permission).to_have_text("Robot MCP · Stale")
    await page.locator('#roster [data-id="manipulation"]').click()
    await expect(permission).to_have_text("Robot MCP · Stale")


@pytest.mark.parametrize("failed", [False, True])
async def test_role_templates_are_optional_and_partial_failures_preserve_unselected_roles(studio, verified_lab, failed):
    station, page, transport = studio
    sent, _ = verified_lab
    service = transport.side_effect
    custom = {
        "manager": "Custom manager",
        "manipulation": "Specialty: manipulation\nCustom specialist",
        "perception": "Specialty: perception\nCustom specialist",
    }
    writes = []
    finish = asyncio.Event()

    async def alignment(resource, body=None, **params):
        if resource == "employee" and body:
            employee = body["employee_id"]
            assert body["old_string"] == custom[employee]
            assert set(body) == {"employee_id", "old_string", "new_string"}
            writes.append(employee)
            await finish.wait()
            if failed and employee == "perception":
                raise RuntimeError("Role update failed")
            custom[employee] = body["new_string"]
            return {"employee_id": employee}
        record = await service(resource, body, **params)
        if resource == "employee" and params.get("employee_id") in custom:
            record["role"] = custom[params["employee_id"]]
        return record

    transport.side_effect = alignment
    await station.controller.engage()
    verify = page.locator("#verify")
    await verify.click()
    review = page.get_by_role("button", name="Compare templates")
    await expect(page.locator("#templateSummary")).to_contain_text("3 roles differ")
    await expect(page.locator("#teamChecks button")).to_have_count(0)
    await expect(page.locator("#send")).to_be_enabled()
    await review.click()
    modal = page.locator("#modal")
    apply = modal.get_by_role("button", name="Apply selected")
    await expect(apply).to_be_disabled()
    await modal.locator("summary").filter(has_text="General Manager").click()
    await expect(modal.locator(".deletion").first).to_contain_text("Custom manager")
    assert await modal.evaluate("m => m.scrollWidth <= m.clientWidth")
    await modal.get_by_role("checkbox", name=re.compile("General Manager")).check()
    await modal.get_by_role("button", name="Cancel").click()
    assert not writes

    await review.click()
    await expect(apply).to_be_disabled()
    for name in ("General Manager", "Spatial Perception Specialist"):
        await modal.get_by_role("checkbox", name=re.compile(name)).check()
    await expect(apply).to_have_text("Apply selected (2)")
    async with page.expect_response("**/api/verify") as refreshed:
        try:
            await apply.click()
            await expect(page.locator("#verification")).to_have_text("Updating…")
            await expect(review).to_be_disabled()
            await expect(verify).to_be_disabled()
        finally:
            finish.set()
    assert (await refreshed.value).ok
    assert writes == ["manager", "perception"]
    assert custom["manager"] == role_text("manager")
    assert custom["manipulation"].endswith("Custom specialist")
    if failed:
        await expect(page.locator("#progress")).to_contain_text("Role update failed")
        await expect(page.locator("#templateSummary")).to_contain_text("2 roles differ")
    else:
        assert custom["perception"] == role_text("perception")
        await expect(page.locator("#templateSummary")).to_contain_text("1 role differs")
    await expect(page.locator("#verification")).to_have_text("Motion ready")
    await expect(page.locator("#send")).to_be_enabled()
    assert not sent and not station.controller.active_task_id


async def test_review_and_enable_python_for_photo_measurements(studio, verified_lab):
    station, page, transport = studio
    service = transport.side_effect
    person = await service("employee", employee_id="perception")
    person["employee_tools"][0]["container"] = "private-container"
    writes = []

    async def profile(resource, body=None, **params):
        if resource == "employee" and body:
            writes.append(body)
            person.update(body)
            return {"employee_id": "perception"}
        if resource == "employee" and params.get("employee_id") == "perception":
            return person.copy()
        return await service(resource, body, **params)

    transport.side_effect = profile
    await station.controller.engage()
    check = page.locator("#teamChecks .check").filter(has_text="Specialist roles and tools")
    verify = page.locator("#verify")
    await verify.click()
    await expect(check).to_contain_text("Custom Python setup · Perception")
    await expect(check.locator("button")).to_have_count(0)
    await expect(page.locator("#send")).to_be_disabled()

    person["employee_tools"].pop(0)
    await verify.click()
    await expect(check).to_contain_text("Python missing · Perception")
    await check.get_by_role("button", name="Connect specialist tools").click()
    await expect(page.locator("#modalBody")).to_contain_text("Enable Python with an automatic container")
    assert not writes
    await page.locator("#modalActions .primary").click()
    await expect(check.get_by_role("img", name="Ready")).to_be_visible()
    await expect(page.locator("#send")).to_be_enabled()
    assert len(writes) == 1 and writes[0]["employee_id"] == "perception"
    assert writes[0]["employee_tools"][-1] == {"type": "code_interpreter", "container": {"type": "auto"}}
    assert not verified_lab[0] and not station.controller.active_task_id


async def test_reconnect_credentials_discover_only_each_roles_tools(studio, verified_lab, mcp_client):
    station, page, transport = studio
    sent, _ = verified_lab
    service = transport.side_effect
    updates = {}

    async def reconnect(resource, body=None, **params):
        if resource == "employee" and body:
            assert set(body) == {"employee_id", "employee_tools"}
            updates[body["employee_id"]] = body["employee_tools"]
            return {"employee_id": body["employee_id"]}
        record = await service(resource, body, **params)
        if resource == "employee" and "role" in record:
            record["role"] += "\nCustom instructions"
        if resource == "employee" and params.get("employee_id") in updates:
            record["employee_tools"] = updates[params["employee_id"]]
        return record

    transport.side_effect = reconnect
    station.tunnel.url = "https://new-endpoint.trycloudflare.com"
    await page.get_by_role("button", name="Reconnect organization").click()
    await expect(page.locator("#modalBody")).to_contain_text("all three specialists")
    await expect(page.locator("#modalBody")).to_contain_text("Roles, playbooks, job titles and unrelated tools stay unchanged")
    async with page.expect_response("**/api/verify") as refreshed:
        await page.locator("#modalActions .primary").click()
    assert (await refreshed.value).ok
    for title in ("Manager role and tools", "Specialist roles and tools"):
        check = page.locator("#teamChecks .check").filter(has_text=title)
        await expect(check.get_by_role("img", name="Ready")).to_be_visible()
    await expect(page.locator("#templateSummary")).to_contain_text("4 roles differ")
    # Use the saved bindings, independently of the server's permission registry
    observe = {"get_robot_state", "capture_view", "preview_joint_move", "task_board"}
    shared = observe | {"get_joint_group", "stop_motion"}
    expected = {
        "perception": observe,
        "manager": shared,
        "learning": {"task_board"},
        "manipulation": shared | {"move_joint", "preview_joint_group", "move_joint_group"},
    }
    assert updates.keys() == expected.keys()
    async with mcp_client(station) as client:
        for role, names in expected.items():
            (binding,) = [tool for tool in updates[role] if tool["type"] == "mcp"]
            assert binding["server_url"] == station.tunnel.endpoint
            assert set(binding["allowed_tools"]) == names
            for prefix in ("", "Bearer "):
                client.headers["Authorization"] = prefix + binding["authorization"]
                listing = await client.rpc("tools/list", {})
                assert {tool["name"] for tool in listing["tools"]} == names
    assert not sent and not station.controller.active_task_id


async def test_reconnect_confirms_access_removal_for_other_employees(studio, verified_lab):
    station, page, transport = studio
    service = transport.side_effect
    original = await service("employee", employee_id="manipulation")
    former = {
        **original,
        "employee_id": "former",
        "name": "Taylor Green",
        "title": "Researcher",
        "role": "Review measurements.",
    }
    writes = []

    async def roster(resource, body=None, **params):
        if resource == "employee" and body:
            writes.append(body)
            former.update(body)
            return {"employee_id": "former"}
        if resource == "employee" and params.get("employee_id") == "former":
            return {**former}
        record = await service(resource, body, **params)
        if resource == "employee" and "result" in record:
            record["result"].append({"employee_id": "former"})
        return record

    transport.side_effect = roster
    await station.controller.engage()
    await page.locator("#verify").click()
    reconnect = page.get_by_role("button", name="Reconnect organization")
    await expect(page.locator("#teamChecks")).to_contain_text("Robot access outside the team · Taylor Green")
    await expect(page.locator("#send")).to_be_disabled()
    await reconnect.click()
    await expect(page.locator("#modalBody .alert")).to_contain_text("lose robot access")
    await expect(page.locator("#modalBody .alert")).to_contain_text("Taylor Green")
    await expect(page.locator("#modalBody .tag")).to_have_text(
        ["Observe & stop", "Motion control", "Observation only", "Task Board · Review"]
    )
    await page.get_by_role("button", name="Cancel").click()
    assert not writes
    await reconnect.click()
    await page.locator("#modalActions .primary").click()
    await expect(page.locator("#verification")).to_have_text("Motion ready")
    assert writes == [{"employee_id": "former", "employee_tools": [{"type": "code_interpreter"}]}]
    assert not verified_lab[0]


async def test_operation_readiness_tracks_local_changes(studio, verified_lab, monkeypatch):
    station, page, transport = studio
    calls = transport.await_count
    badge = page.locator("#verification")
    checks = page.locator("#checks .check")
    await expect(page.locator("#checks a, #inspectTeam")).to_have_count(0)
    camera = checks.filter(has_text="Camera feed")
    motors = checks.filter(has_text="Motor engagement")
    await expect(badge).to_have_text("Needs attention")
    follower = checks.filter(has=page.get_by_role("heading", name="Follower connection", exact=True))
    await expect(follower.get_by_role("img", name="Pending")).to_be_visible()
    await expect(motors.get_by_role("img", name="Pending")).to_be_visible()
    await page.locator("#connect").click()
    await expect(motors.get_by_role("img", name="Ready")).to_be_visible()
    await expect(badge).to_have_text("Motion ready")
    await expect(page.locator("#verification.on")).to_be_visible()
    await expect(page.locator("#send")).to_be_enabled()

    with monkeypatch.context() as stale:
        stale.setattr(type(station.controller), "readings_stale", property(lambda self: True))
        await expect(follower.get_by_role("img", name="Pending")).to_be_visible()
        await expect(badge).to_have_text("Needs attention")
        await expect(page.locator("#send")).to_be_disabled()
    await expect(badge).to_have_text("Motion ready")
    with monkeypatch.context() as fault:
        fault.setattr(station.controller, "_fault", "Motor communication failed")
        await expect(follower.get_by_role("img", name="Pending")).to_be_visible()
        await expect(badge).to_have_text("Needs attention")
        await expect(page.locator("#send")).to_be_disabled()
    await expect(badge).to_have_text("Motion ready")

    feed = {"source": "phone", "connected": False}
    monkeypatch.setattr(station.camera, "state", lambda: feed)
    await expect(page.locator("#cameraStatus")).to_have_text("Waiting for camera")
    for source in ("phone", "webcam"):
        feed.update(source=source, connected=True)
        await expect(camera.get_by_role("img", name="Ready")).to_be_visible()
        await expect(badge).to_have_text("Ready")
        feed["connected"] = False
        await expect(camera.get_by_role("img", name="Pending")).to_be_visible()
        await expect(badge).to_have_text("Motion ready")

    await page.locator("#connect").click()
    await page.locator("#modalActions .primary").click()
    await expect(motors.get_by_role("img", name="Pending")).to_be_visible()
    await expect(badge).to_have_text("Needs attention")
    await page.locator("#connect").click()
    await expect(badge).to_have_text("Motion ready")
    station.tunnel.url = ""
    endpoint = checks.filter(has_text="HTTPS tunnel")
    await expect(endpoint.get_by_role("img", name="Pending")).to_be_visible()
    await expect(badge).to_have_text("Needs attention")
    await expect(page.locator("#send")).to_be_disabled()
    assert transport.await_count == calls
    async with page.expect_response("**/api/verify") as refreshed:
        station.tunnel.url = "https://replacement.trycloudflare.com"
    assert (await refreshed.value).ok
    assert transport.await_count > calls
    calls = transport.await_count
    await expect(endpoint).to_contain_text(station.tunnel.url + "/camera")
    await expect(
        checks.filter(has_text="Manager role and tools").get_by_role("img", name="Pending")
    ).to_be_visible()
    await expect(page.locator("#send")).to_be_disabled()
    station.organization_disconnected = True
    await expect(endpoint).to_contain_text("Robot MCP (paused)")
    await expect(endpoint).to_contain_text(station.tunnel.url + "/camera")
    await expect(page.locator("#teamChecks .on")).to_have_count(0)
    assert transport.await_count == calls


async def test_inbox_resolves_senders_before_verification_and_updates_open_rows(studio, team):
    station, page, transport = studio
    item = {"message_id": "post", "created_timestamp": 100, "message_status": "done", "text": "Update"}
    results = [item, {**item, "message_id": "unknown", "created_timestamp": 90, "sender_id": "former"}]
    ready = asyncio.Event()
    name = "Sam <b>Chen</b>"

    async def service(resource, **params):
        if resource == "employee":
            assert params == {"organization_id": "test", "limit": 100}
            await ready.wait()
            return {"result": [{"employee_id": "manager", "name": name}]}
        assert resource == "message"
        return {"result": results}

    transport.side_effect = service
    station.manager_id = "manager"
    inbox = page.locator("#controlInbox")
    authors = inbox.locator(".author bdi")
    try:
        await expect(authors.first).to_have_text("You")
        await inbox.locator("summary").first.press("Enter")
        # A deployment can add the sender to an otherwise unchanged message
        item["sender_id"] = "manager"
        await poll_inbox(page)
        await expect(authors.first).not_to_have_text("You")
    finally:
        ready.set()
    await expect(authors).to_have_text([name, "Unknown employee"])
    await expect(inbox.locator(".author b")).to_have_count(0)
    await expect(inbox.locator(".message[open]")).to_have_count(1)
    station.verify.assert_not_awaited()
    assert sum(call.args[0] == "employee" for call in transport.await_args_list) == 1
    await page.locator("#recipient").select_option("load")
    await expect(authors).to_have_text(["Sam Chen", "Unknown employee"])
    await expect(inbox.locator(".message[open]")).to_have_count(1)
    del item["sender_id"]
    item.update(updated_timestamp=120, response="Checked.")
    await poll_inbox(page)
    await expect(inbox.locator(".reply")).to_contain_text("Checked.")
    await expect(authors.first).to_have_text("Sam Chen")


async def test_manager_inbox_keeps_followups_and_open_rows_after_owner_reply(studio, verified_lab):
    station, page, transport = studio
    messages = []
    owner = {
        "employee_id": "manager",
        "message_id": "request",
        "message_status": "sent",
        "created_timestamp": 100,
        "text": "Inspect the workspace.",
    }
    specialist = {
        **owner,
        "message_id": "report",
        "created_timestamp": 200,
        "sender_id": "manipulation",
        "text": "Wrist report.",
    }
    review = {
        **owner,
        "message_id": "review",
        "created_timestamp": 300,
        "sender_id": "manager",
        "text": "Review my last capture.",
    }
    older = {**owner, "message_id": "older", "created_timestamp": 50, "text": "Earlier check."}
    response = {**owner, "message_status": "done", "response": "**Assigned** to the manipulation specialist."}

    async def service(resource, body=None, **params):
        if resource == "organization":
            return {"manager_employee_id": "manager", "organization_id": "test"}
        assert resource == "message"
        if body:
            assert body["employee_id"] == "manager"
            return owner
        if "message_id" in params:
            assert params["message_id"] == "request"
            return response
        assert params["employee_id"] == "manager"
        if params.get("pagination_token") == "older":
            return {"result": [owner, older]}
        return {"result": list(messages), "pagination_token": "older"}

    transport.side_effect = service
    await page.locator('nav a[href="#control"]').click()
    inbox = page.locator("#controlInbox")
    await page.locator("#allowMotion").uncheck()
    await page.locator("#request").fill(owner["text"])
    await page.locator("#send").click()
    rows = inbox.locator(".message")
    await expect(rows).to_have_count(1)
    await expect(rows.first.locator(".author bdi")).to_have_text("You")
    await expect(rows.first.locator("summary")).to_contain_text("Inspect the workspace.")
    await expect(rows.first.locator(".incoming")).to_be_hidden()
    await rows.first.locator("summary").press("Enter")
    await expect(rows.first.locator(".reply strong").last).to_have_text("Assigned")
    await page.locator("#allowMotion").uncheck()
    await expect(page.locator("#send")).to_be_enabled()
    # The employee index still has the original sent status and two newer turns
    messages.extend([specialist, review, owner])
    await expect(rows).to_have_count(3, timeout=8500)
    await expect(rows.first.locator("summary")).to_contain_text(review["text"])
    await expect(rows.last.locator(".reply")).to_be_visible()
    await expect(rows.last.locator(".tag")).to_have_text("Done")
    authors = inbox.locator(".author bdi")
    await expect(authors).to_have_text(["manager", "manipulation", "You"])
    await expect(page.locator("#send")).to_be_enabled()
    await rows.nth(1).locator("summary").click()
    await inbox.get_by_role("button", name="Older messages").click()
    await expect(inbox).to_contain_text("Page 2")
    # The backend returned an overlapping owner row. History should only show the unseen record
    await expect(rows).to_have_count(1)
    await expect(rows.first.locator("summary")).to_contain_text(older["text"])
    await expect(authors).to_have_text("You")
    messages[0] = {**specialist, "message_status": "done", "response": "Joint readings confirmed."}
    await page.locator("#refreshInbox").click()
    await expect(inbox).to_contain_text("Page 2")
    await inbox.get_by_role("button", name="Latest").click()
    await expect(rows.nth(1).locator(".reply")).to_be_visible()
    await expect(rows.nth(1).locator(".reply")).to_contain_text("Joint readings confirmed.")
    await expect(rows).to_have_count(3)
    await page.set_viewport_size({"width": 320, "height": 812})
    await expect(inbox).to_have_css("overflow-y", "visible")
    assert await inbox.evaluate("box => box.clientHeight > 420 && box.scrollHeight <= box.clientHeight")
    assert await page.locator("#composer").evaluate(
        "form => form.getBoundingClientRect().bottom <= document.querySelector('#controlInbox').getBoundingClientRect().top"
    )
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # Browser reload uses the manager from the connected station
    await page.reload()
    await expect(inbox.locator(".message")).to_have_count(3)
    await expect(inbox.locator(".message[open]")).to_have_count(0)
    await expect(authors).to_have_text(["manager", "manipulation", "You"])
    station.organization_disconnected = True
    await expect(inbox.locator(".message")).to_have_count(0)
    await expect(page.locator(".chat")).to_be_hidden()


async def test_manager_history_paging_keeps_place_on_error_and_during_live_updates(studio, verified_lab):
    _, page, transport = studio
    latest = {"message_id": "recent", "created_timestamp": 300, "message_status": "done", "text": "Latest."}
    cursor = "opaque ?&+"
    waiting, finish = asyncio.Event(), asyncio.Event()

    async def inbox(resource, **params):
        assert resource == "message" and params["employee_id"] == "manager"
        token = params.get("pagination_token")
        if not token:
            return {"result": [latest], "pagination_token": cursor}
        if token == cursor:
            return {"result": [], "pagination_token": "last"}
        assert token == "last"
        if not finish.is_set():
            waiting.set()
            await finish.wait()
            raise RuntimeError("Could not open page")
        row = {**latest, "message_id": "old", "created_timestamp": 100, "text": "Oldest message."}
        return {"result": [row], "pagination_token": cursor}

    transport.side_effect = inbox
    await page.locator('nav a[href="#control"]').click()
    panel = page.locator("#controlInbox")
    older = panel.get_by_role("button", name="Older messages")
    newer = panel.get_by_role("button", name="Newer messages")
    await older.click()
    await expect(panel).to_contain_text("No messages on this page.")
    await older.click()
    try:
        await asyncio.wait_for(waiting.wait(), 3)
        await expect(older).to_have_attribute("aria-busy", "true")
        await expect(newer).to_be_disabled()
    finally:
        finish.set()
    await expect(panel.locator(".warning")).to_have_text("Could not open page")
    await expect(panel).to_contain_text("Page 2")
    await older.click()
    await expect(panel).to_contain_text("Oldest message.")
    await expect(panel).to_contain_text("Page 3")
    await expect(older).to_be_disabled()
    latest.update(message_id="follow-up", created_timestamp=400, text="New follow-up.")
    jump = panel.get_by_role("button", name="New messages")
    await expect(jump).to_be_visible(timeout=8500)
    await expect(panel).to_contain_text("Oldest message.")
    await jump.click()
    await expect(panel).to_contain_text("New follow-up.")
    await expect(panel).to_contain_text("Page 1")
    await expect(newer).to_be_disabled()


async def test_recipient_names_precede_roles_through_keyboard_selection_and_refresh(studio, team):
    _, page, transport = studio
    transport.side_effect = None
    transport.return_value = {"result": []}
    picker = page.locator("#recipient")
    await expect(picker.locator("option")).to_have_text(["General Manager", "Load team…"])
    names = ["Kai " + "Lee " * 12 + str(i) for i in range(len(SPECIALTIES))]
    for name, (role, title) in zip(names, SPECIALTIES.items(), strict=True):
        team["employees"].append(
            {**team["employees"][0], "employee_id": role, "name": name, "title": title, "specialty": role}
        )
    await picker.select_option("load")
    await expect(picker.locator("option")).to_have_text(
        [
            "Sam Chen · General Manager",
            *[f"{name} · {title}" for name, title in zip(names, SPECIALTIES.values(), strict=True)],
        ]
    )
    bounds = await picker.bounding_box()
    assert 36 <= bounds["height"] <= 40 and 300 <= bounds["width"] <= 350
    await picker.press("k")
    await expect(picker).to_have_value("manipulation")
    await page.locator("#request").fill("Check the first joint")
    await page.get_by_role("link", name="Setup").click()
    await page.locator("#verify").click()
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    await expect(picker).to_have_value("manipulation")
    await expect(page.locator("#request")).to_have_value("Check the first joint")
    await page.set_viewport_size({"width": 1130, "height": 812})
    assert await page.evaluate("document.body.scrollWidth <= innerWidth")


async def test_control_recipient_keeps_inboxes_drafts_and_replies_separate(studio, verified_lab):
    station, page, transport = studio
    messages = {}
    service = transport.side_effect
    delivered = asyncio.Event()

    async def employee_messages(resource, body=None, **params):
        if resource != "message":
            return await service(resource, body, **params)
        if body:
            employee = body["employee_id"]
            messages[employee] = {
                **body,
                "message_id": employee + "-message",
                "created_timestamp": 100,
                "message_status": "sent",
            }
            return messages[employee]
        if "message_id" in params:
            assert params["message_id"] == "manipulation-message"
            delivered.set()
            messages["manipulation"] = {
                **messages["manipulation"],
                "message_status": "done",
                "response": "Wrist checked.",
            }
            return messages["manipulation"]
        employee = params["employee_id"]
        return {"result": [messages[employee]] if employee in messages else []}

    transport.side_effect = employee_messages
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    await page.locator("#motors").click()
    await expect(page.locator("#send")).to_be_enabled()
    await page.locator("#source").select_option("webcam")
    await page.locator("#capture").click()
    await page.locator("#attach").click()
    await page.locator("#modal .thumb").click()
    draft, inbox = page.locator("#request"), page.locator("#controlInbox")
    await draft.fill("Manager draft")
    await page.locator("#allowMotion").uncheck()
    picker = page.get_by_role("combobox", name="Message recipient")
    await expect(picker.locator("option")).to_have_count(4)
    await picker.select_option("manipulation")
    await expect(draft).to_have_value("")
    await expect(page.locator("#attach")).to_have_text("Attach capture")
    await expect(page.locator("#allowMotion")).to_be_hidden()
    await draft.fill("Inspect the wrist")
    async with page.expect_request("**/api/send") as sent:
        await page.locator("#send").click()
    assert (await sent.value).post_data_json == {
        "text": "Inspect the wrist",
        "organization_id": "test",
        "motion": False,
        "employee_id": "manipulation",
    }
    await expect(inbox).to_contain_text("Inspect the wrist")
    assert messages["manipulation"]["text"] == "Inspect the wrist" and not station.controller.active_task_id
    await picker.select_option(index=0)
    await expect(draft).to_have_value("Manager draft")
    await expect(page.locator("#attach")).to_contain_text("Remove")
    await expect(page.locator("#allowMotion")).to_be_visible()
    await expect(page.locator("#allowMotion")).not_to_be_checked()
    await expect(page.locator("#send")).to_be_enabled()
    await asyncio.wait_for(delivered.wait(), 5)
    await expect(inbox).to_contain_text("No messages yet.")
    await picker.select_option("manipulation")
    await expect(inbox.locator(".tag")).to_have_text("Done")
    await inbox.locator("summary").click()
    await expect(inbox.locator(".reply")).to_contain_text("Wrist checked.")
    await page.locator("#viewProfile").click()
    await expect(page.locator("#reader h2").first).to_have_text("manipulation")
    await page.locator("#reader .role summary").click()
    await expect(page.locator("#reader .role .markdown h1")).to_have_text("Manipulation Specialist")


async def test_load_team_and_switch_recipient_during_refresh(studio, team):
    _, page, transport = studio
    team["employees"].append(
        {
            **team["employees"][0],
            "employee_id": "manipulation",
            "name": "Elena Wu",
            "title": "Manipulation Specialist",
        }
    )
    started, finish = asyncio.Event(), asyncio.Event()

    async def slow_inbox(resource, **params):
        employee = params["employee_id"]
        if employee == "manager":
            started.set()
            await finish.wait()
        return {
            "result": [
                {
                    "message_id": employee,
                    "employee_id": employee,
                    "text": employee + " only",
                    "created_timestamp": 100,
                    "message_status": "done",
                }
            ]
        }

    transport.side_effect = slow_inbox
    picker = page.locator("#recipient")
    await picker.select_option("load")
    await asyncio.wait_for(started.wait(), 4)
    try:
        await expect(page.locator("#refreshInbox")).to_be_hidden()
        await picker.select_option("manipulation")
        await expect(page.locator("#controlInbox")).to_contain_text("manipulation only")
        await expect(page.locator("#refreshInbox")).to_be_hidden()
    finally:
        finish.set()
    await poll_inbox(page)
    await expect(page.locator("#controlInbox")).not_to_contain_text("manager only")
    await page.locator("#request").fill("Manipulation draft")
    await page.get_by_role("link", name="Setup").click()
    team["employees"].pop()
    await page.locator("#verify").click()
    await expect(picker.locator("option")).to_have_count(1)
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    await expect(page.locator("#request")).to_have_value("")
    await expect(page.locator("#controlInbox")).to_contain_text("manager only")


async def test_employee_switch_shows_the_selected_role_and_inbox(studio, team):
    _, page, transport = studio
    team["employees"].append(
        {
            **team["employees"][0],
            "employee_id": "manipulation",
            "name": "Lee",
            "title": "Manipulation Specialist",
            "role_version": 3,
            "role": "## Rotation\n\nCheck **wrist** rotation.\n\n<img src=x> ![secret](https://example.org/x)",
            "role_aligned": False,
            "specialty": "manipulation",
        }
    )

    async def inbox(resource, **params):
        assert resource == "message"
        employee = params["employee_id"]
        return {
            "result": [
                {
                    "message_id": employee,
                    "sender_id": "manager" if employee == "manipulation" else "manipulation",
                    "text": f"**{employee}** update",
                    "created_timestamp": 7,
                    "message_status": "done",
                    "response": "Checked.",
                }
            ]
        }

    transport.side_effect = inbox
    await page.get_by_role("link", name="AI Organization").click()
    await page.locator("#roster button").last.click()
    profile = page.locator("#reader .role")
    await expect(profile.locator("summary")).to_contain_text("Version 3")
    await expect(profile.locator("summary")).to_contain_text("Role differs from template")
    await profile.locator("summary").press("Space")
    await expect(profile.get_by_role("heading", name="Rotation")).to_be_visible()
    await expect(profile.locator(".markdown strong")).to_have_text("wrist")
    await expect(profile.locator("img,script")).to_have_count(0)
    message = page.locator("#reader .message")
    await expect(message.locator(".author bdi")).to_have_text("Sam Chen")
    await expect(message.locator(".reply")).to_be_hidden()
    await message.locator("summary").click()
    await expect(message.locator(".author bdi")).to_be_visible()
    await expect(message.locator(".markdown strong")).to_have_text("manipulation")
    await expect(page.locator("#reader .inbox-bar button")).to_be_hidden()
    async with page.expect_response("**/api/inbox?*"):
        await advance_dashboard_clock(page, 6000)
    await expect(message.locator(".reply")).to_be_visible()
    await expect(profile.locator(".markdown")).to_be_visible()
    await page.locator("#roster button").first.click()
    await expect(message.locator("summary")).to_contain_text("manager update")
    await expect(message.locator(".author bdi")).to_have_text("Lee")
    await expect(message.locator(".reply")).to_be_hidden()
    await expect(profile.locator(".markdown")).to_be_hidden()


async def test_manager_inbox_discards_late_results_when_disconnected(studio, team):
    station, page, transport = studio
    started, finish = asyncio.Event(), asyncio.Event()

    async def inbox(resource, **params):
        assert resource == "message"
        started.set()
        await finish.wait()
        return {
            "result": [
                {"message_id": "old", "text": "Old team", "created_timestamp": 1, "message_status": "done"}
            ]
        }

    transport.side_effect = inbox
    await page.locator("#recipient").select_option("load")
    try:
        await asyncio.wait_for(started.wait(), 3)
        station.organization_disconnected = True
        await expect(page.locator(".chat")).to_be_hidden()
    finally:
        finish.set()
    await expect(page.locator("#controlInbox")).to_be_empty()
    await expect(page.locator("#refreshInbox")).to_be_enabled()


async def test_server_inspector_browses_saved_captures_and_older_events(studio):
    station, page, _ = studio
    await page.locator("#source").select_option("webcam")
    await expect(page.locator("#capture")).to_be_enabled()
    await station.capture(upload=False)
    original, _ = station.photos[0]
    station.photos.clear()
    for _ in range(12):
        await station.capture(upload=False)
    for index in range(250):
        station.log("manual", "Joint check", "success", {"index": index})
    await page.get_by_role("link", name="Server Inspector").click()
    choices = page.locator("#inspectorViews")
    await expect(choices.get_by_role("link")).to_have_count(3)
    for name in ("MCP tools", "Local data", "All events"):
        await expect(choices.get_by_role("link", name=name)).to_be_visible()
    await choices.get_by_role("link", name="Local data").click()
    await expect(page.locator("#localFiles")).to_contain_text("history.sqlite3")
    await expect(page.locator("#localData")).not_to_contain_text(station.settings.owner_key)
    await expect(page.locator("#savedPhotos img")).to_have_count(12)
    await page.locator("#olderPhotos").click()
    await expect(page.locator("#savedPhotos img")).to_have_count(1)
    await page.locator("#savedPhotos .thumb").click()
    await expect(page.locator("#modal .image-info")).to_contain_text(original["id"][:8])
    assert await page.locator("#modal img").evaluate(
        "async img => {await img.decode();return img.naturalWidth>0}"
    )
    await page.keyboard.press("Escape")
    await page.locator("#newerPhotos").click()
    await expect(page.locator("#photoPage")).to_have_text("Page 1")
    await choices.get_by_role("link", name="All events").press("Enter")
    await expect(choices.get_by_role("link", name="All events")).to_have_attribute("aria-current", "page")
    await expect(page.locator("#allEvents #events details")).to_have_count(250)
    await page.locator("#olderEvents").click()
    await expect(page.locator("#events")).to_contain_text(original["id"][:8])
    await expect(page.locator("#olderEvents")).to_be_hidden()
    station.log("manual", "New observation", "success", {})
    await expect(page.locator("#events")).to_contain_text("New observation")
    await expect(page.locator("#events")).to_contain_text(original["id"][:8])
    await choices.get_by_role("link", name="MCP tools").click()
    await expect(page.locator("#allEvents")).to_be_hidden()
    await expect(page.locator("#inspectorTool")).to_be_enabled()


async def test_preview_browses_local_images_in_gallery_or_message_order(studio, team):
    station, page, transport = studio
    await page.locator("#source").select_option("webcam")
    thumbs = page.locator("#photos button")
    modal = page.locator("#modal")
    previous = modal.get_by_role("button", name="Previous image")
    following = modal.get_by_role("button", name="Next image")
    counter = modal.get_by_role("status")
    for count, key in enumerate(("before.jpg", "after.jpg", None), 1):
        await page.locator("#capture").click()
        await expect(thumbs).to_have_count(count)
        if key:
            station.photos[0][0]["key"] = key
    revision = station.photos[0][0]["state_revision"]
    for index, (photo, _) in enumerate(station.photos):
        await expect(thumbs.nth(index)).to_contain_text(f"#{photo['id'][:8]} · Rev {revision}")
        await expect(thumbs.nth(index)).to_contain_text(re.compile(r"Webcam · \d\d:\d\d:\d\d"))
    await thumbs.nth(1).click()
    await expect(counter).to_have_text("2 of 3")
    await expect(modal.locator(".image-info")).to_contain_text(station.photos[1][0]["id"][:8])
    await expect(modal.locator("code")).to_have_text("after.jpg")
    await following.click()
    await expect(following).to_be_disabled()
    await expect(modal.locator("code")).to_have_text("before.jpg")
    await modal.locator("img").click()
    await page.keyboard.press("ArrowLeft")
    await previous.click()
    await expect(previous).to_be_disabled()
    await expect(counter).to_have_text("1 of 3")
    await expect(modal.locator("code")).to_have_count(0)
    await page.keyboard.press("Escape")
    await expect(modal).to_be_hidden()
    await expect(thumbs.nth(1)).to_be_focused()
    await station.controller.engage()
    station.controller.grant()
    await expect(page.locator("#grantControls")).to_be_visible()
    await thumbs.first.click()
    await expect(modal.locator(".stop")).to_have_count(0)
    await page.locator("#stop").click()
    await expect(modal).to_be_hidden()
    await expect(page.locator("#mode")).to_have_text("Manual mode")
    assert not station.controller.active_task_id

    record = {
        "message_id": "inspection",
        "created_timestamp": 1797188400,
        "message_status": "done",
        "text": "Compare the two views.",
        "attachments": [
            {"key": "before.jpg", "name": "Before"},
            {"key": "guide.pdf", "name": "Guide"},
            {"key": "after.jpg", "name": "After", "context": {"step": 2}},
        ],
    }
    transport.side_effect = None
    transport.return_value = {"result": [record]}
    await page.get_by_role("link", name="AI Organization").click()
    message = page.locator("#reader .inbox .message")
    await message.locator("summary").click()
    await message.locator(".attachment").first.click()
    await expect(counter).to_have_text("1 of 2")
    await page.keyboard.press("ArrowRight")
    await expect(counter).to_have_text("2 of 2")
    await expect(page.locator("#modalTitle")).to_have_text("After")
    await expect(modal.locator("img")).to_have_attribute("src", "/images/" + station.photos[1][0]["id"])
    await expect(modal.locator("code")).to_have_text("after.jpg")
    await expect(modal.locator("pre")).to_contain_text('"step": 2')
    await expect(modal.locator(".warning")).to_contain_text("Capture context differs")
    await previous.click()
    await expect(modal.locator("details")).to_have_count(0)
    await page.keyboard.press("Escape")
    await message.locator(".attachment").nth(1).click()
    await expect(modal).to_contain_text("No local preview")
    await expect(following).to_have_count(0)


@pytest.mark.parametrize("events_first", [False, True])
async def test_task_captures_separate_original_pose_from_forwarded_prediction(
    studio, team, mcp_client, monkeypatch, events_first
):
    station, page, transport = studio
    read_state = station.state
    if events_first:
        monkeypatch.setattr(station, "state", lambda: {**read_state(), "captures": []})
    await page.locator("#source").select_option("webcam")
    await expect(page.locator("#capture")).to_be_enabled()
    await station.controller.engage()
    task = station.controller.grant()
    transport.side_effect = [{"attachment_key": "a.jpg"}, {"attachment_key": "b.jpg"}]
    async with mcp_client(station) as client:
        first = (await client.call("capture_view"))["attachments"][0]
        second = (await client.call("capture_view"))["attachments"][0]
    if not events_first:
        await expect(page.locator("#photos button")).to_have_count(2)
    fixed = first["context"]["arm_landmarks_mm"]["fixed_tip"]
    height = fixed["z"]
    fixed["z"] -= 18
    transport.side_effect = None
    transport.return_value = {
        "result": [
            {
                "message_id": "inspection",
                "sender_id": "manager",
                "created_timestamp": 100,
                "message_status": "done",
                "text": f"Compare frames for {task}",
                "attachments": [first, second, {**first, "key": "missing.jpg"}],
            }
        ]
    }
    await open_all_events(page)
    station.team = {**team, "review_id": "original"}
    await page.locator(f'#events .task-link[title="{task}"]').first.click()
    files = page.locator("#taskInbox .attachment")
    await expect(files).to_have_count(3)
    await expect(page.locator("#taskInbox .handoff bdi")).to_have_text(["Sam Chen", "Sam Chen"])
    station.verify.assert_not_awaited()
    assert station.team["review_id"] == "original"
    await page.locator("#kind").select_option("mcp")
    labels = page.locator("#events summary").filter(has_text="No local copy")
    if events_first:
        await expect(labels).to_have_count(0)
        opened = page.locator("#events summary").first
        await opened.click()
        monkeypatch.setattr(station, "state", read_state)
        await expect(labels).to_have_count(0)
        await expect(opened).to_be_focused()
        await expect(page.locator("#events details[open]")).to_have_count(1)
        await expect(page.locator("#kind")).to_have_value("mcp")
    await expect(page.locator("#taskProgress")).to_contain_text("2 saved locally")
    for index, (photo, _) in enumerate(reversed(station.photos)):
        label = f"#{photo['id'][:8]} · Rev {photo['state_revision']}"
        await expect(files.nth(index)).to_contain_text(label)
        await expect(page.locator("#events summary").filter(has_text=label)).to_have_count(1)
    await expect(files.first).to_contain_text("Capture context differs")
    await expect(files.nth(1).locator(".warning")).to_have_count(0)
    await expect(files.last).to_contain_text("No local copy")
    await page.get_by_role("button", name="Team messages", exact=True).click()
    await files.first.click()
    modal = page.locator("#modal")
    await expect(modal).to_contain_text(f"Fixed tip ({fixed['x']:g}, {fixed['y']:g}, {height:g})")
    await modal.get_by_text("Forwarded context").click()
    await expect(modal.locator("pre")).to_contain_text(f'"z": {height - 18:g}')
    await page.keyboard.press("ArrowRight")
    await expect(modal.locator(".warning")).to_have_count(0)
    await page.keyboard.press("Escape")
    await files.last.click()
    await expect(modal).to_contain_text("No local copy")
    await expect(modal).not_to_contain_text("Modeled XYZ at capture")
    await page.keyboard.press("Escape")
    station.photos.pop()
    await expect(page.locator("#photos button")).to_have_count(1)
    await expect(labels).to_have_count(0)
    await expect(page.locator("#events summary").first).to_contain_text(label)
    await expect(page.locator("#taskProgress")).to_contain_text("2 saved locally")
    await expect(files.first.locator("img")).to_have_count(1)
    await expect(files.nth(1).locator("img")).to_have_count(1)


async def test_dashboard_disconnect_hides_stale_camera_until_reconnected(studio):
    station, page, _ = studio
    await page.locator("#source").select_option("webcam")
    await expect(page.locator("#preview")).to_be_visible()
    await page.locator("#expandCamera").click()
    await next(iter(station.dashboards)).close(code=1001)
    await expect(page.locator("#offline")).to_be_visible()
    await expect(page.locator("#cameraStatus")).to_have_text("Camera offline")
    await expect(page.locator("#preview")).to_be_hidden()
    await expect(page.locator("#capture")).to_be_disabled()
    await expect(page.locator("#cameraHintText")).to_contain_text("Preview paused")
    await expect(page.locator("#cameraStatus")).to_have_text("Computer camera live")
    await expect(page.locator("#preview")).to_be_visible()
    await expect(page.locator("#capture")).to_be_enabled()


async def test_evicted_photo_blocks_sending_until_removed(studio, verified_lab, monkeypatch):
    station, page, _ = studio
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    await station.controller.engage()
    await page.locator("#source").select_option("webcam")
    await page.locator("#capture").click()
    await page.locator("#attach").click()
    await page.locator("#modal .thumb").click()
    await page.locator("#request").fill("Use my selected image")
    send = page.locator("#send")
    await expect(send).to_be_enabled()
    jpeg = station.photos[0][1]
    monkeypatch.setattr(station.camera, "capture", AsyncMock(return_value=(jpeg, "webcam")))
    for _ in range(16):
        await station.capture(upload=False)
    await expect(page.locator("#messageHint")).to_contain_text("Attached photo unavailable")
    await expect(send).to_be_disabled()
    await page.locator("#allowMotion").uncheck()
    await expect(send).to_be_disabled()
    station.photos.clear()
    await expect(page.locator("#photos .thumb")).to_have_count(0)
    await page.locator("#attach").click()
    await expect(page.locator("#attach")).to_be_disabled()
    await expect(send).to_be_enabled()
    assert not verified_lab[0] and not station.controller.active_task_id


async def test_capture_stays_disabled_across_dashboard_updates_until_response(studio):
    station, page, _ = studio
    await page.locator("#source").select_option("webcam")
    capture = page.locator("#capture")
    await expect(capture).to_be_enabled()
    finish = asyncio.Event()

    async def delay(route):
        await finish.wait()
        await route.fulfill(status=400, json={"error": "Capture interrupted"})

    await page.route("**/api/capture", delay)
    try:
        async with page.expect_request("**/api/capture"):
            await capture.click()
        # Wait for a fresh state render instead of relying on a fixed polling interval
        station.tunnel.url = ""
        await expect(page.locator("#tunnelStatus")).to_have_text("Tunnel off")
        assert await capture.is_disabled()
    finally:
        finish.set()
    await expect(page.locator("#toast")).to_have_text("Capture interrupted")
    await expect(capture).to_be_enabled()


async def test_capture_handoff_and_ai_motion(studio, verified_lab, mcp_client):
    station, page, _ = studio
    sent, uploaded = verified_lab
    assert station.settings.robot_key not in await page.content()
    await page.locator('nav a[href="#organization"]').click()
    await page.wait_for_selector("#roster button")
    assert await page.locator("#roster button").count() == 4
    await page.locator("#books button").first.click()
    await page.locator("#reader .playbook .markdown").wait_for()
    await page.locator('nav a[href="#control"]').click()
    await page.locator("#source").select_option("webcam")
    await page.wait_for_selector("#preview:visible")
    await page.wait_for_selector("#arm:visible")
    diagram = await page.locator("#arm").bounding_box()
    camera = await page.locator("#preview").bounding_box()
    assert diagram["x"] + diagram["width"] <= camera["x"]
    await page.set_viewport_size({"width": 375, "height": 812})
    assert await page.evaluate("document.body.scrollWidth <= innerWidth")
    diagram = await page.locator("#arm").bounding_box()
    camera = await page.locator("#preview").bounding_box()
    assert diagram["y"] + diagram["height"] <= camera["y"]
    await page.set_viewport_size({"width": 1366, "height": 900})
    await page.locator("#expand").click()
    await page.keyboard.press("Escape")
    await page.wait_for_selector('[aria-label="Expand arm view"]')
    assert await page.evaluate("document.body.scrollWidth <= innerWidth")
    await page.locator("#capture").click()
    await page.wait_for_selector("#photos button")
    assert not uploaded
    await page.locator("#attach").click()
    await page.locator("#modal .thumb").click()
    await page.locator("#motors").click()
    await page.locator("#request").fill("Inspect the **object** and move the wrist.")
    await expect(page.locator("#allowMotion")).to_be_checked()
    async with page.expect_request("**/api/send") as submitted:
        await page.locator("#send").click()
    assert (await submitted.value).post_data_json["motion"]
    await expect(page.locator("#modal")).to_be_hidden()
    await page.wait_for_selector("#mode.active")
    await expect(page.locator("#controlInbox .message")).to_have_count(1)
    await expect(page.locator("#controlInbox .author bdi")).to_have_text("You")
    await expect(page.locator("#controlInbox .excerpt strong")).to_contain_text("Inspect the object")
    await page.locator("#controlInbox summary").click()
    await expect(page.locator("#controlInbox .incoming .markdown strong")).to_have_text("object")
    await expect(page.locator("#controlInbox .reply .markdown strong")).to_have_text("Inspection complete")
    await page.locator("#controlInbox .attachment img").click()
    await expect(page.locator("#modalBody .full img")).to_be_visible()
    await expect(page.locator("#modalBody code")).to_have_text("capture.jpg")
    await page.locator("#dismiss").click()
    assert len(sent) == len(uploaded) == 1
    assert sent[0]["attachments"][0]["key"] == "capture.jpg"
    assert sent[0]["attachments"][0]["context"]["source"] == "webcam"
    task = sent[0]["text"].split("Authorized robot task ID: ")[1].splitlines()[0]
    await expect(page.locator("#controlInbox .incoming")).to_contain_text(f"Authorized robot task ID: {task}")
    await expect(page.locator("#controlInbox .task-link")).to_have_attribute("title", task)
    assert station.controller.state()["mode"] == "ai"
    await expect(page.locator("#connect")).to_be_disabled()
    await expect(page.locator("#revokeControl")).to_be_visible()

    async with mcp_client(station, "manager") as manager:
        await manager.call(
            "task_board",
            task_id=task,
            action="update",
            version=1,
            note="Task reviewed",
            owner="manipulation",
            next_action="Inspect the target and move the wrist",
            criteria="Wrist position verified",
            limits="No additional owner restrictions",
        )
    async with mcp_client(station) as client:
        assert (await client.call("task_board", task_id=task))["grant_match"] is True
        state = await client.call("get_robot_state")
        prediction = await client.call(
            "preview_joint_move",
            joint="wrist_roll",
            target=4,
            state_revision=state["state_revision"],
            task_id=task,
        )
        assert (
            prediction["within_joint_limits"]
            and prediction["gripper_position_mm"] == state["gripper_position_mm"]
        )
        result = await client.call("move_joint", move_id=prediction["move_id"], task_id=task)
        assert abs(result["position"] - 4) < 0.1
        assert (await client.call("get_robot_state"))["gripper_position_mm"] == pytest.approx(
            prediction["predicted_gripper_position_mm"], abs=0.1
        )
        captured = await client.call("capture_view")
        assert captured["attachments"][0]["context"]["state_revision"] == result["state_revision"]
        assert len(uploaded) == 2
        await expect(page.locator("#photos button")).to_have_count(2)
        await page.locator("#revokeControl").click()
        await page.wait_for_selector("#mode:not(.active)")
        assert station.controller.state()["mode"] == "manual"
        assert (await client.call("task_board", task_id=task))["grant_match"] is False
    station.events.clear()
    await page.get_by_role("link", name="Task Board").click()
    await expect(page.locator("#taskStatus")).to_contain_text("In review")
    await expect(page.locator("#taskStatus")).to_contain_text("1 move")
    await expect(page.locator("#taskBrief")).to_contain_text("Total travel")
    await expect(page.locator("#taskBrief")).to_contain_text("Wrist roll")
    await expect(page.locator("#taskProgress")).to_contain_text("Wrist roll")
    await expect(page.locator("#taskProgress")).to_contain_text("Target")
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    await page.locator("#source").select_option("")
    await page.wait_for_selector("#preview", state="hidden")
    await page.wait_for_selector("#arm:visible")
    await page.wait_for_selector("#photos button")


async def test_motion_refusal_refreshes_changed_team_once_and_preserves_the_draft(studio, verified_lab):
    station, page, transport = studio
    service = transport.side_effect
    await station.controller.engage()
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    send = page.locator("#send")
    await expect(send).to_be_enabled()
    draft = page.locator("#request")
    await draft.fill("Lift the empty gripper.")

    async def changed(resource, body=None, **params):
        record = await service(resource, body, **params)
        if resource == "employee" and params.get("employee_id") == "manipulation":
            record["employee_tools"] = []
        return record

    transport.side_effect = changed
    requests = []
    page.on("request", lambda req: requests.append(req.url.split("/")[-1]) if req.method == "POST" else None)
    async with page.expect_response("**/api/verify") as refreshed:
        await send.click()
    assert (await refreshed.value).ok
    await expect(page.locator("#verification")).to_have_text("Needs attention")
    await expect(page.locator("#teamChecks")).to_contain_text("Robot MCP missing · Manipulation")
    await expect(draft).to_have_value("Lift the empty gripper.")
    await expect(send).to_be_disabled()
    assert requests.count("send") == requests.count("verify") == 1
    assert not verified_lab[0] and not station.controller.active_task_id


async def test_composer_requires_text_and_keeps_manual_results_in_the_event_log(studio, verified_lab):
    station, page, _ = studio
    sent, uploads = verified_lab
    await station.controller.engage()
    await station.controller.move("wrist_roll", 5, station.controller.state()["state_revision"])
    await page.locator('nav a[href="#control"]').click()
    await expect(page.locator("#composer button")).to_have_text(["Attach capture", "Send message"])
    await page.locator("#allowMotion").uncheck()
    await page.locator("#send").click()
    await expect(page.locator("#request")).to_be_focused()
    assert not sent
    await page.locator("#request").fill("What can you see?")
    async with page.expect_request("**/api/send") as request:
        await page.locator("#send").click()
    assert (await request.value).post_data_json == {
        "organization_id": "test",
        "motion": False,
        "text": "What can you see?",
    }
    await expect(page.locator("#request")).to_be_empty()
    assert sent[0]["text"] == "What can you see?" and not uploads
    await open_all_events(page)
    await expect(page.locator("#events")).to_contain_text("Wrist roll")


async def test_single_send_reuses_grant_and_message_only_leaves_control_unchanged(studio, verified_lab):
    station, page, _ = studio
    sent, _ = verified_lab
    await page.locator('nav a[href="#control"]').click()
    send = page.get_by_role("button", name="Send message", exact=True)
    allow = page.get_by_role("checkbox", name="Allow motion")
    draft = page.locator("#request")
    await expect(allow).to_be_checked()
    await expect(send).to_be_disabled()
    await expect(page.locator("#messageHint")).to_contain_text("uncheck Allow motion")
    await expect(page.locator("#composer button:not([type=button])")).to_have_count(1)
    await expect(page.locator('#composer input[type="checkbox"]')).to_have_count(1)
    assert (await allow.bounding_box())["x"] < (await send.bounding_box())["x"]
    await page.locator("#motors").click()
    await expect(send).to_be_enabled()
    await draft.fill("Raise the empty gripper one step.")
    async with page.expect_request("**/api/send") as submitted:
        await send.click()
    payload = (await submitted.value).post_data_json
    assert set(payload) == {"text", "organization_id", "motion", "arm_context", "state_revision"}
    assert payload["motion"] is True
    await expect(page.locator("#mode")).to_have_text("AI control active")
    await expect(page.locator("#verification")).to_have_text("Task active")
    await expect(page.locator("#teamChecks")).not_to_contain_text("Coordinated moves")
    arm = station.controller
    task, revision = arm.active_task_id, arm.state()["state_revision"]
    assert task and len(sent) == 1
    await expect(send).to_be_disabled()
    await expect(send).to_be_enabled()
    await expect(page.locator("#messageHint")).to_contain_text("Follow-up for task")
    await draft.fill("Use the current camera angle.")
    async with page.expect_request("**/api/send") as submitted:
        await send.click()
    follow_up = (await submitted.value).post_data_json
    assert follow_up["motion"] and follow_up["task_id"] == task
    await expect(send).to_be_enabled()
    await allow.uncheck()
    await expect(page.locator("#messageHint")).to_contain_text("current grant stays active")
    await draft.fill("Report your findings.")
    async with page.expect_request("**/api/send") as submitted:
        await send.click()
    note = (await submitted.value).post_data_json
    assert note["motion"] is False and "task_id" not in note and "state_revision" not in note
    await expect(draft).to_be_empty()
    assert arm.active_task_id == task and arm.state()["state_revision"] == revision and len(sent) == 3
    assert all(task in message["text"] for message in sent[:2]) and task not in sent[2]["text"]
    await page.get_by_role("link", name="Task Board").click()
    await expect(page.locator("#taskId")).to_have_text(task)
    await expect(page.locator("#taskBrief h2")).to_have_text("Raise the empty gripper one step.")
    await expect(page.locator("#taskBrief .direction")).to_contain_text("Use the current camera angle.")
    await expect(page.locator("#taskBrief .decision")).to_contain_text("General Manager")
    await expect(page.locator("#taskHistory > li")).to_have_count(2)
    await expect(page.locator("#taskHistory")).not_to_contain_text("Report your findings.")
    progress = page.locator("#taskProgress")
    await expect(progress).to_contain_text("Active")
    await expect(progress).to_contain_text("Outcome unverified")
    await expect(page.locator("#ticketGrant")).to_have_text("Grant active")
    await page.locator("#revokeControl").click()
    await expect(progress).to_contain_text("Simulated hold")
    await expect(progress).to_contain_text("Control revoked by operator")
    await expect(page.locator("#taskStatus")).to_contain_text("In review")
    await expect(page.locator("#taskBrief .stop-reason")).to_contain_text("Control revoked by operator")
    await expect(page.locator("#taskBrief .decision")).to_contain_text("General Manager")
    arm.grant()
    await expect(page.locator("#mode")).to_contain_text("AI control")
    await expect(page.locator("#ticketGrant")).to_have_text("Grant ended")
    await page.locator("#revokeControl").click()
    await expect(page.locator("#grantControls")).to_be_hidden()
    await expect(page.locator("#mode")).to_have_text("Manual mode")
    await expect(page.locator("#grantEnded")).to_contain_text("Control revoked by operator")
    assert not station.controller.active_task_id
    station.controller.motion_error = "elbow_flex stopped short. Moved 14 of 34 counts."
    await expect(page.locator("#toast")).to_contain_text("Elbow flex stopped short. Moved 14 of 34 counts.")


async def test_failed_delivery_offers_a_message_only_review_and_preserves_the_unsent_draft(studio, verified_lab):
    station, page, transport = studio
    sent, _ = verified_lab
    await station.controller.engage()
    service = transport.side_effect

    async def failed_delivery(resource, body=None, **params):
        if resource == "message" and body:
            return {}
        return await service(resource, body, **params)

    transport.side_effect = failed_delivery
    control = page.get_by_role("link", name="Robot Control")
    board = page.get_by_role("link", name="Task Board")
    request = page.locator("#request")
    await control.click()
    await request.fill("Raise the empty gripper.")
    await page.locator("#send").click()
    await expect(page.locator("#toast")).to_contain_text("delivery unconfirmed")
    transport.side_effect = service
    task = station.board.list_tasks()[0]["task_id"]
    await board.click()
    await expect(page.locator("#taskBrief")).to_contain_text("Review pending")
    await expect(page.locator("#taskBrief")).to_contain_text("Check Team messages")
    draft = page.get_by_role("button", name="Draft review request")
    await draft.click()
    await page.get_by_role("button", name="Cancel").click()
    await expect(request).to_have_value("Raise the empty gripper.")
    await draft.click()
    await page.get_by_role("button", name="Replace draft").click()
    await expect(request).to_be_focused()
    await expect(request).to_have_value(re.compile(task))
    await expect(page.locator("#allowMotion")).not_to_be_checked()
    assert not sent and not station.controller.active_task_id
    async with page.expect_request("**/api/send") as submitted:
        await page.locator("#send").click()
    assert (await submitted.value).post_data_json["motion"] is False
    await expect(request).to_be_empty()
    assert sent == [{"employee_id": "manager", "text": (await submitted.value).post_data_json["text"]}]
    assert not station.controller.active_task_id and len(station.board.list_tasks()) == 1


async def test_review_draft_after_restart_targets_manager_and_leaves_new_task_alone(studio, verified_lab):
    station, page, _ = studio
    prior = Station(station.settings, True, 8766)
    try:
        await prior.controller.engage()
        old = assign_task(prior)
    finally:
        await prior.close()
    await station.controller.engage()
    active = assign_task(station)
    await page.get_by_role("link", name="Robot Control").click()
    await page.locator("#recipient").select_option("perception")
    await page.locator("#request").fill("Describe the photo.")
    await page.get_by_role("link", name="Task Board").click()
    await expect(page.locator("#taskId")).to_have_text(active)
    draft = page.get_by_role("button", name="Draft review request")
    await expect(draft).to_have_count(0)
    await page.locator(f'[data-task="{old}"]').click()
    await draft.press("Enter")
    await expect(page.locator("#recipient")).to_have_value("")
    await expect(page.locator("#request")).to_have_value(re.compile(old))
    await expect(page.locator("#allowMotion")).not_to_be_checked()
    await page.locator("#recipient").select_option("perception")
    await expect(page.locator("#request")).to_have_value("Describe the photo.")
    assert not verified_lab[0] and station.controller.active_task_id == active


async def test_unconfirmed_hold_offers_review_for_a_blocked_verdict(studio, verified_lab, monkeypatch):
    station, page, _ = studio
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    with monkeypatch.context() as patch:
        patch.setattr(arm, "_hold", AsyncMock(return_value=False))
        await page.locator("#revokeControl").click()
        await expect(page.locator("#toast")).to_contain_text("Hold unconfirmed")
    await page.get_by_role("link", name="Task Board").click()
    await expect(page.locator("#taskBrief .stop-reason h3")).to_have_text("Why the grant ended")
    await expect(page.locator("#taskBrief .stop-reason")).to_contain_text("Hold unconfirmed")
    await page.get_by_role("button", name="Draft review request").click()
    await expect(page.locator("#request")).to_have_value(re.compile(task + ".*blocked verdict"))
    await expect(page.locator("#allowMotion")).not_to_be_checked()
    assert not verified_lab[0] and not arm.active_task_id


async def test_manager_draft_cannot_reopen_grant_after_revoke(studio, verified_lab):
    station, page, _ = studio
    arm = station.controller
    await arm.engage()
    arm.grant()
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    await expect(page.locator("#mode")).to_have_text("AI control active")
    await page.locator("#request").fill("Continue.")
    await page.locator("#revokeControl").click()
    await expect(page.locator("#messageHint")).to_contain_text("Task changed")
    await expect(page.locator("#send")).to_be_disabled()
    arm.grant()
    await expect(page.locator("#mode")).to_have_text("AI control active")
    await expect(page.locator("#send")).to_be_disabled()
    await page.locator("#allowMotion").uncheck()
    await expect(page.locator("#send")).to_be_enabled()
    await page.locator("#stop").click()
    await expect(page.locator("#grantControls")).to_be_hidden()
    assert not arm.active_task_id


async def test_paused_polling_preserves_grant_and_reconnect_explains_socket_loss(studio, verified_lab):
    station, page, _ = studio
    dashboard = page.url
    arm = station.controller
    await arm.engage()
    task = arm.grant()
    await expect(page.locator("#mode")).to_contain_text("AI control")
    # Skip application polls while Chrome continues to answer native WebSocket pings
    await page.evaluate("""() => {
        const send = WebSocket.prototype.send;
        WebSocket.prototype.send = function(data) {
            if (data !== "state" || !this.url.endsWith("/live")) send.call(this, data);
        };
    }""")
    watcher = asyncio.create_task(station.watch_operator())
    try:
        other = await page.context.new_page()
        await asyncio.sleep(7)
        assert time.monotonic() - station.last_heartbeat > 6
        assert station.dashboards and arm.active_task_id == task
        await other.close()
        await page.goto("about:blank")
        async with asyncio.timeout(3):
            while arm.active_task_id:
                await asyncio.sleep(0.01)
    finally:
        watcher.cancel()
        with pytest.raises(asyncio.CancelledError):
            await watcher

    await page.goto(dashboard)
    banner = page.locator("#grantEnded")
    await expect(banner).to_be_visible()
    await expect(banner).to_contain_text("Motion grant ended")
    await expect(banner).to_contain_text("Dashboard connection lost")
    link = banner.get_by_role("button", name=re.compile("View task"))
    await link.click()
    await expect(page.locator("#taskId")).to_have_text(task)
    stopped = page.locator("#events summary").filter(has_text="Stopped")
    await expect(stopped).to_contain_text("Dashboard connection lost")
    await page.locator("#dismissGrant").click()
    await expect(banner).to_be_hidden()
    next_task = arm.grant()
    await expect(page.locator("#mode")).to_contain_text("AI control")
    await expect(banner).to_be_hidden()
    await page.locator("#stop").click()
    await expect(banner).to_be_visible()
    await expect(banner).to_contain_text("Operator stop")
    await expect(link).to_have_attribute("title", next_task)


async def test_group_motion_highlights_and_joint_filter_include_every_participant(studio, team, mcp_client):
    station, page, transport = studio
    transport.side_effect = None
    transport.return_value = {"result": []}
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    moving = page.locator(".axis.moving label")
    async with mcp_client(station) as client:
        targets = {"shoulder_pan": 10, "wrist_roll": -32}
        args = {"task_id": task, "state_revision": arm.state()["state_revision"], "targets": targets}
        plan = await client.call("preview_joint_group", **args)
        move = asyncio.create_task(client.call("move_joint_group", task_id=task, move_id=plan["move_id"]))
        await expect(moving).to_have_text(["Shoulder pan", "Wrist roll"])
        await page.locator("#axis-elbow_flex").hover()
        await expect(page.locator("#viewLabel")).to_have_text("Shoulder pan · Wrist roll")
        await expect(moving).to_have_text(["Shoulder pan", "Wrist roll"])
        result = await move
        assert result["status"] == "settled"
        await expect(moving).to_have_count(0)
        await page.get_by_role("link", name="Task Board").click()
        await expect(page.locator("#taskId")).to_have_text(task)
        await page.get_by_role("button", name="Event log").click()
        await expect(page.locator("#taskProgress")).to_contain_text("2 joints · Settled")
        events = page.locator("#events")
        await expect(events).to_contain_text("Previewed")
        for joint in targets:
            await page.locator("#jointFilter").select_option(joint)
            await expect(events.locator("summary").filter(has_text="Move joint group")).to_have_count(1)
        await events.locator("summary").filter(has_text="Move joint group").click()
        details = events.locator("details[open] .group-summary")
        await expect(details).to_contain_text("Group · " + plan["move_id"])
        await expect(details).to_contain_text("Target 10°")
        await expect(details).to_contain_text("Δ +")
        await expect(details).to_contain_text("Δ -")
        await page.set_viewport_size({"width": 375, "height": 812})
        assert await page.evaluate("document.body.scrollWidth <= innerWidth")
        await page.locator("#jointFilter").select_option("elbow_flex")
        await expect(events.locator(".empty")).to_be_visible()
        await page.locator("#jointFilter").select_option("")
        targets = {"shoulder_pan": -60, "wrist_roll": 45}
        args = {"task_id": task, "state_revision": result["state_revision"], "targets": targets}
        plan = await client.call("preview_joint_group", **args)
        move = asyncio.create_task(
            client.call("move_joint_group", task_id=task, move_id=plan["move_id"], error=True)
        )
        await expect(events.locator("summary").filter(has_text="Moving")).to_have_count(1)
        await page.locator("#revokeControl").click()
        assert "interrupt" in await move
        await expect(page.locator("#mode")).to_have_text("Manual mode")
        await expect(moving).to_have_count(0)
        await events.locator("summary").filter(has_text="Unverified").click()
        await expect(events.locator(".group-summary .warning")).to_contain_text("Control revoked by operator")


async def test_events_first_shows_measured_times_without_inferring_manager_delays(studio, team):
    station, page, transport = studio
    task = "task_" + "c" * 32
    team["employees"].append({**team["employees"][0], "employee_id": "manipulation", "name": "Mia"})

    async def inbox(resource, employee_id=None, **params):
        if resource == "employee" and not employee_id:
            return {"result": team["employees"]}
        if resource == "employee":
            return {"employee_id": employee_id, "organization_id": "test", "role": "", "role_version": 1}
        assert resource == "message"
        times = [0, 75, 160, 237] if employee_id == "manipulation" else [39, 123, 204, 289]
        return {
            "result": [
                {
                    "message_id": str(at),
                    "sender_id": "manipulation",
                    "text": f"Check {task}",
                    "created_timestamp": 100 + at,
                    "updated_timestamp": 150 + at,
                    "message_status": "delivered" if at == 289 else "done",
                    "attachments": [{"key": "view.jpg"}, {"key": "guide.pdf"}],
                }
                for at in times
            ]
        }

    transport.side_effect = inbox
    station.log(
        "mcp",
        "capture_view",
        "success",
        {"active_task_id": task, "result": {"attachments": [{"key": "view.jpg"}]}},
    )
    event = station.log(
        "mcp", "move_joint", "success", {"task_id": task, "started_at": "1970-01-01T00:02:00Z"}
    )
    event["at"] = "1970-01-01T00:02:01Z"
    await open_all_events(page)
    station.manager_id = team["manager_id"]
    await page.locator(f'#events .task-link[title="{task}"]').first.click()
    progress = page.locator("#taskProgress")
    await expect(progress).to_contain_text("Sam Chen")
    await expect(progress).to_contain_text("7 closed messages")
    await expect(progress).not_to_contain_text("Observed post gaps")
    station.verify.assert_not_awaited()
    assert station.team is None
    await expect(progress).to_contain_text("1 distinct · 8 image mentions")
    await expect(progress).to_contain_text("1 of 1 MCP captures linked")
    await page.get_by_role("button", name="Progress & timing").click()
    await expect(page.locator("#timeline")).to_contain_text("Duration unknown")
    await expect(page.locator("#timeline")).to_contain_text("Movement · Success")
    await expect(page.locator("#timeline")).to_contain_text("1 s")
    await expect(page.locator("#timeline")).to_contain_text("Mia → Mia")
    await expect(page.locator("#timeline")).to_contain_text("Mia → Sam Chen")
    await expect(page.locator("#timeline")).to_contain_text("Done · 50 s")
    await expect(page.locator("#timeline")).not_to_contain_text("after manager inbox")
    await page.set_viewport_size({"width": 375, "height": 812})
    assert await page.evaluate("document.body.scrollWidth <= innerWidth")


async def test_task_timing_counts_photos_posts_and_closed_turns_separately(studio, team):
    station, page, transport = studio
    task = "task_" + "d" * 32
    team["employees"].append({**team["employees"][0], "employee_id": "manipulation", "name": "Mia"})
    posts = [("manager", 0), ("manager", 4), ("manipulation", 29.7), ("manipulation", 34)]
    for index in range(11):
        at = 100 + 60 * index
        posts.extend([("manager", at), ("manipulation", at + (32 if index else 39.2))])
    posts.append(("manager", 800))

    async def inbox(resource, employee_id):
        return {
            "result": [
                {
                    "message_id": str(i),
                    "text": f"Check {task}",
                    "created_timestamp": 1000 + at,
                    "updated_timestamp": 1040.4 + at + (i % 3 - 1) * 20,
                    "message_status": "done",
                    "attachments": [{"key": f"photo{j % 10}.jpg"} for j in range(i, i + (2 if i < 6 else 1))],
                }
                for i, (recipient, at) in enumerate(posts)
                if recipient == employee_id
            ]
        }

    station.log("dashboard", "Manager message sent", "success", {"message_id": "0", "task_id": task})
    station.log("robot", "Stopped", "success", {"reason": "Operator stop", "task_id": task})
    transport.side_effect = inbox
    await open_all_events(page)
    station.team = team
    await page.locator(f'#events .task-link[title="{task}"]').first.click()
    progress = page.locator("#taskProgress")
    await expect(progress).to_contain_text("Snapshot · ")
    await expect(progress).to_contain_text("27 messages")
    await expect(progress).to_contain_text("10 distinct · 33 image mentions")
    await expect(progress).to_contain_text("Median message time")
    await expect(progress).to_contain_text("40.4 s")
    await expect(progress).to_contain_text("Operator stop")
    await expect(progress).to_contain_text("Hold unconfirmed")
    await expect(progress).not_to_contain_text("Completed")
    await page.get_by_role("button", name="Progress & timing").click()
    await expect(page.locator("#messageStats")).to_be_hidden()
    await progress.locator("summary").click()
    await expect(page.locator("#messageStats")).to_be_visible()
    await expect(page.locator("#timeline")).to_contain_text("Owner request · You → Sam Chen")
    await expect(page.locator("#timeline")).not_to_contain_text("after owner request")


async def test_role_only_history_uses_a_unique_verified_assignment(studio, team):
    station, page, transport = studio
    await station.controller.engage()
    task = assign_task(station)
    await station.controller.stop("Operator stop")
    station.board.comment(task, "learning", 3, "Record the result.")
    transport.side_effect = None
    transport.return_value = {"result": []}
    await page.get_by_role("link", name="Task Board").click()
    author = page.locator("#taskHistory .task-person").first
    await expect(author).to_have_text("Learning Specialist")
    team["employees"].append(
        {
            **team["employees"][0],
            "employee_id": "learner",
            "name": "Mai Reed",
            "title": "Learning Specialist",
            "specialty": "learning",
        }
    )
    await page.get_by_role("link", name="Setup").click()
    await page.locator("#verify").click()
    await expect(author).to_have_text("Mai Reed (Learning Specialist)")
    await expect(author).to_have_attribute("title", re.compile("Current team assignment"))
    team["duplicate_roles"].append("learning")
    await page.locator("#verify").click()
    await expect(author).to_have_text("Learning Specialist")


async def test_progress_times_only_measured_moves_on_this_ticket(studio, verified_lab, monkeypatch):
    station, page, _ = studio
    await station.controller.engage()
    start = "2026-12-01T15:"
    at = "00:00"
    monkeypatch.setattr("station.timestamp", lambda: start + at + "Z")
    task = assign_task(station)
    at = "00:06"
    station.log("mcp", "move_joint", "error", {"task_id": task})

    def record(action, began, outcome, **result):
        details = {"task_id": task, "started_at": start + began + "Z", "result": result}
        station.log("mcp", action, outcome, details)

    at = "00:40"
    record("move_joint", "00:39", "success", joint="wrist_roll", position=1.9, target=2)
    at = "02:20"
    group = {name: {"joint": name, "unit": "deg", "position": 10} for name in ("shoulder_pan", "wrist_flex")}
    record("move_joint_group", "02:15", "success", status="settled", results=group)
    at = "02:25"
    record("move_joint", "02:24", "contact", joint="gripper", position=35, target=20)
    await page.get_by_role("link", name="Task Board").click()
    await page.get_by_role("button", name="Progress & timing").click()
    await expect(page.locator("#moveTiming dd:first-of-type")).to_have_text(["Active", "40 s", "1 min 35 s"])
    await expect(page.locator("#latestResults")).to_contain_text("Check contact")
    await expect(page.locator("#latestResults .task-person")).to_contain_text("Manipulation Specialist")
    timeline = page.locator("#timeline > div")
    await expect(timeline.first).to_contain_text("Gripper · Contact")
    await expect(timeline.nth(1)).to_contain_text("Shoulder pan + Wrist flex · Success")
    await expect(timeline.last).to_contain_text("Movement · Error")


async def test_task_switch_ignores_late_inbox_result_and_limits_concurrent_loads(studio, team):
    station, page, transport = studio
    tasks = ["task_" + marker * 32 for marker in "ab"]
    for task in tasks:
        station.log("robot", "Stopped", "success", {"reason": "Operator stop", "task_id": task})
    for i in range(5):
        team["employees"].append({**team["employees"][0], "employee_id": str(i), "name": f"Joint {i}"})
    finish = asyncio.Event()
    started = asyncio.Event()

    async def inbox(resource, employee_id):
        first = not finish.is_set()
        if transport.await_count == 3:
            started.set()
        await finish.wait()
        return {
            "result": [
                {
                    "message_id": employee_id,
                    "text": tasks[0] if first else tasks[1],
                    "message_status": "done",
                    "created_timestamp": 100,
                }
            ]
        }

    transport.side_effect = inbox
    await open_all_events(page)
    station.team = team
    await page.locator(f'#events .task-link[title="{tasks[0]}"]').click()
    try:
        await asyncio.wait_for(started.wait(), 3)
        await open_all_events(page)
        await page.locator(f'#events .task-link[title="{tasks[1]}"]').click()
    finally:
        finish.set()
    await expect(page.locator("#taskProgress")).to_contain_text("6 messages")
    await expect(page.locator("#refreshTask")).to_be_enabled()
    await expect(page.locator("#taskInbox .message")).to_have_count(6)
    await expect(page.locator("#taskInbox")).not_to_contain_text(tasks[0])
    assert transport.await_count == 9


async def test_joint_events_link_opens_inspector_without_loading_tickets_or_tools(studio):
    station, page, transport = studio
    station.log("manual", "Joint check", "success", {"joint": "gripper"})
    requests = []
    page.on("request", lambda request: requests.append(request.url.split("/")[-1]))
    await page.locator("#testView").click()
    await page.locator("#jointEvents").click()
    await expect(page.locator("#allEvents #events")).to_contain_text("Joint check")
    await expect(page.locator("nav a[href='#inspector']")).to_have_attribute("aria-current", "page")
    await page.reload()
    await expect(page.locator("#allEvents #events")).to_contain_text("Joint check")
    assert "tasks" not in requests and "inspector" not in requests
    transport.assert_not_awaited()


async def test_board_views_share_one_scroll_height(studio, verified_lab):
    station, page, transport = studio
    await station.controller.engage()
    task = assign_task(station)
    messages = []
    for i in range(24):
        station.board.comment(task, "manipulation", i + 2, f"Observation {i}")
        station.log("mcp", "capture_view", "success", {"task_id": task})
        messages.append(
            {
                "message_id": str(i),
                "text": f"Review {task}",
                "created_timestamp": 1000 + i,
                "message_status": "done",
            }
        )

    async def inbox(resource, employee_id):
        return {"result": messages if employee_id == "manager" else []}

    transport.side_effect = inbox
    await page.get_by_role("link", name="Task Board").click()
    await expect(page.locator("#taskInbox .message")).to_have_count(len(messages))
    for width, height in [(1366, 900), (740, 680)]:
        await page.set_viewport_size({"width": width, "height": height})
        heights = set()
        for tab in await page.locator("#taskViews button").all():
            await tab.click()
            panel = page.locator("#" + await tab.get_attribute("aria-controls"))
            await expect(panel).to_be_visible()
            heights.add(await panel.evaluate("node => node.clientHeight"))
            assert await panel.evaluate("node => { node.scrollTop = 80; return node.scrollTop; }") == 80
        assert len(heights) == 1


async def test_board_shows_next_owner_and_live_updates_without_reloading_the_inbox(
    studio, verified_lab, mcp_client, monkeypatch
):
    station, page, transport = studio
    await station.controller.engage()
    task = assign_task(station)
    await page.get_by_role("link", name="Task Board").click()
    await expect(page.locator("#taskBrief .decision")).to_contain_text("Manipulation")
    await expect(page.locator("#ticketGrant")).to_have_text("Grant active")
    await expect(page.locator("#taskHistory")).to_be_visible()
    await expect(page.locator("#taskBrief dl")).to_be_visible()
    await expect(page.locator("#taskHistory .task-person")).to_have_text(
        ["manager (General Manager)", "manipulation (Manipulation Specialist)", "You"]
    )
    await page.locator("#taskBrief summary").click()
    await expect(page.locator("#taskBrief dl")).to_be_hidden()
    await expect(page.locator("#taskBrief")).to_contain_text("Measured joint positions match")
    await expect(page.locator("#taskBrief")).to_contain_text("Empty arm only")
    await expect(page.locator("#taskInbox")).to_contain_text("No matching messages")
    reads = transport.await_count
    note = (
        "Both pads visible. <img src=x>\n\n**[PLANNING STAMP]**\n\n- **Field A**\n- Compare both tips"
        "\n\n### [EXECUTION STAMP]\n\n`Field B` <script>bad()</script> [unsafe](file:///example)"
    )
    async with mcp_client(station) as client:
        await client.call("task_board", task_id=task, action="comment", version=2, note=note)
        entries = page.locator("#taskHistory > li")
        await expect(entries).to_have_count(3)
        await expect(entries.first).to_contain_text("Both pads visible. <img src=x>")
        await expect(page.locator("#taskHistory img")).to_have_count(0)
        await expect(page.locator("#taskBrief .decision")).to_contain_text("Manipulation")
        trace = page.locator("#taskHistory details")
        rendered = trace.locator(".markdown")
        await expect(rendered).to_be_hidden()
        await trace.locator("summary").click()
        await expect(rendered.locator("li strong")).to_have_text("Field A")
        await expect(rendered.locator("h3")).to_have_text("[EXECUTION STAMP]")
        await expect(rendered.locator("code")).to_have_text("Field B")
        await expect(rendered.locator("img, script, a")).to_have_count(0)
        await client.call(
            "task_board",
            task_id=task,
            action="update",
            version=3,
            note="Check the estimate independently.",
            owner="perception",
            next_action="Compare the jaw tips.",
        )
        await expect(page.locator("#taskStatus")).to_contain_text("In review")
        await expect(page.locator("#taskBrief .decision")).to_contain_text("Spatial Perception")
        await expect(entries.first).to_contain_text("Compare the jaw tips.")
        await expect(entries).to_have_count(4)
        await expect(entries.first.locator(".task-person")).to_have_text(
            ["manipulation (Manipulation Specialist)", "perception (Spatial Perception Specialist)"]
        )
        await expect(rendered).to_be_visible()
        await expect(page.locator("#taskBrief dl")).to_be_hidden()
        await page.locator("#taskBrief summary").press("Enter")
        await expect(page.locator("#taskBrief dl")).to_be_visible()
        assert transport.await_count == reads
    messages = page.get_by_role("button", name="Team messages", exact=True)
    await messages.press("Enter")
    await expect(page.locator("#taskMessages")).to_be_visible()
    await expect(page.locator("#taskHistory")).to_be_hidden()
    # If the last write is missing, grant loss still invalidates the displayed assignment
    monkeypatch.setattr(station.board, "revoked", lambda *args: None)
    await station.controller.stop("Revoke control")
    await expect(page.locator("#taskStatus")).to_contain_text("In review")
    await expect(page.locator("#taskId")).to_have_text(task)
    await expect(entries).to_have_count(4)
    await expect(page.locator("#ticketGrant")).to_have_text("Grant ended")
    await expect(messages).to_have_attribute("aria-pressed", "true")
    await page.get_by_role("button", name="History", exact=True).click()
    await expect(rendered).to_be_visible()
    await expect(page.locator("#activity").get_by_text("All events", exact=True)).to_have_count(0)
    await open_all_events(page)
    await expect(page.locator("#allEvents #events")).to_be_visible()
    await page.get_by_role("link", name="Task Board").click()
    await expect(page.locator("#taskId")).to_have_text(task)
    await expect(rendered).to_be_visible()
    await page.get_by_role("button", name="Event log").click()
    await expect(page.get_by_label("Task filter")).to_have_count(0)
    await expect(page.locator("#taskEvents")).to_be_visible()
    await expect(page.locator("#taskHistory")).to_be_hidden()


@pytest.mark.parametrize("verified", [True, False, None])
async def test_closed_ticket_reports_only_the_recorded_hold(studio, verified_lab, monkeypatch, verified):
    station, page, _ = studio
    arm = station.controller
    await arm.engage()
    task = arm.grant()
    station.board.open(task, "Check the final pose")

    def record(kind, action, outcome, details):
        if action == "Stopped":
            if verified is None:
                return
            hold = {**details["hold"], "simulated": False, "verified": verified, "readings_stale": not verified}
            details = {**details, "hold": hold}
        station.log(kind, action, outcome, details)

    with monkeypatch.context() as patch:
        patch.setattr(arm, "log", record)
        await station.board.close(task, "manager", 1, "Reviewed", "complete")
    await page.get_by_role("link", name="Task Board").click()
    await expect(page.locator("#taskStatus")).to_contain_text("Completed")
    await expect(page.locator("#taskProgress")).to_contain_text(
        "Hold verified" if verified else "Hold unconfirmed"
    )


async def test_task_card_separates_review_and_stop_reason_and_keeps_travel_units(studio, verified_lab):
    station, page, _ = studio
    await station.controller.engage()
    task = assign_task(station)
    station.board.measured(
        task,
        {
            "state_revision": 3,
            "results": {
                name: {
                    "joint": name,
                    "start_position": 20,
                    "position": position,
                    "unit": unit,
                    "outcome": "settled",
                }
                for name, position, unit in [("elbow_flex", 8.5, "deg"), ("gripper", 31, "%")]
            },
        },
    )
    await station.controller.stop(
        "elbow_flex did not track the group command (measured 123, expected 143 counts)"
    )
    await page.get_by_role("link", name="Task Board").click()
    brief = page.locator("#taskBrief")
    await expect(brief.locator(".decision")).to_contain_text("General Manager")
    await expect(brief.locator(".stop-reason")).to_contain_text(
        "Elbow flex did not track the group command (measured 123, expected 143 counts)"
    )
    await expect(brief.locator(".travel")).to_be_visible()
    await expect(page.locator("#latestResults")).to_contain_text("From task history")
    await expect(page.locator("#moveTiming")).not_to_contain_text("Time to first move")
    await expect(brief.locator(".travel strong")).to_have_text(["11.5°", "11 percentage points"])
    for width in (1366, 740, 320):
        await page.set_viewport_size({"width": width, "height": 840})
        assert await brief.evaluate("node => node.scrollWidth <= node.clientWidth")
        decision = await brief.locator(".decision").bounding_box()
        reason = await brief.locator(".stop-reason").bounding_box()
        assert (decision["y"] == reason["y"]) == (width == 1366)


async def test_board_switching_and_search_reject_late_history_and_preserve_the_objective(
    studio, verified_lab
):
    station, page, _ = studio
    await station.controller.engage()
    prior = station.controller.grant()
    station.board.open(prior, "Set down the sample.")
    summary = "Released the sample.\n[PLANNING STAMP]\nDetails\n[EXECUTION STAMP]\nVerified"
    await station.board.close(prior, "manager", 1, summary, "complete")
    task = station.controller.grant()
    objective = "Turn toward the marker. " + "x" * 500
    station.board.open(task, objective)
    await page.get_by_role("link", name="Task Board").click()
    await expect(page.locator("#tickets button")).to_have_count(2)
    await expect(page.locator("#taskBrief h2")).to_have_text(objective)
    await expect(page.locator("#taskHistory > li")).to_have_count(1)
    for width in (1366, 768, 320):
        await page.set_viewport_size({"width": width, "height": 840})
        assert await page.evaluate("document.body.scrollWidth <= innerWidth")
    await page.set_viewport_size({"width": 1366, "height": 900})
    ready, finish = asyncio.Event(), asyncio.Event()

    async def delay_history(route):
        response = await route.fetch()
        ready.set()
        await finish.wait()
        await route.fulfill(response=response)

    url = "**/api/task?id=" + prior
    await page.route(url, delay_history, times=1)
    search = page.get_by_role("searchbox", name="Find a task")
    try:
        await search.fill("SAMPLE")
        await expect(page.locator("#tickets button")).to_have_count(1)
        await page.locator("#tickets button").press("Enter")
        await asyncio.wait_for(ready.wait(), 5)
        await expect(page.locator("#taskBrief .decision p")).to_have_text("Released the sample.")
        await expect(page.locator("#taskStatus")).to_contain_text("Completed")
        await search.fill(task[5:13])
        await page.locator("#tickets button").click()
        await expect(page.locator("#taskHistory")).to_contain_text(objective)
        async with page.expect_response(url):
            finish.set()
    finally:
        finish.set()
    await expect(page.locator("#taskId")).to_have_text(task)
    await expect(page.locator("#taskHistory")).not_to_contain_text("Released the sample")
    await expect(page.locator("#taskHistory")).to_contain_text(objective)


async def test_task_history_across_team_inboxes(studio, team):
    station, page, transport = studio
    task = "task_" + "a" * 32
    team["employees"].append({**team["employees"][0], "employee_id": "pan", "name": "Li"})
    owner = {
        "message_id": "owner",
        "created_timestamp": 100,
        "message_status": "done",
        "text": f"Authorized robot task ID: {task}",
        "response": f"Delegated {task}.",
    }
    followup = {
        **owner,
        "message_id": "update",
        "created_timestamp": 300,
        "text": "Update",
        "sender_id": "pan",
    }
    instruction = {
        **owner,
        "message_id": "instruction",
        "sender_id": "manager",
        "created_timestamp": 200,
        "text": f"Check {task} <script>bad()</script>",
        "response": "Inspecting.",
    }
    pan_offline = False

    async def inbox(resource, **params):
        assert resource == "message"
        if params["employee_id"] == "pan":
            if pan_offline:
                raise RuntimeError("Inbox unavailable")
            return {"result": [instruction]}
        if "pagination_token" in params:
            return {"result": [owner]}
        unrelated = {**owner, "message_id": "other", "text": task + "0", "response": "Other task"}
        return {"result": [followup, unrelated], "pagination_token": "next"}

    transport.side_effect = inbox
    await page.evaluate("navigator.clipboard.writeText = async value => { window.copied = value; }")
    await page.get_by_role("link", name="AI Organization").click()
    await page.locator("#reader .message").first.locator("summary").click()
    await page.locator("#reader .task-link").press("Enter")
    await expect(page.locator("#taskId")).to_have_text(task)
    assert task not in page.url
    await page.locator("#copyTask").click()
    assert await page.evaluate("window.copied") == task
    await page.get_by_role("button", name="Team messages", exact=True).click()
    messages = page.locator("#taskInbox .message")
    await expect(messages).to_have_count(2)
    await expect(messages.first.locator(".handoff bdi")).to_have_text(["Li", "Sam Chen"])
    await expect(messages.last.locator(".handoff bdi")).to_have_text(["Sam Chen", "Li"])
    await expect(messages.first.locator(".reply .message-head")).to_contain_text("Response from Sam Chen")
    await expect(page.locator("#timeline")).to_contain_text("Li → Sam Chen")
    progress = page.locator("#taskProgress")
    await expect(progress).to_contain_text("Partial snapshot")
    await expect(page.locator("#taskInbox")).to_contain_text("Pages still to check · Sam Chen")
    await page.get_by_role("button", name="Search older messages").click()
    await expect(messages).to_have_count(3)
    await expect(progress).not_to_contain_text("Partial snapshot")
    await expect(messages.last).to_contain_text("Delegated")
    await expect(messages.last.locator(".handoff bdi")).to_have_text(["You", "Sam Chen"])
    assert transport.await_count == 4
    await page.set_viewport_size({"width": 320, "height": 760})
    assert await page.evaluate("document.body.scrollWidth <= innerWidth")
    pan_offline = True
    followup["response"] = f"Blocked on {task}"
    await page.locator("#refreshTask").click()
    await expect(messages.first).to_contain_text("Blocked on")
    await expect(page.locator("#taskInbox .warning")).to_contain_text("Could not load Li")
    await expect(progress).to_contain_text("Partial snapshot")
    await expect(progress).not_to_contain_text("3 messages")
    station.organization_disconnected = True
    await expect(page.locator("#taskMessages")).to_be_hidden()
    await expect(messages).to_have_count(0)


async def test_task_board_keeps_locally_saved_evidence_if_an_inbox_is_unavailable(studio, verified_lab):
    station, page, transport = studio
    await station.controller.engage()
    task = assign_task(station)
    await station.controller.stop("Test ended")
    await station.prepare_messages(
        [
            {
                "employee_id": "manager",
                "message_id": "review",
                "message_status": "done",
                "created_timestamp": 1,
                "updated_timestamp": 2,
                "text": "Compare the frames for " + task,
                "response": "**Settled** at the measured position.",
            }
        ]
    )
    transport.side_effect = RuntimeError("Unavailable")
    await page.get_by_role("link", name="Task Board").click()
    await page.get_by_role("button", name="Team messages", exact=True).click()
    await expect(page.locator("#taskInbox .message .reply .markdown strong")).to_have_text("Settled")
    await expect(page.locator("#taskInbox .warning")).to_contain_text("Could not load")
    await expect(page.locator("#taskProgress")).to_contain_text("Partial snapshot")


async def test_task_history_filters_local_events_without_polling_inboxes(studio, team):
    station, page, transport = studio
    task = "task_" + "a" * 32
    transport.side_effect = None
    transport.return_value = {"result": []}
    station.log(
        "mcp", "move_joint", "success", {"task_id": task, "joint": "wrist_roll", "target": 2, "position": 1.9}
    )
    preview = {
        "unit": "deg",
        "target": 3,
        "position": 2,
        "predicted_gripper_displacement_mm": {"x": 1, "y": 0, "z": -2},
    }
    station.log("mcp", "preview_joint_move", "success", {"active_task_id": task, "result": preview})
    station.log("mcp", "move_joint", "failed", {"task_id": "task_" + "b" * 32})
    await open_all_events(page)
    station.team = team
    await page.locator("#events").get_by_role("button", name="View task aaaaaaaa").click()
    await expect(page.locator("#events details")).to_have_count(2)
    await expect(page.locator("#events summary").first).to_contain_text("During task")
    await expect(page.locator("#events summary").first).to_contain_text(
        "Target 3° · Estimated ΔXYZ (1, 0, -2) mm"
    )
    await expect(page.locator("#events summary").first).not_to_contain_text("→")
    await expect(page.locator("#events summary").last).to_contain_text("2° → 1.9°")
    progress = page.locator("#taskProgress")
    await expect(progress).to_contain_text("Wrist roll · 1.9°")
    await expect(progress).to_contain_text("Hold unconfirmed")
    await page.locator("#jointFilter").select_option("elbow_flex")
    await expect(page.locator("#events .empty")).to_be_visible()
    await expect(progress).to_contain_text("Target 2°")
    await page.locator("#jointFilter").select_option("")
    await expect(page.locator("#taskInbox")).to_contain_text("No matching messages")
    station.log("mcp", "stop_motion", "success", {"active_task_id": task, "role": "manipulation"})
    await expect(page.locator("#events details")).to_have_count(3)
    await expect(page.locator("#events summary").first).to_contain_text("Emergency stop · Manipulation")
    await expect(progress).to_contain_text("Hold unconfirmed")
    await open_all_events(page)
    await expect(progress).to_be_hidden()
    await expect(page.locator("#allEvents #events details")).to_have_count(4)
    await page.get_by_role("link", name="Task Board").click()
    await expect(page.locator("#taskEvents #events details")).to_have_count(3)
    await expect(page.locator("#taskEvents #events")).not_to_contain_text("Failed")
    assert transport.await_count == 1


async def test_events_wait_for_pending_refresh_then_show_new_activity(studio):
    station, page, _ = studio
    requests = 0
    finish = asyncio.Event()

    async def activity(route):
        nonlocal requests
        requests += 1
        if requests == 1:
            await finish.wait()
            await route.fulfill(json=[])
        else:
            await route.continue_()

    await page.route("**/api/activity", activity)
    try:
        async with page.expect_request("**/api/activity"):
            await open_all_events(page)
        station.log("tunnel", "Tunnel stopped", "success", {})
        station.tunnel.url = ""
        await expect(page.locator("#tunnelStatus")).to_have_text("Tunnel off")
        assert requests == 1
    finally:
        finish.set()
    await expect(page.locator("#events summary")).to_contain_text("Tunnel stopped")
    assert requests == 2


async def test_open_tunnel_event_updates_in_place(studio):
    station, page, _ = studio
    station.tunnel.url = ""
    startup = station.log("tunnel", "Starting tunnel", "pending", {"provider": "cloudflare"})
    await open_all_events(page)
    row = page.locator("#events details")
    await expect(row.locator(".tag")).to_have_text("Pending")
    await row.locator("summary").click()
    station.tunnel.url = "https://example.trycloudflare.com"
    station.log("tunnel", "Tunnel ready", "success", {"url": station.tunnel.url}, pending=startup)
    await expect(row.locator(".tag")).to_have_text("Success")
    await expect(row).to_have_count(1)
    await expect(row.locator("pre")).to_be_visible()
    await expect(row.locator("pre")).to_contain_text(station.tunnel.url)
    await expect(page.locator('#outcome option[value="pending"]')).to_have_count(0)


async def test_setup_webcam_needs_no_organization_or_tunnel(studio):
    station, page, transport = studio
    station.settings = Settings()
    station.tunnel.url = ""
    await page.get_by_role("link", name="Setup").click()
    await expect(page.locator("#verification")).to_have_text("Local setup")
    await page.locator("#connect").click()
    await expect(page.locator("#verification")).to_have_text("Local controls ready")
    await expect(page.locator("#billing")).to_be_hidden()
    Organization.credits.assert_not_awaited()
    feed = page.locator("#liveChecks .check").filter(has_text="Camera feed")
    computer = feed.get_by_role("button", name="Computer camera")
    await expect(feed.get_by_role("button", name="Phone camera")).to_be_disabled()
    await expect(feed).to_contain_text("start a tunnel")
    await computer.click()
    await expect(feed.get_by_role("img", name="Ready")).to_be_visible()
    await expect(page.locator("#setup")).to_be_visible()
    await expect(page.locator("#source")).to_have_value("webcam")
    await expect(computer).to_be_hidden()
    await feed.get_by_role("button", name="Turn off camera").click()
    await expect(feed.get_by_role("img", name="Pending")).to_be_visible()
    await expect(page.locator("#source")).to_have_value("")
    await expect(computer).to_be_enabled()
    await next(iter(station.dashboards)).close(code=1001)
    await expect(page.locator("#offline")).to_be_visible()
    await expect(computer).to_be_hidden()
    transport.assert_not_awaited()


async def test_setup_and_camera_recovery(studio):
    station, page, transport = studio
    station.tunnel.url = ""
    await expect(page.locator("#tunnelStatus")).to_have_text("Tunnel off")
    await page.locator("#source").select_option("phone")
    await expect(page.locator("#modal")).to_contain_text("Setup → HTTPS tunnel and choose Start tunnel")
    await page.get_by_role("button", name="Open setup").click()
    transport.side_effect = RuntimeError("Check the owner API key")
    await page.locator("#verify").click()
    await expect(page.locator("#progress")).to_have_text("Check the owner API key")
    assert await page.locator("#send").is_disabled()
    station.tunnel.url = "https://new-lab.trycloudflare.com"
    await expect(page.locator("#hostname code")).to_have_text(station.tunnel.url)
    endpoint = page.locator("#checks .check").filter(has_text="HTTPS tunnel")
    await expect(endpoint).to_contain_text(station.tunnel.url + "/mcp")
    await expect(endpoint).to_contain_text(station.tunnel.url + "/camera")
    phone = page.locator("#liveChecks").get_by_role("button", name="Phone camera")
    await phone.click()
    await expect(page.locator("#modal img")).to_be_visible()
    await expect(page.locator("#source")).to_have_value("phone")
    await page.locator("#dismiss").click()
    await expect(page.locator("#setup")).to_be_visible()
    await expect(page.locator("#liveChecks")).to_contain_text("waiting for frames")
    previous = station.camera._code
    await phone.click()
    await expect(page.locator("#modal img")).to_be_visible()
    assert station.camera._code and station.camera._code != previous
    await page.locator("#dismiss").click()
    await page.locator('nav a[href="#control"]').click()
    await page.locator("#resume").click()
    await expect(page.locator("#modal img")).to_be_visible()
    assert "data:image/png;base64," in await page.locator("#modal img").get_attribute("src")
    assert station.camera._code and station.camera._code not in await page.content()
    assert all(event["action"] != "camera-off" for event in station.events)
    await page.locator("#dismiss").click()
    await page.locator("#source").select_option("")
    await expect(page.locator("#cameraStatus")).to_have_text("Camera off")


async def test_tunnel_preference_respects_availability_and_manual_selection(studio, monkeypatch):
    station, page, _ = studio
    station.tunnel.url = ""
    station.tunnel.provider = "hostc"
    available = {"cloudflare": True, "hostc": True}
    monkeypatch.setattr("server.tunnel_providers", lambda: available)
    monkeypatch.setattr(station.tunnel, "start", AsyncMock())
    await page.reload()
    await page.get_by_role("link", name="Setup").click()
    hostc = page.get_by_role("radio", name=re.compile("hostc"))
    cloudflare = page.get_by_role("radio", name=re.compile("Cloudflare"))
    await expect(hostc).to_be_checked()
    await cloudflare.check()
    await expect(page.locator("#checkProviders")).to_be_hidden()
    await page.get_by_role("link", name="Robot Control").click()
    async with page.expect_response("**/api/tunnel-providers"):
        await page.get_by_role("link", name="Setup").click()
    await expect(cloudflare).to_be_checked()
    available["hostc"] = False
    await page.reload()
    await expect(cloudflare).to_be_checked()
    await expect(hostc).to_be_disabled()
    station.tunnel.start.assert_not_awaited()


async def test_select_installed_tunnel_copy_commands_and_change_providers(studio, monkeypatch):
    station, page, _ = studio
    bridge = station.tunnel
    bridge.url = ""
    available = {"cloudflare": False, "hostc": False}
    monkeypatch.setattr("server.tunnel_providers", lambda: available)
    instructions = {
        "cloudflare": {"command": "brew install cloudflared", "url": "https://developers.cloudflare.com/"},
        "hostc": {"command": "brew install node", "url": "https://nodejs.org/"},
    }
    monkeypatch.setattr("server.tunnel_installation", lambda: instructions)

    async def start(provider):
        bridge.provider = provider
        bridge.url = "https://demo.hostc.app" if provider == "hostc" else "https://demo.trycloudflare.com"

    monkeypatch.setattr(bridge, "start", AsyncMock(side_effect=start))
    monkeypatch.setattr(bridge, "stop", bridge._offline)
    await page.evaluate("navigator.clipboard.writeText = async value => { window.copied = value; }")
    await page.get_by_role("link", name="Setup").click()
    button = page.locator("#tunnel")
    refresh = page.locator("#checkProviders")
    hostc = page.get_by_role("radio", name=re.compile("hostc"))
    cloudflare = page.get_by_role("radio", name=re.compile("Cloudflare"))
    await expect(button).to_be_disabled()
    for name, command in (("cloudflared", "brew install cloudflared"), ("Node.js", "brew install node")):
        await page.get_by_role("button", name=f"Copy {name} install command").click()
        assert await page.evaluate("window.copied") == command
    await page.set_viewport_size({"width": 375, "height": 812})
    assert await page.evaluate("document.body.scrollWidth <= innerWidth")
    instructions["cloudflare"]["command"] = ""
    available["hostc"] = True
    await refresh.click()
    await expect(hostc).to_be_checked()
    await expect(cloudflare).to_be_disabled()
    await expect(page.locator("#installHostc")).to_be_hidden()
    await expect(page.locator("#installCloudflare a")).to_have_attribute(
        "href", instructions["cloudflare"]["url"]
    )
    await expect(page.locator("#installCloudflare button")).to_be_hidden()
    await expect(page.locator("#tunnelHint")).to_contain_text("npx")
    await button.click()
    await expect(page.locator("#hostname code")).to_have_text("https://demo.hostc.app")
    await expect(hostc).to_be_disabled()
    bridge.start.assert_awaited_once_with("hostc")
    assert Settings.load().tunnel_provider == "hostc"
    # A running helper can outlive the terminal that had npx on PATH
    available["hostc"] = False
    await page.reload()
    await expect(page.locator("#tunnelBadge")).to_have_text("Connected")
    endpoint = page.get_by_role("article", name="HTTPS tunnel")
    await expect(endpoint).to_contain_text("Stop tunnel to close the link")
    await expect(endpoint).to_contain_text("add comments after motion ends")
    await expect(page.locator("#tunnelHint")).to_contain_text("automatically on restart")
    await expect(button).to_have_text("Stop tunnel")
    await button.click()
    await expect(button).to_be_disabled()
    available["hostc"] = True
    await refresh.click()
    await expect(hostc).to_be_enabled()
    available["cloudflare"] = True
    await refresh.click()
    await expect(page.locator("#installs")).to_be_hidden()
    await expect(refresh).to_be_hidden()
    await hostc.press("ArrowLeft")
    await expect(cloudflare).to_be_checked()
    await button.click()
    await expect(page.locator("#hostname code")).to_have_text("https://demo.trycloudflare.com")
    bridge.start.assert_awaited_with("cloudflare")
    assert Settings.load().tunnel_provider == "cloudflare"


async def test_drag_previews_without_submitting_until_release(studio):
    station, page, _ = studio
    await page.locator("#motors").click()
    slider = page.locator("#axis-shoulder_pan")
    await expect(slider).to_be_enabled()
    revision = station.controller.state()["state_revision"]
    box = await slider.bounding_box()
    x = box["x"] + box["width"] / 2
    y = box["y"] + box["height"] / 2
    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x + 14, y, steps=5)
    await expect(page.locator("#axes .goal").first).to_contain_text("→")
    assert station.controller.state()["state_revision"] == revision
    await page.mouse.up()
    await expect(slider).to_be_disabled()
    await expect(slider).to_be_enabled()
    assert station.controller.state()["joints"]["shoulder_pan"]["position"] > 1


async def test_arm_view_tracks_the_follower_and_orbits_without_motion(studio):
    station, page, _ = studio
    diagram = page.locator("#arm")
    await expect(page.locator("#armHint")).to_have_text("Drag to rotate")
    initial = station.controller.state()
    assert await diagram.evaluate("el => el.height === el.clientHeight * devicePixelRatio")

    async def settled_frame():
        # The WebGL canvas can still be painting after a keyboard or pointer event
        async with asyncio.timeout(5):
            previous = await diagram.screenshot()
            while (current := await diagram.screenshot()) != previous:
                previous = current
            return current

    neutral = await settled_frame()
    await diagram.press("ArrowLeft")
    assert await settled_frame() != neutral
    await diagram.press("Home")
    await page.mouse.move(0, 0)
    assert await settled_frame() == neutral

    box = await diagram.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x + 100, y + 20, steps=4)
    await page.mouse.up()
    assert await settled_frame() != neutral
    await diagram.dblclick()
    assert await settled_frame() == neutral
    assert station.controller.state() == initial

    await page.locator("#motors").click()
    plus = page.get_by_label("Increase Gripper")
    await expect(plus).to_be_enabled()
    # Connection status can resize the canvas. Compare highlights on the same layout.
    await page.mouse.move(0, 0)
    neutral = await settled_frame()
    await plus.hover()
    await expect(page.locator(".axis.moving")).to_have_count(0)
    assert await settled_frame() != neutral
    await plus.focus()
    await page.mouse.move(0, 0)
    assert await settled_frame() == neutral
    await plus.click()
    await page.mouse.move(0, 0)
    await expect(page.locator("#axis-gripper")).to_have_value("55")
    assert await settled_frame() != neutral


async def test_motion_takes_priority_over_hover_until_idle(studio, monkeypatch):
    station, page, _ = studio
    diagram = page.locator("#arm")
    await expect(page.locator("#armHint")).to_have_text("Drag to rotate")
    await page.locator("#motors").click()
    await expect(page.locator("#axis-wrist_roll")).to_be_enabled()

    # Hold the simulated pose steady so only a change of highlight can change the pixels
    resume = asyncio.Event()
    write = station.controller._write

    async def wait_for_hover(values):
        await resume.wait()
        await write(values)

    monkeypatch.setattr(station.controller, "_write", wait_for_hover)
    await page.get_by_label("Increase Wrist roll").click()
    try:
        await expect(page.locator(".axis.moving label")).to_have_text("Wrist roll")
        moving = await diagram.screenshot()
        await page.locator("#axis-elbow_flex").hover()
        assert await diagram.screenshot() == moving
    finally:
        resume.set()
    await expect(page.locator(".axis.moving")).to_have_count(0)
    preview = await diagram.screenshot()
    await page.mouse.move(0, 0)
    assert await diagram.screenshot() != preview
    await page.locator("#axis-elbow_flex").hover()
    assert await diagram.screenshot() == preview


async def test_arm_setup_discovers_usb_and_connects_without_credentials(studio, monkeypatch):
    station, page, transport = studio
    await station.controller.disconnect()
    monkeypatch.setattr(station.controller, "simulated", False)
    open_arm = station.controller.connect

    async def open_simulator(port, robot_id):
        station.controller.simulated = True
        await open_arm(port, robot_id)

    connect = AsyncMock(side_effect=open_simulator)
    monkeypatch.setattr(station.controller, "connect", connect)
    station.settings = Settings()
    station.tunnel.url = ""
    devices = {"ports": [], "robot_ids": ["desk"]}
    monkeypatch.setattr("server.discover_arm", lambda: devices)
    await page.reload()
    await page.locator("#motors").click()
    await expect(page.locator("#discovery")).to_contain_text("No ports")
    await expect(page.locator("#calibrations")).to_have_value("desk")
    await expect(page.locator(".chat")).to_be_hidden()
    await page.locator("#connect").click()
    connect.assert_not_awaited()
    devices["ports"] = ["/dev/tty.usbmodem1", "/dev/tty.usbmodem2"]
    await page.locator("#scan").click()
    await expect(page.locator("#discovery")).to_contain_text("2 serial ports")
    await expect(page.locator("#ports")).to_have_value("")
    await page.locator("#ports").select_option("/dev/tty.usbmodem2")
    await page.locator("#saveArm").click()
    await expect(page.locator("#toast")).to_have_text("Arm settings saved.")
    connect.assert_not_awaited()
    await page.reload()
    await expect(page.locator("#ports")).to_have_value("/dev/tty.usbmodem2")
    async with page.expect_response("**/api/connect"):
        await page.locator("#connect").click()
        await page.locator("#modalActions .primary").click()
    await expect(page.locator("#setup")).to_be_visible()
    connect.assert_awaited_once_with("/dev/tty.usbmodem2", "desk")
    assert station.controller.state()["engaged"]
    await station.controller.release()
    await station.controller.disconnect()
    station.controller.simulated = False
    connect.reset_mock()
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    await page.reload()
    await expect(page.locator("#motors")).to_have_text("Connect arm")
    async with page.expect_response("**/api/connect"):
        await page.locator("#motors").click()
        await page.locator("#modalActions .primary").click()
    await expect(page.locator("#control")).to_be_visible()
    assert station.controller.state()["engaged"]
    connect.assert_awaited_once_with("/dev/tty.usbmodem2", "desk")
    transport.assert_not_awaited()


@pytest.mark.parametrize("setup", [False, True])
async def test_connect_and_engage_with_one_confirmation(studio, monkeypatch, setup):
    station, page, transport = studio
    arm = station.controller
    await arm.disconnect()
    station.settings = Settings(port="/dev/test", robot_id="desk")
    # Exercise the physical confirmation UI while keeping all motor operations simulated
    state = station.state
    monkeypatch.setattr(station, "state", lambda: {**state(), "simulated": False})
    first_read = asyncio.Event()

    async def sample(**kwargs):
        await first_read.wait()

    monkeypatch.setattr(arm, "_sample", sample)
    await expect(page.locator("#model")).to_have_text("Follower")
    if setup:
        devices = {"ports": ["/dev/test"], "robot_ids": ["desk"]}
        await page.route("**/api/devices", lambda route: route.fulfill(json=devices))
        await page.get_by_role("link", name="Setup").click()
    else:
        await page.set_viewport_size({"width": 375, "height": 667})
    connect = page.locator("#connect" if setup else "#motors")
    await connect.click()
    await expect(page.locator("#modalTitle")).to_have_text("Connect and engage motors?")
    await page.get_by_role("button", name="Cancel").click()
    assert not arm.state()["connected"] and not arm.state()["engaged"]
    try:
        await connect.click()
        await page.locator("#modalActions .primary").click()
        await expect(page.locator("#mode")).to_have_text("Checking arm…")
        await expect(connect).to_be_disabled()
        await expect(connect).to_have_attribute("aria-busy", "true")
        assert not arm.state()["engaged"]
    finally:
        first_read.set()
    await expect(connect).to_have_text("Disconnect arm")
    await expect(page.locator("#mode")).to_have_text("Manual mode")
    assert arm.state()["engaged"] and not arm.active_task_id
    await connect.click()
    await page.locator("#modalActions .primary").click()
    await expect(page.locator("#mode")).to_have_text("Arm offline")
    assert not arm.state()["engaged"] and not arm.state()["connected"]
    transport.assert_not_awaited()


async def test_simulated_arm_stays_in_setup_until_user_navigates(studio):
    station, page, _ = studio
    await page.get_by_role("link", name="Setup").click()
    await page.locator("#setup").get_by_role("button", name="Start simulation", exact=True).click()
    await expect(page.locator("#connect")).to_have_text("Disconnect arm")
    await expect(page.locator("#setup")).to_be_visible()
    await expect(page.locator("#armSettings a")).to_have_count(0)
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    await expect(page.locator("#control")).to_be_visible()
    await expect(page.locator("#motors")).to_have_text("Disconnect arm")
    await expect(page.locator("#mode")).to_have_text("Manual mode")


async def test_setup_disconnect_releases_motors_without_leaving_card(studio):
    station, page, _ = studio
    await page.get_by_role("link", name="Setup").click()
    connect = page.locator("#connect")
    await expect(connect).to_have_text("Start simulation")
    await connect.click()
    await expect(connect).to_have_text("Disconnect arm")
    await expect(page.locator("#motorStatus")).to_have_text("All six motors engaged.")
    await connect.click()
    await page.get_by_role("button", name="Cancel").click()
    assert station.controller.state()["engaged"]

    await page.set_viewport_size({"width": 320, "height": 812})
    await connect.click()
    await page.locator("#modalActions").get_by_text("Release and disconnect").click()
    await expect(connect).to_have_text("Start simulation")
    assert await page.locator("#armSettings").evaluate("form => form.scrollWidth <= form.clientWidth")
    assert not station.controller.state()["connected"] and not station.controller.state()["engaged"]


async def test_home_connect_uses_saved_settings_and_shows_errors_in_setup(studio, monkeypatch):
    station, page, transport = studio
    await station.controller.disconnect()
    monkeypatch.setattr(station.controller, "simulated", False)
    connect = AsyncMock(side_effect=RuntimeError("Check the USB cable"))
    monkeypatch.setattr(station.controller, "connect", connect)
    monkeypatch.setattr("server.discover_arm", lambda: {"ports": ["/dev/test"], "robot_ids": ["desk"]})
    station.settings = Settings(port="/dev/test", robot_id="desk")
    await page.reload()
    await expect(page.locator("#motors")).to_have_text("Connect arm")
    await page.locator("#motors").click()
    await page.locator("#modalActions .primary").click()
    await expect(page.locator("#armError")).to_have_text("Check the USB cable")
    await expect(page.locator("#armError")).to_be_visible()
    await expect(page.locator("#ports")).to_have_value("/dev/test")
    connect.assert_awaited_once_with("/dev/test", "desk")
    transport.assert_not_awaited()


async def test_all_six_as_first_selection_waits_for_verified_engagement(studio, monkeypatch):
    station, page, transport = studio
    arm = station.controller
    write = arm._write
    ready = asyncio.Event()
    finish = asyncio.Event()

    async def slow_engagement(values):
        if len(values) == 6:
            ready.set()
            await finish.wait()
        await write(values)

    monkeypatch.setattr(arm, "_write", slow_engagement)
    await page.locator("#testView").click()
    choice = page.locator("#testChoice")
    await choice.select_option("all")
    run = page.locator("#runTest")
    await expect(run).to_be_disabled()
    await page.locator("#motors").click()
    try:
        await asyncio.wait_for(ready.wait(), timeout=3)
        await expect(page.locator("#testStatus")).to_contain_text("Verifying motor state")
        await expect(run).to_be_disabled()
    finally:
        finish.set()
    await expect(choice).to_have_value("all")
    await expect(page.locator("#testStatus")).to_contain_text("Ready to test all six joints")
    await expect(run).to_be_enabled()
    await run.click()
    await expect(page.locator("#modalTitle")).to_have_text("Test all six joints?")
    async with page.expect_request("**/api/test-joints") as request:
        await page.get_by_role("button", name="Start test").click()
    assert (await request.value).post_data_json["joint"] == "all"
    await expect(page.locator("#testStatus")).to_contain_text("1 of 6")
    await expect(page.locator("#testStatus")).to_contain_text("All six joints passed", timeout=35000)
    await expect(page.locator("#measurements .success")).to_have_count(6)
    assert [result["joint"] for result in arm.joint_test["results"]] == list(JOINTS)
    await expect(run).to_be_enabled()
    transport.assert_not_awaited()


async def test_joint_panel_checks_returns_and_interrupts_sequence(studio):
    station, page, transport = studio
    station.settings = Settings()
    station.tunnel.url = ""
    await page.locator("#testView").click()
    run = page.locator("#runTest")
    await expect(run).to_be_disabled()
    await page.locator("#motors").click()
    await page.locator("#testChoice").select_option("gripper")
    await run.click()
    await page.get_by_role("button", name="Cancel").click()
    assert station.controller.joint_test is None
    await run.click()
    await page.get_by_role("button", name="Start test").click()
    await expect(page.locator("#testStatus")).to_contain_text("Gripper passed")
    row = page.locator("#measurements tr").last
    assert await row.locator("td").all_text_contents() == ["Gripper", "2000", "2112", "2000", "Passed"]
    await page.locator("#testChoice").select_option("all")
    await run.click()
    await page.get_by_role("button", name="Start test").click()
    await expect(page.locator("#testStatus")).to_contain_text("1 of 6")
    await expect(page.locator("#motors")).to_be_disabled()
    await expect(page.locator("#connect")).to_be_disabled()
    await page.get_by_role("button", name="Stop test").click()
    await expect(page.locator("#testStatus")).to_contain_text("Stopped")
    assert station.controller.joint_test["results"] == []
    assert station.controller.state()["mode"] == "manual"
    await page.locator("#manualView").click()
    await expect(page.locator("#axis-gripper")).to_be_enabled()
    transport.assert_not_awaited()


async def test_shoulder_fault_recovery_is_local_and_never_resumes_motion(studio, monkeypatch):
    station, page, transport = studio
    station.settings = Settings()
    station.tunnel.url = ""
    await page.locator("#testView").click()
    await page.locator("#motors").click()
    await page.locator("#testChoice").select_option("shoulder_lift")
    run = page.locator("#runTest")
    await expect(run).to_be_enabled()
    stall = AsyncMock()
    monkeypatch.setattr(station.controller, "_write", stall)
    finish_hold = asyncio.Event()
    hold = station.controller._hold

    async def delayed_hold():
        await finish_hold.wait()
        return await hold()

    monkeypatch.setattr(station.controller, "_hold", delayed_hold)
    await run.click()
    await page.get_by_role("button", name="Start test").click()
    recover = page.locator("#recover")
    try:
        await expect(recover).to_have_text("Checking arm…")
        await expect(recover).to_be_disabled()
    finally:
        finish_hold.set()
    await expect(page.locator("#fault")).to_contain_text("Shoulder lift is not tracking")
    await expect(page.locator("#testStatus")).to_contain_text("Failed · Outbound")
    await expect(page.locator("#toast")).to_be_hidden()
    assert await page.evaluate("""document.querySelector('#fault').getBoundingClientRect().top >=
        document.querySelector('header').getBoundingClientRect().bottom""")
    await expect(run).to_be_disabled()
    await expect(page.locator("#mode")).to_have_text("Motion locked")
    calls = stall.await_count
    await page.locator("#stop").click()
    await expect(page.locator("#toast")).to_contain_text("Hold unconfirmed")
    await page.locator("#telemetry summary").click()
    await expect(page.locator("#sensors tr").nth(1)).to_contain_text("On")
    await page.set_viewport_size({"width": 390, "height": 844})
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await expect(page.locator("#stale")).to_be_hidden()
    await expect(recover).to_have_text("Disconnect arm")
    await expect(page.locator("#connect")).to_be_enabled()
    await recover.click(delay=320)
    await expect(page.locator("#modalTitle")).to_have_text("Disconnect arm?")
    station.controller._fault += " — hold unconfirmed"
    await expect(page.locator("#faultReason")).to_contain_text("hold unconfirmed")
    await expect(page.locator("#modal")).to_be_visible()
    await page.get_by_role("button", name="Cancel").click()
    assert station.controller.state()["engaged"]
    await recover.click()
    await page.locator("#modalActions .primary").click()
    await expect(page.locator("#fault")).to_be_hidden()
    await expect(page.locator("#mode")).to_have_text("Arm offline")
    await expect(page.locator("#sensors tr").nth(1)).to_contain_text("Off")
    await expect(run).to_be_disabled()
    assert station.controller.joint_test is None
    assert stall.await_count == calls
    await page.locator("#motors").click()
    await expect(run).to_be_enabled()
    transport.assert_not_awaited()


@pytest.mark.parametrize("create", [False, True])
async def test_connect_organization_while_arm_is_offline(studio, create):
    station, page, transport = studio
    station.settings = Settings(port="/dev/tty.usbmodem1", robot_id="desk")
    await station.controller.disconnect()
    station.tunnel.url = ""

    created = []
    name = "Robot Arm Operations" if create else "Test team"

    async def discover(resource, body=None, **params):
        if resource == "organization":
            record = {"manager_employee_id": "manager", "organization_id": "test", "name": name}
            if body is not None:
                created.append(body)
                return record
            if not params.get("organization_id"):
                assert params == {"limit": 100}
                return {
                    "result": [] if create else [{"organization_id": "unused", "name": "Other team"}, record]
                }
            assert params["organization_id"] == "test"
            return record
        if resource == "employee" and params.get("employee_id") == "manager":
            return {
                "employee_id": "manager",
                "organization_id": "test",
                "role": "Coordinate",
                "role_version": 1,
                "name": "Morgan",
                "title": "Manager",
                "employee_tools": [],
            }
        assert resource in ("employee", "playbook")
        return {"result": []}

    transport.side_effect = discover
    await page.reload()
    await page.locator('nav a[href="#setup"]').click()
    picker = page.locator('[name="organization_id"]')
    key = page.get_by_label("User API key")
    await expect(picker).to_be_hidden()
    await expect(page.locator("#getKey")).to_be_visible()
    await expect(page.locator("#getKey")).to_have_attribute(
        "href", re.compile(r"/api/README.md#1-create-an-account-and-sign-in$")
    )
    await expect(page.locator("#orgBadge")).to_have_text("Not connected")
    await expect(page.get_by_role("heading", name="Operation readiness")).to_be_visible()
    await expect(page.locator("#checks .check")).to_have_count(9)
    assert set(await page.locator("#checks .check h3").all_text_contents()) == {
        "Organization",
        "Follower connection",
        "Motor engagement",
        "Gripper contact",
        "HTTPS tunnel",
        "Camera feed",
        "Robotics playbooks",
        "Manager role and tools",
        "Specialist roles and tools",
    }
    await expect(page.locator("#checks").get_by_role("img", name="Pending")).to_have_count(9)
    await expect(page.locator("#verify")).to_be_disabled()
    transport.assert_not_awaited()
    await expect(page.locator("#orgHint")).to_contain_text("local/.config")
    await key.fill("fake-owner-token")
    Organization.credits.return_value = 327
    await page.get_by_role("button", name="List organizations").click()
    if create:
        await expect(page.get_by_label("Organization name")).to_have_value(name)
        await expect(page.locator("#manageKeys")).to_be_hidden()
        await expect(page.get_by_label("OpenAI API key")).to_have_count(0)
        await page.get_by_role("button", name="Create and connect").click()
    else:
        await expect(picker).to_have_value("")
        await page.get_by_role("button", name="Create organization").click()
        await page.get_by_role("button", name="Choose existing").click()
        await picker.select_option("test")
        await page.locator("#connectOrg").click()
    await expect(page.locator("#orgBadge")).to_have_text("Connected")
    await expect(page.locator("#checks")).to_contain_text(name)
    await expect(page.locator("#getKey")).to_be_hidden()
    await expect(page.locator("#activeTeam")).to_contain_text(name)
    await expect(page.locator("#manageKeys")).to_be_enabled()
    await expect(page.locator("#balance")).to_have_text("327 credits left")
    await expect(page.locator("#connectOrg")).to_have_text("Disconnect organization")
    await expect(page.locator("#verification")).to_have_text("Unchecked")
    await expect(page.locator("#progress")).to_contain_text("Verify setup")
    assert [call.args[0] for call in transport.await_args_list] == ["organization"] * (3 if create else 2)
    endpoint = page.get_by_role("article", name="HTTPS tunnel")
    await expect(endpoint.get_by_role("button", name="Start tunnel")).to_be_visible()
    check = page.locator("#checks .check").filter(has_text="HTTPS tunnel")
    await expect(check).to_contain_text("Start tunnel")
    await expect(check.get_by_role("button")).to_have_count(0)
    await expect(picker).to_have_value("test")
    await expect(key).to_have_value("")
    assert created == ([{"name": name}] if create else [])
    assert "fake-owner-token" not in str(station.events)
    await expect(page.locator("#armBadge")).to_have_text("Offline")
    assert station.settings.robot_id == "desk" and station.settings.port == "/dev/tty.usbmodem1"
    assert not station.controller.state()["connected"]
    assert not station.tunnel.url
    original = station.settings.robot_key
    if create:
        station.settings = Settings.load()
        await page.reload()
    await expect(key).to_have_value("")
    await expect(key).to_have_attribute("placeholder", "••••••••")
    await expect(key).not_to_be_editable()
    button = page.locator("#connectOrg")
    await expect(button).to_have_text("Disconnect organization")
    transport.reset_mock()
    await button.click()
    await expect(button).to_have_text("Connect organization")
    await expect(page.locator("#billing")).to_be_hidden()
    await expect(page.locator("#orgBadge")).to_have_text("Not connected")
    await expect(page.locator(".checks")).to_be_visible()
    await expect(page.locator("#verify")).to_be_disabled()
    await expect(picker).to_be_enabled()
    await expect(picker).to_have_value("test")
    await expect(picker.locator("option:checked")).to_contain_text(name)
    if not create:
        await expect(picker.locator('option[value="unused"]')).to_have_count(1)
    await expect(key).to_be_editable()
    await expect(key).to_have_value("")
    await expect(key).to_have_attribute("placeholder", "••••••••")
    await page.get_by_role("link", name="AI Organization").click()
    await expect(page.locator("#reader")).to_contain_text("Connect your organization")
    transport.assert_not_awaited()
    await page.locator("#refreshOrg").click()
    Organization.credits.return_value = 125
    async with page.expect_request("**/api/settings") as reconnect:
        await button.click()
    assert (await reconnect.value).post_data_json == {"owner_key": "", "organization_id": "test"}
    await expect(page.locator("#balance")).to_have_text("125 credits left")
    await expect(button).to_have_text("Disconnect organization")
    await expect(page.locator("#orgBadge")).to_have_text("Connected")
    assert station.settings.robot_key == original
    assert station.settings.owner_key == "fake-owner-token"
    assert "fake-owner-token" not in await page.content()
    transport.assert_awaited_once_with("organization", organization_id="test")
    await page.locator("#verify").click()
    await expect(page.locator("#verification")).to_have_text("Needs attention")
    await expect(page.locator("#compareTemplates")).to_be_enabled()
    assert all(call.args[0] != "message" for call in transport.await_args_list)
    await page.get_by_role("button", name="Clear saved connection").click()
    await expect(page.locator("#modalBody")).to_contain_text("Local history stays on this computer")
    await page.locator("#modalActions").get_by_text("Cancel").click()
    assert Settings.load().robot_key == original
    await page.locator("#forgetOrg").click()
    await page.locator("#modalActions").get_by_text("Clear saved connection").click()
    await expect(page.locator("#orgBadge")).to_have_text("Not connected")
    await expect(page.locator("#orgHint")).to_contain_text("local/.config")
    await expect(page.locator(".checks")).to_be_visible()
    await expect(page.locator("#verify")).to_be_disabled()
    await expect(key).to_have_attribute("placeholder", "Paste your Prompt Functions key")
    assert not Settings.load().owner_key and Settings.load().robot_key != original


async def test_verify_setup_stays_disabled_across_live_updates_and_allows_retry(studio, team):
    station, page, _ = studio
    await page.get_by_role("link", name="Setup").click()
    verify = page.locator("#verify")
    finish = asyncio.Event()

    async def delayed_failure():
        await finish.wait()
        raise RuntimeError("Team check failed")

    station.verify.side_effect = delayed_failure
    try:
        # Read the disabled state in the same turn as the click, before any live update
        assert await verify.evaluate("button => { button.click(); return button.disabled; }")
        await expect(page.locator("#verification")).to_have_text("Checking…")
        station.organization_name = team["name"]
        await expect(page.locator("#activeTeam")).to_contain_text(team["name"])
        await expect(verify).to_be_disabled()
        await expect(verify).to_have_attribute("aria-busy", "true")
        assert await verify.evaluate("b => getComputedStyle(b, '::before').animationName === 'spin'")
    finally:
        finish.set()
    await expect(page.locator("#progress")).to_have_text("Team check failed")
    await expect(verify).not_to_have_attribute("aria-busy", "true")
    await expect(verify).to_be_enabled()
    station.verify.side_effect = None
    await verify.click()
    await expect(page.locator("#progress")).to_contain_text("Team checked at")
    await expect(verify).to_be_enabled()
    assert station.verify.await_count == 2


async def test_connect_defers_team_checks_and_inbox_until_needed(studio, verified_lab):
    _, page, transport = studio
    connect = page.locator("#connectOrg")
    await connect.click()
    await expect(connect).to_have_text("Connect organization")
    started, finish = asyncio.Event(), asyncio.Event()
    service = transport.side_effect

    async def slow_checks(resource, body=None, **params):
        if resource == "playbook":
            started.set()
            await finish.wait()
        return await service(resource, body, **params)

    transport.reset_mock()
    transport.side_effect = slow_checks
    try:
        await connect.click()
        await expect(page.locator("#orgBadge")).to_have_text("Connected")
        await expect(connect).to_be_enabled()
        transport.assert_awaited_once_with("organization", organization_id="test")
        await page.get_by_role("link", name="Robot Control", exact=True).click()
        await expect(page.locator("#controlInbox")).to_contain_text("No messages yet.")
        assert not started.is_set()
        await page.locator("#motors").click()
        await asyncio.wait_for(started.wait(), 3)
        await expect(page.locator("#send")).to_be_disabled()
        await page.get_by_role("link", name="Setup").click()
        await expect(page.locator("#progress")).to_contain_text("Checking employees")
        await expect(page.locator("#verify")).to_be_disabled()
    finally:
        finish.set()
    await expect(page.locator("#verification")).to_have_text("Motion ready")
    await expect(page.locator("#verify")).to_be_enabled()
    resources = [call.args[0] for call in transport.await_args_list]
    assert resources.count("playbook") == 1 + len(PLAYBOOKS)
    assert resources.count("message") == 1
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    await expect(page.locator("#send")).to_be_enabled()


async def test_delayed_team_check_cannot_restore_a_disconnected_organization(studio, team):
    station, page, transport = studio
    started, finish = asyncio.Event(), asyncio.Event()

    async def delayed():
        started.set()
        await finish.wait()
        return team

    station.verify.side_effect = delayed
    await page.get_by_role("link", name="AI Organization").click()
    try:
        await asyncio.wait_for(started.wait(), 3)
        await expect(page.locator("#reader")).to_contain_text("Checking employees")
        await expect(page.locator("#verify")).to_be_disabled()
        await expect(page.locator("#refreshOrg")).to_be_disabled()
        await expect(page.locator("#refreshOrg")).to_have_attribute("aria-busy", "true")
        station.organization_disconnected = True
        await expect(page.locator("#reader")).to_contain_text("Connect your organization")
    finally:
        finish.set()
    await expect(page.locator("#refreshOrg")).to_be_enabled()
    await expect(page.locator("#refreshOrg")).not_to_have_attribute("aria-busy", "true")
    await expect(page.locator("#refreshOrg")).to_have_text("Connect organization")
    await expect(page.locator("#verify")).to_be_disabled()
    station.verify.assert_awaited_once()
    await expect(page.locator("#roster button")).to_have_count(0)
    transport.assert_not_awaited()


async def test_switching_organizations_clears_the_previous_draft_photo_and_grant_notice(studio, verified_lab):
    station, page, transport = studio
    await station.controller.engage()
    task = assign_task(station)
    await station.controller.stop("Operator stop")
    banner = page.locator("#grantEnded")
    link = banner.locator("#grantTask button")
    await expect(banner).to_be_visible()
    await expect(link).to_have_attribute("title", task)
    station.photos.append(
        (
            {"id": "original", "source": "phone", "captured_at": "2026-01-01T00:00:00Z", "state_revision": 1},
            b"image",
        )
    )
    original = transport.side_effect

    async def service(resource, body=None, **params):
        if resource == "organization":
            second = {"name": "Second team", "organization_id": "other", "manager_employee_id": "new"}
            return second if params.get("organization_id") else {"result": [second]}
        return await original(resource, body, **params)

    transport.side_effect = service
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    draft = page.locator("#request")
    await draft.fill("Private note to this team")
    await page.locator("#allowMotion").uncheck()
    await page.locator("#attach").click()
    await page.locator("#modalBody .thumb").click()
    await page.get_by_role("link", name="Setup").click()
    await page.get_by_role("button", name="Disconnect organization").click()
    await expect(draft).to_have_value("Private note to this team")
    await expect(banner).to_be_hidden()
    await expect(link).to_have_count(0)
    await page.get_by_role("button", name="Refresh list").click()
    await page.get_by_role("button", name="Connect organization", exact=True).click()
    await expect(page.locator("#activeTeam")).to_contain_text("Second team")
    await expect(banner).to_be_hidden()
    await expect(link).to_have_count(0)
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    await expect(draft).to_be_empty()
    await expect(page.locator("#attach")).to_contain_text("Attach capture")
    assert not verified_lab[0]


async def test_reconnecting_same_organization_discards_late_send(studio, verified_lab, monkeypatch):
    station, page, _ = studio
    started, finish = asyncio.Event(), asyncio.Event()

    async def delayed_send(data):
        started.set()
        await finish.wait()
        return {
            "message_id": "old",
            "employee_id": "manager",
            "text": data["text"],
            "message_status": "done",
            "created_timestamp": 1,
        }

    monkeypatch.setattr(station, "send", delayed_send)
    await page.locator('nav a[href="#control"]').click()
    await page.locator("#allowMotion").uncheck()
    await page.locator("#request").fill("Message from previous connection")
    await page.locator("#send").click()
    try:
        await asyncio.wait_for(started.wait(), 3)
        station.organization_disconnected = True
        await expect(page.locator(".chat")).to_be_hidden()
        station.organization_disconnected = False
        await expect(page.locator("#controlInbox")).to_contain_text("No messages yet.")
    finally:
        finish.set()
    await expect(page.locator("#allowMotion")).to_be_checked()
    await page.locator("#allowMotion").uncheck()
    await expect(page.locator("#send")).to_be_enabled()
    await expect(page.locator("#controlInbox .message")).to_have_count(0)


async def test_inbox_reply_unblocks_send_after_failed_status_poll(studio, verified_lab):
    _, page, transport = studio
    service = transport.side_effect

    async def unavailable_status(resource, body=None, **params):
        if resource == "message" and "message_id" in params:
            raise RuntimeError("Status unavailable")
        return await service(resource, body, **params)

    transport.side_effect = unavailable_status
    await page.locator('nav a[href="#control"]').click()
    await expect(page.locator("#controlInbox")).to_contain_text("No messages yet.")
    await page.locator("#allowMotion").uncheck()
    await page.locator("#request").fill("Inspect the workspace.")
    await page.locator("#send").click()
    await expect(page.locator("#trackingError")).to_contain_text("Status unavailable")
    await page.locator("#allowMotion").uncheck()
    await expect(page.locator("#send")).to_be_disabled()
    Organization.credits.return_value = 862
    await poll_inbox(page)
    await expect(page.locator("#controlInbox .tag")).to_have_text("Done")
    await expect(page.locator("#messageCost")).to_contain_text("862 credits left")
    await expect(page.locator("#trackingError")).to_be_hidden()
    await expect(page.locator("#send")).to_be_enabled()


async def test_created_team_remains_selected_if_connection_fails(studio):
    station, page, transport = studio
    station.settings = Settings()
    selected = asyncio.Event()
    finish = asyncio.Event()
    created = []

    async def service(resource, body=None, **params):
        assert resource == "organization"
        if body:
            created.append(body)
            return {"name": body["name"], "organization_id": "new"}
        if "organization_id" not in params:
            return {"result": [{"name": "First", "organization_id": "first"}]}
        selected.set()
        await finish.wait()
        raise RuntimeError("Unable to confirm the organization")

    transport.side_effect = service
    await page.reload()
    await page.locator('nav a[href="#organization"]').click()
    await page.locator("#refreshOrg").click()
    await page.get_by_label("User API key").fill("fake-key")
    await page.get_by_role("button", name="List organizations").click()
    await page.get_by_role("button", name="Create organization").click()
    await expect(page.get_by_label("Organization name")).to_have_value("Robot Arm Operations")
    await page.get_by_label("Organization name").fill("New lab")
    await page.get_by_role("button", name="Create and connect").click()
    try:
        await asyncio.wait_for(selected.wait(), 3)
        picker = page.locator('[name="organization_id"]')
        await expect(picker).to_be_disabled()
        await expect(page.locator("#connectOrg")).to_be_disabled()
    finally:
        finish.set()
    await expect(page.locator("#orgError")).to_contain_text("Unable to confirm")
    await expect(picker).to_have_value("new")
    assert not Settings.load().owner_key
    await expect(page.locator("#connectOrg")).to_have_text("Connect organization")
    await page.locator("#connectOrg").click()
    await expect(page.locator("#orgError")).to_contain_text("Unable to confirm")
    assert created == [{"name": "New lab"}]
    await page.get_by_label("User API key").fill("other-key")
    await expect(picker).to_be_hidden()
    await expect(page.locator("#connectOrg")).to_have_text("List organizations")
    assert not station.settings.organization_id


async def test_read_only_preview_works_before_engagement_and_invalidates_on_state_change(studio):
    station, page, _ = studio
    arm = station.controller
    before = arm.state()
    await expect(page.locator("#xyz strong")).to_have_count(3)
    await expect(page.locator("#xyz")).to_contain_text("Tip elevation")
    await page.get_by_role("button", name="Preview move").click()
    angle = page.locator(".move-preview input")
    await angle.fill("-3")
    await angle.press("Enter")
    result = page.locator("#prediction")
    # The simulated encoders round the requested ±3° to ±3.03° and 5° to 4.97°
    await expect(result.locator("tbody tr").last).to_contain_text("+16.7")
    await angle.fill("3")
    await expect(result).to_be_empty()
    await page.get_by_role("button", name="Calculate preview").click()
    await expect(result.locator("tbody tr").last).to_contain_text("-17.4")
    await page.set_viewport_size({"width": 320, "height": 812})
    await angle.fill("1")
    await angle.press("Enter")
    await expect(result.locator(".warning")).to_contain_text("too small to verify")
    await angle.fill(str(before["joints"]["shoulder_lift"]["position"]))
    await angle.press("Enter")
    await expect(result.locator(".warning")).to_contain_text("rounds to the current position")
    await page.locator(".move-preview select").select_option("wrist_roll")
    await angle.fill("5")
    await angle.press("Enter")
    await expect(result).to_contain_text("Tip direction changes 0° · Jaw axis changes 5.01°")
    await result.locator("summary").click()
    await expect(result.locator("details .between")).to_have_count(2)
    await expect(result.locator("details")).to_contain_text("Wrist roll and fixed jaw")
    await expect(result.locator("details")).not_to_contain_text("Shoulder pan")
    await page.locator(".move-preview select").select_option("gripper")
    await expect(result).to_be_empty()
    await expect(angle).to_have_attribute("max", "100")
    await angle.fill("70")
    await angle.press("Enter")
    await expect(result).to_contain_text("reference point fixed")
    await result.locator("summary").click()
    await expect(result.locator("details .between")).to_have_count(1)
    await expect(result.locator("details .between")).to_contain_text("Moving jaw")
    await expect(result.locator("details strong")).to_have_text(re.compile(r"[1-9]\d*\.\d mm"))
    assert await page.locator("#modal").evaluate("m => m.scrollWidth <= m.clientWidth")
    assert arm.state() == before
    arm._joints["gripper"]["position"] = 45
    await expect(page.locator("#jointLimits")).to_contain_text("Current 45%")
    await expect(result).to_contain_text("From 50% to 70%")
    await arm.stop("revision change")
    await expect(page.locator("#modal")).to_be_hidden()
    await arm.disconnect()
    await expect(page.locator("#gripperPose")).to_be_hidden()


async def test_preview_distinguishes_new_and_existing_zero_gaps(studio):
    pytest.importorskip("coal")
    station, page, _ = studio
    arm = station.controller
    for name, value in zip(JOINTS, (0, -90, 92, -80, 90, 25), strict=True):
        arm._joints[name].update(position=value, encoder=arm._encoder(name, value))
    before = arm.state()
    await page.get_by_role("button", name="Preview move").click()
    result = page.locator("#prediction")
    warning = result.locator("details .warning")

    async def preview(joint, target):
        await page.locator(".move-preview select").select_option(joint)
        await page.locator(".move-preview input").fill(target)
        await page.get_by_role("button", name="Calculate preview").click()
        await result.locator("summary").click()

    pair = "Shoulder pan ↔ Elbow flex"
    await preview("elbow_flex", "87")
    await expect(warning).to_contain_text("starting at 0 mm · " + pair)
    await preview("wrist_flex", "-65")
    await expect(result).to_contain_text("Unchanged relative pose at 0 mm · " + pair)
    await expect(warning).to_have_count(0)
    await preview("wrist_flex", "100")
    await expect(warning).to_contain_text("Review new 0 mm samples")
    await expect(warning).not_to_contain_text(pair)
    await expect(result).to_contain_text("Unchanged relative pose at 0 mm · " + pair)
    assert arm.state() == before


@pytest.mark.parametrize("stop_before_commit", [False, True])
async def test_hardware_group_scope_and_inspector_review(studio, verified_lab, bus, stop_before_commit):
    station, page, _ = studio
    arm = station.controller
    await arm.disconnect()
    arm.simulated = False
    await arm.connect("mock", "so101")
    await arm.engage()
    await expect(page.locator("#groupSettings")).to_have_count(0)
    await page.locator('nav a[href="#control"]').click()
    await expect(page.locator("#send")).to_be_enabled()
    await expect(page.locator("#motionScope")).to_have_text("Grants AI control")
    await expect(page.locator("#messageHint")).to_have_text(
        "Sending starts a task and allows Manipulation to move the arm."
    )
    await expect(page.locator("#messageHint")).not_to_contain_text("self-clearance")
    await page.locator("#allowMotion").uncheck()
    await expect(page.locator("#motionScope")).to_be_empty()
    await expect(page.locator("#messageHint")).not_to_contain_text("self-clearance")
    await expect(page.locator("#messageHint")).to_contain_text("No motion authorized")
    assert not arm.active_task_id
    await page.get_by_role("link", name="Server Inspector").click()
    await expect(page.locator("#inspectorMode")).to_have_text("Physical arm")
    await expect(page.locator("#inspectorScope")).to_have_text("Local operator")
    picker, run = page.locator("#inspectorTool"), page.locator("#runTool")
    await picker.select_option("preview_joint_group")
    await expect(page.locator("#inspectorGroup [name=gripper]")).to_have_count(0)
    lift = page.locator("#inspectorGroup [name=shoulder_lift]")
    before = bus.calls.copy()
    await lift.fill("5")
    await page.locator("#inspectorGroup [name=wrist_flex]").fill("-4")
    await run.click()
    await expect(page.locator("#rpcMessage")).to_contain_text("Simultaneous preview")
    await picker.select_option("move_joint_group")
    await expect(lift).not_to_be_editable()
    await page.set_viewport_size({"width": 375, "height": 812})
    await run.click()
    body = page.locator("#modalBody")
    await expect(body).to_contain_text("Physical arm")
    await expect(body).to_contain_text("No collision check")
    await expect(body).to_contain_text("Estimated peak offsets")
    await expect(body).to_contain_text("Moving tip")
    await expect(body.locator("tbody td")).to_have_text(["0°", "5°", "0°", "-4°"])
    assert await body.evaluate("el => el.scrollWidth <= el.clientWidth")
    assert bus.calls == before
    if stop_before_commit:
        await arm.stop("Operator stop")
        await expect(page.locator("#modal")).to_be_hidden()
        await expect(page.locator("#toolHint")).to_contain_text("state changed")
        await expect(run).to_be_disabled()
        assert bus.raw == dict.fromkeys(JOINTS, 2000)
        return

    async with page.expect_request("**/api/inspector") as post:
        await page.get_by_role("button", name="Move once").click()
    request = (await post.value).post_data_json
    assert request["confirmed"] and set(request["params"]["arguments"]) == {"move_id"}
    await expect(page.locator("#rpcMessage")).to_contain_text("Settled")
    await expect(run).to_be_disabled()
    assert bus.raw["shoulder_lift"] > 2000 and bus.raw["wrist_flex"] < 2000
    assert bus.raw["gripper"] == 2000 and not arm.active_task_id


async def test_inspector_previews_and_commits_two_targets_once(studio):
    station, page, transport = studio
    arm = station.controller
    await arm.engage()
    await expect(page.locator("#mode")).to_have_text("Manual mode")
    await page.get_by_role("link", name="Server Inspector").click()
    picker, run = page.locator("#inspectorTool"), page.locator("#runTool")
    await picker.select_option("move_joint_group")
    await expect(run).to_be_disabled()
    await picker.select_option("preview_joint_group")
    lift = page.locator("#inspectorGroup [name=shoulder_lift]")
    await lift.fill("3")
    await expect(run).to_be_disabled()
    await page.locator("#inspectorGroup [name=wrist_flex]").fill("-4")
    await run.click()
    await expect(page.locator("#rpcMessage")).to_contain_text("Simultaneous preview")
    await picker.select_option("move_joint_group")
    await expect(lift).not_to_be_editable()
    await run.click()
    await expect(page.locator("#modalBody")).to_contain_text("Shoulder lift to 3°")
    await expect(page.locator("#modalBody")).to_contain_text("Wrist flex to -4°")
    await page.get_by_role("button", name="Move once").click()
    await expect(page.locator("#rpcMessage")).to_contain_text("Settled")
    await expect(run).to_be_disabled()
    assert not arm.active_task_id
    final = arm.state()
    await picker.select_option("get_joint_group")
    await run.click()
    await expect(page.locator("#rpcMethod")).to_contain_text("get_joint_group")
    await expect(page.locator("#rpcMessage")).to_contain_text("Settled")
    await expect(page.locator("#rpcStatus")).to_have_text("Settled")
    assert arm.state() == final
    assert final["joints"]["shoulder_lift"]["position"] == pytest.approx(3, abs=0.1)
    assert final["joints"]["wrist_flex"]["position"] == pytest.approx(-4, abs=0.1)
    transport.assert_not_awaited()


async def test_install_missing_playbooks_preserves_existing_team(studio, verified_lab):
    station, page, transport = studio
    await station.controller.engage()
    service = transport.side_effect
    missing = [
        name for name, filename in PLAYBOOKS.items()
        if filename in ("image_measurements.md", "retrospectives.md")
    ]
    installed = []

    async def partial_team(resource, body=None, **params):
        if body:
            assert resource == "playbook"
            installed.append(body["name"])
            return {"playbook_id": str(list(PLAYBOOKS).index(body["name"]))}
        result = await service(resource, body, **params)
        if resource == "playbook" and "result" in result:
            result["result"] = [
                book for book in result["result"] if book["name"] not in missing or book["name"] in installed
            ]
        return result

    transport.side_effect = partial_team
    await page.locator("#verify").click()
    guides = page.locator("#teamChecks .check").filter(has_text="Robotics playbooks")
    await expect(guides.locator("p")).to_have_text("\n".join(missing))
    await expect(page.locator("#send")).to_be_disabled()
    await guides.get_by_role("button", name="Install missing").click()
    await expect(guides.locator("p")).to_have_text("All required guides are available.")
    await expect(page.locator("#verification")).to_have_text("Motion ready")
    assert installed == missing and not verified_lab[0]


async def test_unreadable_playbook_blocks_update_and_motion_but_allows_text(studio, verified_lab):
    station, page, transport = studio
    await station.controller.engage()
    await expect(page.locator("#motionScope")).to_have_text("Grants AI control")
    await expect(page.locator("#messageHint")).to_contain_text("virtual arm")
    hosted = transport.side_effect

    async def outdated(resource, body=None, **params):
        result = await hosted(resource, body, **params)
        if resource == "playbook":
            if "result" in result:
                for book in result["result"]:
                    book["content_version"] += 1
            else:
                result["content_version"] += 1
                if params["playbook_id"] == "0":
                    result["content"] = "## Coordinate several joints\n\nHosted <script>trial</script>."
                else:
                    raise RuntimeError("unavailable")
        return result

    station.controller.grant()
    transport.side_effect = outdated
    await page.locator("#verify").click()
    await expect(page.locator("#templates")).to_contain_text("1 playbook differs")
    await expect(page.locator("#compareTemplates")).to_be_disabled()
    await expect(page.locator("#teamChecks")).to_contain_text("Unreadable")
    await expect(page.locator("#send")).to_be_disabled()
    await page.locator("#revokeControl").click()
    await expect(page.locator("#verification")).to_have_text("Review playbooks")
    await page.locator("#compareTemplates").click()
    await expect(page.locator("#modalBody .deletion").last).to_contain_text("Hosted <script>trial</script>")
    await expect(page.locator("#modalBody .addition").first).to_be_visible()
    await expect(page.locator("#modalBody script")).to_have_count(0)
    await expect(page.locator("#modalActions .primary")).to_be_disabled()
    await page.keyboard.press("Escape")
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    await expect(page.locator("#send")).to_be_disabled()
    await expect(page.locator("#messageHint")).to_contain_text("Review playbooks in Setup")
    await page.locator("#allowMotion").uncheck()
    await expect(page.locator("#send")).to_be_enabled()
    assert not verified_lab[0] and not station.controller.active_task_id


async def test_playbook_update_requires_review_and_rechecks_coverage(studio, verified_lab):
    station, page, transport = studio
    await station.controller.engage()
    service = transport.side_effect
    content = "Custom workflow.\n\n## Local findings\n\nKeep this result."
    writes = []

    async def outdated(resource, body=None, **params):
        if resource == "playbook" and body:
            writes.append(body)
            return {"playbook_id": "0"}
        result = await service(resource, body, **params)
        if resource == "playbook":
            for book in result.get("result", [result]):
                if book["playbook_id"] == "0":
                    book["content_version"] = 3 + len(writes)
                    if "content" in book:
                        book["content"] = (
                            content
                            if not writes
                            else content.replace(writes[0]["old_string"], writes[0]["new_string"])
                        )
        return result

    transport.side_effect = outdated
    async with page.expect_response("**/api/verify") as response:
        await page.locator("#verify").click()
    review_id = (await (await response.value).json())["review_id"]
    review = page.get_by_role("button", name="Compare templates")
    await expect(page.locator("#send")).to_be_enabled()
    await expect(page.locator("#verification")).to_have_text("Motion ready")
    await review.click()
    panel = page.locator("#modalBody")
    await expect(panel).to_contain_text("Unchecked items and tools stay unchanged")
    await expect(panel).to_contain_text("## Local findings")
    await expect(panel.locator(".deletion").first).to_contain_text("Custom workflow")
    assert await page.locator("#modal").evaluate("modal => modal.scrollWidth <= modal.clientWidth")
    await page.get_by_role("button", name="Cancel").click()
    assert not writes
    await review.click()
    await expect(page.locator("#modalActions .primary")).to_be_disabled()
    await panel.get_by_role("checkbox").check()
    async with page.expect_request("**/api/update-templates") as request:
        await page.get_by_role("button", name="Apply selected (1)").click()
    assert (await request.value).post_data_json == {
        "organization_id": "test", "review_id": review_id, "template_ids": ["playbook:0"]
    }
    await expect(page.locator("#verification")).to_have_text("Motion ready")
    await expect(review).to_be_hidden()
    assert len(writes) == 1 and not verified_lab[0] and not station.controller.active_task_id
    assert writes[0]["new_string"].endswith("## Local findings\n\nKeep this result.")


async def test_motion_draft_is_bound_to_launch_and_arm_even_without_a_grant(studio, verified_lab, bus):
    station, page, _ = studio
    arm = station.controller
    await arm.engage()
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    draft, send = page.locator("#request"), page.locator("#send")
    await draft.fill("Test alignment")
    await expect(send).to_be_enabled()
    await page.get_by_role("link", name="Setup").click()
    await page.get_by_role("link", name="Robot Control", exact=True).click()
    await expect(send).to_be_enabled()
    arm.grant()
    await expect(send).to_be_disabled()
    await page.locator("#revokeControl").click()
    await expect(page.locator("#mode")).to_have_text("Manual mode")
    await expect(send).to_be_disabled()
    await page.locator("#allowMotion").uncheck()
    await page.locator("#allowMotion").check()
    await expect(send).to_be_enabled()
    await arm.release()
    await arm.disconnect()
    arm.simulated = False
    await arm.connect("mock", "so101")
    await arm.engage()
    for change in ("hardware", "arm", "restart"):
        if change == "arm":
            station.settings.robot_id = "other-arm"
        elif change == "restart":
            station.launch_id = "different-launch"
        await expect(page.locator("#messageHint")).to_contain_text("Review this draft")
        await expect(draft).to_have_value("Test alignment")
        await expect(send).to_be_disabled()
        await page.locator("#allowMotion").uncheck()
        await expect(send).to_be_enabled()
        await page.locator("#allowMotion").check()
        await expect(send).to_be_enabled()
    assert not arm.active_task_id and not verified_lab[0]


async def test_hardware_manual_and_inspector_use_original_encoder_review(studio, bus):
    station, page, _ = studio
    arm = station.controller
    await arm.disconnect()
    arm.simulated = False
    await arm.connect("mock", "so101")
    await arm.engage()
    await expect(page.locator("#model")).to_have_text("Follower")
    original = bus.raw.copy()
    target = page.get_by_label("Wrist roll target")
    await target.fill("7")
    station.launch_id = "different-launch"
    await expect(target).to_have_value("0.0")
    await expect(target).to_be_enabled()
    await target.fill("4")
    bus.raw["elbow_flex"] += 6
    await expect(page.locator("#axis-elbow_flex")).not_to_have_value("0")
    async with page.expect_response("**/api/move") as moved:
        await target.press("Enter")
    response = await moved.value
    assert response.request.post_data_json["start_encoders"] == original
    assert not response.ok and "No movement commanded" in (await response.json())["error"]
    await page.get_by_role("link", name="Server Inspector").click()
    await page.locator("#inspectorTool").select_option("preview_joint_move")
    await page.locator("#inspectorArgs select").select_option("wrist_roll")
    await page.locator("#inspectorArgs [name=target]").fill("4")
    await expect(page.locator("#inspectorArgs [name=state_revision]")).to_have_value(
        str(arm.state()["state_revision"])
    )
    plan = await review_single(page)
    assert plan["start_encoders"] == bus.raw
    bus.raw["elbow_flex"] += 6
    async with page.expect_request("**/api/inspector") as submitted:
        await page.get_by_role("button", name="Move once").click()
    assert (await submitted.value).post_data_json["params"]["arguments"] == {"move_id": plan["move_id"]}
    await expect(page.locator("#rpcMessage")).to_contain_text("No movement commanded")
    assert bus.raw["wrist_roll"] == 2000


@pytest_asyncio.fixture
async def group_preview(studio):
    station, page, _ = studio
    await station.controller.engage()
    await expect(page.locator("#mode")).to_have_text("Manual mode")
    await page.get_by_role("link", name="Server Inspector").click()
    picker, run = page.locator("#inspectorTool"), page.locator("#runTool")
    await picker.select_option("preview_joint_group")
    await page.locator("#inspectorGroup [name=shoulder_lift]").fill("3")
    await page.locator("#inspectorGroup [name=wrist_flex]").fill("-4")
    await run.click()
    await expect(page.locator("#rpcMessage")).to_contain_text("Simultaneous preview")
    return picker, run


async def test_escape_stops_inspector_group_without_team_control(studio, group_preview):
    station, page, _ = studio
    picker, run = group_preview
    # Allow time to observe travel before interrupting the simulated group
    await page.locator("#inspectorGroup [name=wrist_flex]").fill("-60")
    await run.click()
    await expect(page.locator("#rpcStatus")).to_have_text("Success")
    await picker.select_option("move_joint_group")
    await run.click()
    await page.get_by_role("button", name="Move once").click()
    await expect(page.locator("#mode")).to_have_text("Inspector move")
    await expect(page.locator("#revokeControl")).to_be_hidden()
    await page.keyboard.press("Escape")
    await expect(page.locator("#mode")).to_have_text("Manual mode")
    await expect(page.locator("#rpcStatus")).to_have_text("Error")
    await expect(run).to_be_disabled()
    assert not station.controller.active_task_id
    assert not station.controller.state()["moving"]
    await picker.select_option("get_joint_group")
    await run.click()
    await expect(page.locator("#rpcStatus")).to_have_text("Unverified")


async def test_inspector_recovers_only_the_receipt_after_a_lost_reply(studio, group_preview, monkeypatch):
    station, page, _ = studio
    arm = station.controller
    picker, run = group_preview
    move = arm.move_joint_group

    async def interrupt(*args, **kwargs):
        await next(iter(station.dashboards)).close(code=1001)
        return await move(*args, **kwargs)

    once = AsyncMock(side_effect=interrupt)
    monkeypatch.setattr(arm, "move_joint_group", once)
    await picker.select_option("move_joint_group")
    await run.click()
    await page.get_by_role("button", name="Move once").click()
    await expect(page.locator("#offline")).to_be_visible()
    await expect(page.locator("#offline")).to_be_hidden()
    await expect(picker).to_be_enabled()
    await expect(run).to_be_disabled()
    await picker.select_option("get_joint_group")
    await expect(page.locator("#toolHint")).to_contain_text("Read only")
    await run.click()
    await expect(page.locator("#rpcMessage")).to_contain_text("Settled")
    await picker.select_option("move_joint_group")
    await expect(run).to_be_disabled()
    station.launch_id = "another-server"
    await picker.select_option("get_joint_group")
    await expect(page.locator("#toolHint")).to_contain_text("Previous result unknown")
    await expect(run).to_be_disabled()
    once.assert_awaited_once()


async def test_manager_closure_shows_evidence_and_operator_in_events(studio, team, mcp_client):
    station, page, _ = studio
    await station.controller.engage()
    task = station.controller.grant()
    station.board.open(task, "Pick up the object")
    async with mcp_client(station, "manager") as manager:
        await manager.call(
            "task_board", task_id=task, action="block", version=1, note="No visible opposing support"
        )
    await expect(page.locator("#grantEnded")).to_contain_text("Manager requested grant closure")
    await page.get_by_role("link", name="Task Board").click()
    await page.get_by_role("button", name="Event log").click()
    event = page.locator("#events details").filter(has_text="Task Board · Manager · Block")
    await event.locator("summary").click()
    await expect(page.locator("#taskBrief")).to_contain_text("No visible opposing support")
    await expect(page.locator("#taskStatus")).to_contain_text("Blocked")
    await expect(event).to_contain_text(task)


async def test_task_filter_excludes_queries_for_an_older_grant(studio, team):
    station, page, _ = studio
    await station.controller.engage()
    current = station.controller.grant()
    previous = "task_" + "e" * 32
    station.log("mcp", "task_board", "success", {"task_id": previous, "action": "read"})
    station.log(
        "mcp", "task_board", "error", {"task_id": previous, "action": "complete", "error": "Inactive"}
    )
    station.log("mcp", "preview_joint_move", "success", {})
    await open_all_events(page)
    await page.locator(f'#events .task-link[title="{previous}"]').first.click()
    rows = page.locator("#events summary")
    await expect(rows).to_have_count(2)
    await expect(rows.first).to_contain_text("Different task active")
    await open_all_events(page)
    await page.locator(f'#events .task-link[title="{current}"]').first.click()
    await expect(rows).to_have_count(2)
    await expect(rows.first).to_contain_text("During task")
    await expect(page.locator("#taskProgress")).to_contain_text("Active")


async def test_inspector_lookup_cannot_reactivate_a_preview(studio, group_preview, monkeypatch):
    station, page, _ = studio
    picker, run = group_preview
    # Editing one target discards permission while retaining the old ID for inspection
    await page.locator("#inspectorGroup [name=wrist_flex]").fill("-3")
    await picker.select_option("get_joint_group")
    await run.click()
    await expect(page.locator("#rpcMessage")).to_contain_text("Preview only")
    await picker.select_option("move_joint_group")
    await expect(run).to_be_disabled()
    await picker.select_option("get_joint_group")
    await station.controller.stop("Operator stop")
    await run.click()
    await expect(page.locator("#rpcStatus")).to_have_text("Rejected")
    await expect(page.locator("#rpcMessage")).to_contain_text("No movement commanded")
    get = station.move_plans.get
    monkeypatch.setattr(station.move_plans, "get", lambda *args: {**get(*args), "status": "unverified"})
    await run.click()
    await expect(page.locator("#rpcStatus")).to_have_text("Unverified")
    await expect(page.locator("#rpcMessage")).to_contain_text("Never replay")
    station.move_plans._plans.clear()
    await run.click()
    await expect(page.locator("#rpcStatus")).to_have_text("Error")
    await expect(page.locator("#rpcMessage")).to_contain_text("Unknown move")
    await picker.select_option("move_joint_group")
    await expect(run).to_be_disabled()
