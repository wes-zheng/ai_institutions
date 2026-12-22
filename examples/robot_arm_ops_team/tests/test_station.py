import asyncio
import hashlib
import json
import os
import sys
import time
from contextlib import suppress
from pathlib import Path
from unittest.mock import ANY, AsyncMock, Mock

import httpx
import pytest
import pytest_asyncio

import server
import settings
from conftest import assign_task
from organization import ROLE_TOOLS, Organization, motion_message, robot_token, role_text
from server import dashboard_app
from settings import Settings
from station import Station

HOST = "https://current.trycloudflare.com"
CONFIG = {"organization_id": "org", "port": "/dev/test-port", "robot_id": "example"}
TASK = {"text": "Inspect the area", "motion": True}
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def desk(monkeypatch):
    operator = Settings(**CONFIG, owner_key="private-owner-key")
    station = Station(operator, True, 8766)
    station.tunnel.url = HOST
    station.dashboards.add(object())
    station.last_heartbeat = time.monotonic()
    org = AsyncMock(spec=Organization)
    org.validate_message = Organization.validate_message
    org.details.return_value = {"name": "Robot Arm Operations", "manager_employee_id": "manager"}
    org.verify.return_value = {
        "ready": True,
        "manager_id": "manager",
        "model_providers": [],
        "employees": [{"employee_id": "manager", "robot": "ready"}],
    }
    org.send.return_value = {"message_id": "message-1", "message_status": "sent"}
    org.upload.return_value = "photo.jpg"
    monkeypatch.setattr("station.Organization", lambda *_: org)
    try:
        yield station, org
    finally:
        await station.close()


@pytest_asyncio.fixture
async def dashboard(desk):
    station, _ = desk
    origin = "http://127.0.0.1:8765"
    transport = httpx.ASGITransport(app=dashboard_app(station, 8765))
    async with httpx.AsyncClient(transport=transport, base_url=origin, headers={"Origin": origin}) as client:
        yield client


async def test_changed_camera_during_inspector_request_never_uploads_or_saves_frame(desk, monkeypatch):
    station, org = desk
    monkeypatch.setattr(station.camera, "capture", AsyncMock(return_value=(b"image", "phone")))
    with pytest.raises(RuntimeError, match="camera changed"):
        await station.capture(upload=True, expected_source="webcam")
    org.upload.assert_not_awaited()
    assert not station.photos


async def test_credit_balance_is_local_and_dropped_if_the_account_changes(desk, dashboard, mcp_client):
    station, org = desk
    org.credits.return_value = 1000
    assert (await dashboard.get("/api/credits")).json() == {"credits": 1000}
    async with mcp_client(station) as public:
        assert (await public.get("/api/credits")).status_code == 404
    org.credits.assert_awaited_once_with()

    async def switch_account():
        station.organization_disconnected = True
        return 1000

    org.credits.side_effect = switch_account
    response = await dashboard.get("/api/credits")
    assert response.status_code == 400
    assert "credits" not in response.json()


async def test_dashboard_activity_before_and_after_first_action(dashboard):
    assert (await dashboard.get("/api/activity")).json() == []
    assert (await dashboard.post("/api/camera-off", json={})).json() == {}
    assert [event["action"] for event in (await dashboard.get("/api/activity")).json()] == ["camera-off"]


async def test_identical_requests_can_finish_out_of_order_and_after_history_rollover(desk):
    station, _ = desk
    first = station.log("mcp", "capture_view", "pending", {})
    second = station.log("mcp", "capture_view", "pending", {})
    result = station.log("mcp", "capture_view", "error", {"error": "Busy"}, pending=second)
    assert list(station.events) == [result, first]
    for _ in range(station.events.maxlen):
        station.log("mcp", "get_robot_state", "success", {})
    station.log("mcp", "capture_view", "success", {}, pending=first)
    assert len(station.events) == station.events.maxlen
    assert station.events[0]["details"]["started_at"] == first["at"]


async def test_delayed_event_completion_stays_with_the_original_organization(desk, dashboard):
    station, _ = desk
    pending = station.log("mcp", "capture_view", "pending", {})
    await station.setup("disconnect-organization", {})
    station.log("mcp", "capture_view", "error", {"error": "connection changed"}, pending=pending)
    assert not station.events and (await dashboard.get("/api/activity")).json() == []
    station.log("manual", "Local test", "success", {})
    await station.setup("settings", {"organization_id": "org"})
    assert not station.events
    saved = (await dashboard.get("/api/activity")).json()
    assert len(saved) == 1 and saved[0]["outcome"] == "error" and saved[0]["replaces"] == pending["id"]


@pytest_asyncio.fixture
async def fault_review(desk):
    station, _ = desk
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    with pytest.raises(RuntimeError, match="stall"):
        async with arm._guard():
            raise RuntimeError("stall")
    return station, task


async def test_remote_fault_review_preserves_evidence_without_extending_grant(
    fault_review, dashboard, mcp_client, monkeypatch
):
    station, task = fault_review

    async def capture():
        # A verdict can land while the requested frame is in flight
        ticket = station.board.read(task)
        assert not ticket["grant_match"] and ticket["status"] == "review"
        await station.board.close(task, "manager", ticket["version"], "Tracking stopped", "block")
        return b"frame", "webcam"

    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        assert state["mode"] == "fault" and task not in str(state)
        monkeypatch.setattr(station.camera, "capture", capture)
        photo = await client.call("capture_view")
        assert task not in str(photo)
        assert await client.call("get_robot_state") == state
        assert "task_id" not in station.events[0]["details"]
    events = (await dashboard.get("/api/activity", params={"task": task})).json()
    observations = [e for e in events if e["kind"] in ("mcp", "camera")]
    assert [e["action"] for e in observations] == ["capture_view", "Captured workspace", "get_robot_state"]
    for event in observations:
        assert event["details"]["task_id"] == task and "active_task_id" not in event["details"]
    archived = (await dashboard.get("/api/history")).json()["photos"][0]
    assert archived["task_id"] == task and archived["id"] == observations[0]["local_photo"]["id"]
    assert station.controller.active_task_id is None


async def test_fault_review_excludes_local_observations_and_unrelated_faults(
    fault_review, dashboard, mcp_client, monkeypatch
):
    station, task = fault_review
    arm = station.controller
    monkeypatch.setattr(station.camera, "capture", AsyncMock(return_value=(b"local", "webcam")))
    await station.capture(upload=False)
    assert (await dashboard.get("/api/history")).json()["photos"][0]["task_id"] is None
    await inspector_call(dashboard, "get_robot_state")
    assert "task_id" not in station.events[0]["details"]
    async with mcp_client(station) as client:
        with monkeypatch.context() as m:
            m.setattr(station.settings, "organization_id", "other")
            await client.call("get_robot_state")
            assert "task_id" not in station.events[0]["details"]
        await arm.disconnect(release=True)
        await arm.connect("", "")
        with pytest.raises(RuntimeError, match="stall"):
            async with arm._guard():
                raise RuntimeError("stall")
        assert arm.last_grant_end["task_id"] == task
        await client.call("get_robot_state")
        assert "task_id" not in station.events[0]["details"]


async def test_archive_survives_restart_and_resolves_each_exact_upload(desk, dashboard, monkeypatch):
    station, org = desk
    await station.controller.engage()
    task = assign_task(station)
    station.manager_id = "manager"
    monkeypatch.setattr(station.camera, "capture", AsyncMock(return_value=(b"frame", "webcam")))
    data, _ = await station.capture(upload=True)
    photo_id = station.photos[0][0]["id"]
    first = station.log("mcp", "capture_view", "pending", {})
    station.log("mcp", "capture_view", "success", {"result": data}, pending=first)
    station.log("mcp", "get_robot_state", "pending", {})
    message = dict(
        message_id="one",
        employee_id="manager",
        created_timestamp=1,
        text=f"Review {task}",
        message_status="done",
        updated_timestamp=3,
        response="**Measured**",
        **data,
    )
    org.inbox.return_value = {
        "result": [message, dict(message, message_id="unrelated", text="Hello", response="OK")]
    }
    await dashboard.get("/api/inbox?id=manager")
    org.inbox.return_value = {
        "result": [dict(message, updated_timestamp=2, message_status="sent", response=None)]
    }
    await dashboard.get("/api/inbox?id=manager")
    # A frame with identical arm readings is still a separate observation
    for _ in range(16):
        await station.capture(upload=False)
    for _ in range(251):
        station.log("manual", "Joint check", "success", {})
    await station.close()
    new = Station(station.settings, True, 8766)
    origin = "http://127.0.0.1:8765"
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=dashboard_app(new, 8765)),
            base_url=origin,
            headers={"Origin": origin},
        ) as client:
            overview = (await client.get("/api/history")).json()
            assert overview["counts"]["photos"] == 17 and overview["tasks"] == 1
            assert overview["counts"]["messages"] == 1
            assert not new.photos and not new.controller.active_task_id
            assert (await client.get(f"/images/{photo_id}")).content == b"frame"
            page = (await client.get("/api/history", params={"before": overview["next"]})).json()
            assert page["photos"][-1]["id"] == photo_id and page["photos"][-1]["task_id"] == task
            assert page["photos"][-1]["key"] == "photo.jpg" and page["next"] is None
            records = (await client.get("/api/activity", params={"task": task})).json()
            assert all(
                task in (e["details"].get("task_id"), e["details"].get("active_task_id")) for e in records
            )
            assert [e["outcome"] for e in records if e["action"] == "get_robot_state"] == ["unconfirmed"]
            assert [e["local_photo"]["id"] for e in records if e["action"] == "capture_view"] == [photo_id]
            saved = (await client.get("/api/task-messages", params={"id": task})).json()
            assert len(saved) == 1 and saved[0]["message_status"] == "done"
            assert "<strong>Measured</strong>" in saved[0]["response_html"]
            assert saved[0]["attachments"][0]["local_photo"]["id"] == photo_id
            new.settings.organization_id = "other"
            assert (await client.get(f"/images/{photo_id}")).status_code == 404
            assert (await client.get("/api/task-messages", params={"id": task})).json() == []
            assert (await client.get("/api/activity", params={"task": task})).json() == []
            assert (await client.get("/api/history")).json()["counts"] == dict(events=0, messages=0, photos=0)
    finally:
        await new.close()


async def test_archive_is_read_only_dashboard_data(desk, dashboard, mcp_client, monkeypatch, tmp_path):
    station, org = desk
    monkeypatch.setattr(station.camera, "capture", AsyncMock(return_value=(b"frame", "webcam")))
    photo, _ = await station.capture(upload=False)
    station.log("manual", "Test", "success", {"value": station.settings.owner_key})
    private = tmp_path / "private"
    private.write_text("local only")
    station.history.path.with_name(".config").write_text("credentials")
    overview = (await dashboard.get("/api/history")).json()
    assert overview["files"][".config"] == len("credentials")
    assert "private" not in overview["files"] and "credentials" not in str(overview)
    assert station.settings.owner_key not in (await dashboard.get("/api/activity")).text
    for cursor in ["0", "-1", "bad", str(2**63)]:
        assert (await dashboard.get("/api/history", params={"before": cursor})).status_code == 400
    async with mcp_client(station) as public:
        for url in (
            "/api/history",
            "/api/activity",
            "/api/task-messages",
            "/images/" + photo["id"],
            "/local/history.sqlite3",
        ):
            assert (await public.get(url)).status_code == 404
    org.upload.assert_not_awaited()


async def test_archive_write_failure_warns_without_repeating_an_upload(desk, dashboard, monkeypatch):
    station, org = desk
    station.history.path.mkdir()
    monkeypatch.setattr(station.camera, "capture", AsyncMock(return_value=(b"frame", "webcam")))
    result, _ = await station.capture(upload=True)
    assert result["attachments"][0]["key"] == "photo.jpg"
    assert (await dashboard.get("/api/history")).status_code == 400
    assert "history.sqlite3" in station.state()["history_warning"]
    assert any(e["action"] == "Captured workspace" for e in (await dashboard.get("/api/activity")).json())
    org.upload.assert_awaited_once()


async def test_mermaid_renderer_is_local_to_the_dashboard(dashboard, desk, mcp_client):
    station, _ = desk
    async with mcp_client(station) as public:
        for path in ("/diagrams.js", "/diagram-worker.js", "/mermaid.min.js"):
            response = await dashboard.get(path)
            assert response.is_success and "javascript" in response.headers["content-type"]
            assert (await public.get(path)).status_code == 404
            if path == "/diagram-worker.js":
                assert "default-src 'none'; script-src 'self'" in response.headers["content-security-policy"]
            if path == "/mermaid.min.js":
                assert response.headers["content-encoding"] == "gzip"
                assert b"mermaid" in response.content


async def test_dashboard_renders_seed_playbook_with_redaction(desk, dashboard):
    _, org = desk
    source = (Path(__file__).parents[1] / "playbooks" / "operations.md").read_text(encoding="utf-8")
    org.playbook.return_value = {
        "name": "Operations",
        "content_version": 3,
        "content": source + "\n\n<script>private-owner-key</script>",
    }
    response = await dashboard.get("/api/playbook?id=operations")
    org.playbook.assert_awaited_once_with("operations", None)
    book = response.json()
    assert book["name"] == "Operations" and book["content_version"] == 3
    html = book["content_html"]
    assert "<table>" in html and "<code>task_board</code>" in html
    assert '<pre><code class="language-mermaid">flowchart TD' in html and "--&gt;" in html
    assert "<script>" not in html and "&lt;script&gt;[private]&lt;/script&gt;" in html
    assert "private-owner-key" not in response.text


@pytest.mark.parametrize(("resource", "field"), [("role", "role"), ("playbook", "content")])
async def test_history_returns_redacted_source_and_safe_markdown(desk, dashboard, resource, field):
    station, org = desk
    read = getattr(org, resource)
    read.return_value = {
        field: f"**Before** private-owner-key {station.settings.robot_key} <script>x</script>",
        field + "_version": 2,
    }
    response = await dashboard.get(f"/api/{resource}?id=example&version=2")
    read.assert_awaited_once_with("example", 2)
    assert response.is_success
    item = response.json()
    assert item[field + "_version"] == 2
    assert item[field] == "**Before** [private] [private] <script>x</script>"
    assert "<strong>Before</strong> [private] [private] &lt;script&gt;" in item[field + "_html"]


@pytest.mark.parametrize("resource", ["role", "playbook"])
async def test_history_rejects_invalid_versions_before_any_read(desk, dashboard, resource):
    _, org = desk
    for version in ("", "0", "-2", "1.5", "latest"):
        response = await dashboard.get(f"/api/{resource}?id=example&version={version}")
        assert response.status_code == 400 and "version" in response.json()["error"]
    getattr(org, resource).assert_not_awaited()


@pytest.mark.parametrize(("resource", "field"), [("role", "role"), ("playbook", "content")])
async def test_compare_uses_requested_versions_and_redacts_before_matching(desk, dashboard, resource, field):
    station, org = desk
    old = ["private-owner-key", "old", *map(str, range(10)), "delete"]
    new = [station.settings.robot_key, "new", *map(str, range(10))]

    async def read(item, version):
        assert item == "example"
        return {field: "\n".join({1: old, 3: new}[version])}

    getattr(org, resource).side_effect = read
    response = await dashboard.get(f"/api/{resource}?id=example&compare_to=1&version=3")
    first, second = response.json()["changes"]
    assert first == [[1, 1, "[private]"], [2, None, "old"], [None, 2, "new"], [3, 3, "0"], [4, 4, "1"]]
    assert second == [[11, 11, "8"], [12, 12, "9"], [13, None, "delete"]]


@pytest.mark.parametrize(("resource", "field"), [("role", "role"), ("playbook", "content")])
async def test_compare_highlights_edits_without_changing_redacted_source(desk, dashboard, resource, field):
    station, org = desk
    old = "🦾  **Check** 15°.\nUse the frame.\nSend one brief report.\nprivate-owner-key reads old."
    new = f"🦾  **Check** 30°!\nUse the latest frame.\nSend one report.\n{station.settings.robot_key} reads new."

    async def read(item, version):
        return {field: old if version == 1 else new}

    getattr(org, resource).side_effect = read
    response = await dashboard.get(f"/api/{resource}?id=example&compare_to=1&version=2")
    (rows,) = response.json()["changes"]
    assert [row[:2] for row in rows] == [[n, None] for n in range(1, 5)] + [[None, n] for n in range(1, 5)]
    source = [
        old.replace("private-owner-key", "[private]"),
        new.replace(station.settings.robot_key, "[private]"),
    ]
    assert ["".join(text for text, _ in parts) for _, _, parts in rows] == "\n".join(source).splitlines()
    assert [[text.strip() for text, changed in parts if changed] for _, _, parts in rows] == [
        ["15", "."],
        [],
        ["brief"],
        ["old"],
        ["30", "!"],
        ["latest"],
        [],
        ["new"],
    ]


async def test_compare_pairs_similar_lines_across_an_insertion_or_deletion():
    old = "Use the previous frame."
    new = "Check the time.\nUse the latest frame."
    previous = [("Use the ", False), ("previous", True), (" frame.", False)]
    latest = [("Use the ", False), ("latest", True), (" frame.", False)]
    assert server._changes(old, new) == [
        [(1, None, previous), (None, 1, "Check the time."), (None, 2, latest)]
    ]
    assert server._changes(new, old) == [
        [(1, None, "Check the time."), (2, None, latest), (None, 1, previous)]
    ]


async def test_compare_keeps_rewrites_and_very_long_lines_plain():
    before, after = "Review the plan.", "Save each photo."
    long = "word " * 1000
    assert server._changes(before + "\n" + long + "a", after + "\n" + long + "b") == [
        [(1, None, before), (2, None, long + "a"), (None, 1, after), (None, 2, long + "b")]
    ]


async def test_compare_requires_ordered_versions_and_limits_only_the_diff(desk, dashboard):
    _, org = desk
    for args in (
        "compare_to=1",
        "version=2&compare_to=0",
        "version=2&compare_to=2",
        "version=1&compare_to=3",
    ):
        assert (await dashboard.get("/api/role?id=e&" + args)).status_code == 400
    org.role.assert_not_awaited()
    path = "/api/role?id=e&version=2"
    for source in ("w" * 250_001, "line\n" * 4001):
        org.role.return_value = {"role": source}
        response = await dashboard.get(path + "&compare_to=1")
        assert response.status_code == 400 and "Use Read" in response.json()["error"]
        assert (await dashboard.get(path)).json()["role"] == source
    org.role.return_value = {"role": "unchanged"}
    assert (await dashboard.get(path + "&compare_to=1")).json() == {"changes": []}


async def test_verify_renders_roles_after_redaction_without_trusting_html(desk, dashboard):
    station, org = desk
    manager = org.verify.return_value["employees"][0]
    manager["role"] = "## Manager\n\n**Plan** private-owner-key <script>x</script>"
    org.verify.return_value["employees"].append(
        {
            "employee_id": "roll",
            "role": f"`wrist_roll` {station.settings.robot_key} ![remote](https://example.org/image)",
            "role_html": "<iframe></iframe>",
        }
    )
    response = await dashboard.post("/api/verify", json={})
    assert response.is_success
    assert "private-owner-key" not in response.text and station.settings.robot_key not in response.text
    first, second = response.json()["employees"]
    assert "<h2>Manager</h2>" in first["role_html"]
    assert "<strong>Plan</strong> [private] &lt;script&gt;" in first["role_html"]
    assert "<code>wrist_roll</code> [private] remote" in second["role_html"]
    assert "<img" not in second["role_html"] and "<iframe" not in second["role_html"]
    assert "role_html" not in station.team["employees"][0]


async def test_dashboard_employee_names_only_returns_names_and_reuses_verified_team(desk, dashboard):
    station, org = desk
    org.employees.return_value = [
        {"employee_id": "manager", "name": "Sam", "employee_tools": [{"authorization": "secret"}]}
    ]
    assert (await dashboard.get("/api/employee-names")).json() == {"manager": "Sam"}
    station.team = {"employees": [{"employee_id": "manager", "name": "Sam Chen", "role": "Private"}]}
    assert (await dashboard.get("/api/employee-names")).json() == {"manager": "Sam Chen"}
    org.employees.assert_awaited_once()
    org.verify.assert_not_awaited()


@pytest.mark.parametrize("action", ["inbox", "message"])
async def test_message_reads_stay_with_the_selected_organization(desk, dashboard, action):
    station, org = desk
    org.message.return_value = {"employee_id": "other", "text": "Private message"}
    path = f"/api/{action}?id=other"
    org.role.side_effect = ValueError("Could not confirm the selected employee in this organization")
    response = await dashboard.get(path)
    assert response.status_code == 400 and "Private message" not in response.text
    org.role.assert_awaited_once_with("other")
    await station.verify()
    response = await dashboard.get(path)
    assert response.status_code == 400 and "Private message" not in response.text
    org.role.assert_awaited_once()
    org.inbox.assert_not_awaited()


async def test_cached_manager_and_verified_team_inboxes_need_no_extra_lookups(desk, dashboard):
    station, org = desk
    station.manager_id = "manager"
    org.inbox.return_value = {"result": []}
    assert (await dashboard.get("/api/inbox?id=manager")).is_success
    org.verify.return_value["employees"].append({"employee_id": "employee"})
    await station.verify()
    assert (await dashboard.get("/api/inbox?id=employee&cursor=next")).is_success
    org.inbox.assert_awaited_with("employee", "next")
    org.message.return_value = {"employee_id": "employee", "text": "Update"}
    assert (await dashboard.get("/api/message?id=post")).json()["text"] == "Update"
    org.role.assert_not_awaited()


@pytest.mark.parametrize(
    ("action", "response"),
    [
        ("inbox", {"result": [{"text": "Private content"}]}),
        ("role", {"role": "Private content"}),
        ("playbook", {"content": "Private content"}),
        ("employee-names", [{"employee_id": "manager", "name": "Private content"}]),
    ],
)
async def test_late_read_is_discarded_after_switching_organizations(desk, dashboard, action, response):
    station, org = desk

    async def switch(*_):
        station.settings.organization_id = "other"
        return response

    read = org.employees if action == "employee-names" else getattr(org, action)
    read.side_effect = switch
    result = await dashboard.get(f"/api/{action}?id=manager")
    assert result.status_code == 400 and "organization changed" in result.text
    assert "Private content" not in result.text


@pytest.mark.parametrize("action", ["inbox", "message", "send", "staff"])
async def test_dashboard_message_markdown_shows_task_ids_and_masks_keys(desk, dashboard, action):
    station, org = desk
    task_id = "task_" + "b" * 32
    item = {
        "message_id": "one",
        "employee_id": "manager",
        "sender_id": "wrist",
        "message_status": "done",
        "text": f"**Inspect** private-owner-key <script>x</script>\n\nAuthorized robot task ID: {task_id}",
        "response": f"1. {station.settings.robot_key}\n2. ![image](https://example.org/x)\n3. `{task_id}`",
        "response_html": "<iframe></iframe>",
        "attachments": [{"key": "file.jpg"}],
    }
    org.inbox.return_value = {
        "result": [item, {"text": "Pending", "response_html": "<script>"}],
        "pagination_token": "next",
    }
    org.message.return_value = org.send.return_value = org.request_staffing.return_value = item
    if action in ("inbox", "message"):
        response = await dashboard.get(f"/api/{action}?id=one")
    else:
        response = await dashboard.post(f"/api/{action}", json={"organization_id": "org", "text": "Inspect"})
    assert response.status_code == 200
    assert all(key not in response.text for key in (station.settings.robot_key, "private-owner-key"))
    data = response.json()
    if action == "inbox":
        assert data["pagination_token"] == "next"
        assert data["result"][1]["response_html"] == ""
        data = data["result"][0]
    assert data["sender_id"] == "wrist"
    assert data["attachments"] == item["attachments"]
    assert f"Authorized robot task ID: {task_id}" in data["text_html"]
    assert f"<code>{task_id}</code>" in data["response_html"]
    assert "<strong>Inspect</strong> [private]" in data["text_html"]
    assert "&lt;script&gt;" in data["text_html"]
    assert "<li>[private]" in data["response_html"] and "<img" not in data["response_html"]
    assert "<iframe" not in response.text


@pytest.mark.parametrize("action", ["bind", "configure", "reconnect"])
async def test_alignment_updates_employees_without_sending_a_message(desk, dashboard, action):
    station, org = desk
    reviewed = await station.verify()
    org.align_employees.return_value = {"updated": 1}
    response = await dashboard.post(
        f"/api/{action}", json={"organization_id": "org", "review_id": reviewed["review_id"]}
    )
    assert response.json() == {"updated": 1}
    org.align_employees.assert_awaited_once_with(
        action, station.tunnel.endpoint, station.settings.robot_key, reviewed, ANY
    )
    org.request_staffing.assert_not_awaited()
    org.send.assert_not_awaited()
    assert station.team is None and station.verified_url is None


@pytest.mark.parametrize("changed_after", [0, 1, 3])
async def test_tool_alignment_rechecks_tunnel_during_and_after_writes(station, monkeypatch, changed_after):
    station.settings.owner_key = "test-owner"
    station.settings.organization_id = "org"
    profiles = [
        {"employee_id": role, "specialty": None if role == "manager" else role, "role": role_text(role)}
        for role in ROLE_TOOLS
    ]
    reads = AsyncMock(return_value=profiles)
    writes = AsyncMock()
    details = {"name": "Test", "manager_employee_id": "manager"}
    monkeypatch.setattr(Organization, "details", AsyncMock(return_value=details))
    monkeypatch.setattr(Organization, "_profiles", reads)
    monkeypatch.setattr(Organization, "_playbooks", AsyncMock(return_value=([], [])))
    monkeypatch.setattr(Organization, "_request", writes)
    team = await station.verify()

    def switch_endpoint(*args):
        station.tunnel.url = "https://other.trycloudflare.com"
        return profiles

    def reconnect(*args):
        if writes.await_count == changed_after:
            station.tunnel.losses += 1

    if changed_after:
        writes.side_effect = reconnect
    else:
        reads.side_effect = switch_endpoint
    with pytest.raises(RuntimeError, match="Verify setup") as error:
        await station.setup("configure", {"review_id": team["review_id"]})
    assert writes.await_count == changed_after
    if changed_after:
        assert f"{changed_after} saved tool assignment" in str(error.value)
    assert station.team is station.verified_url is None


async def test_pending_confirmation_cannot_target_a_different_team(desk, dashboard):
    station, org = desk
    await station.controller.engage()
    payload = {
        **TASK,
        "organization_id": "previous",
        "state_revision": station.controller.state()["state_revision"],
    }
    for action in ("send", "staff", "install", "bind", "configure", "reconnect", "update-templates"):
        response = await dashboard.post(f"/api/{action}", json=payload)
        assert response.status_code == 400 and "organization changed" in response.json()["error"]
    assert not org.mock_calls and station.controller.state()["mode"] == "manual"


@pytest.mark.parametrize("upload", [False, True])
async def test_switching_organizations_discards_pending_camera_frame(desk, monkeypatch, upload):
    station, org = desk

    async def capture():
        station.settings.organization_id = "next"
        return b"previous", "webcam"

    monkeypatch.setattr(station.camera, "capture", capture)
    with pytest.raises(RuntimeError, match="changed during capture"):
        await station.capture(upload=upload)
    org.upload.assert_not_awaited()
    assert not station.photos


async def test_shutdown_blocks_slow_and_new_tunnel_requests(desk, dashboard, monkeypatch):
    station, _ = desk
    monkeypatch.setattr(station.tunnel, "start", AsyncMock())

    async def slow_body():
        await station.close()
        yield b"{}"

    pending = await dashboard.post("/api/start-tunnel", content=slow_body())
    late = await dashboard.post("/api/start-tunnel", json={})
    assert pending.status_code == late.status_code == 503
    assert pending.json() == late.json() == {"error": "Server is shutting down."}
    station.tunnel.start.assert_not_awaited()


async def test_shutdown_attempts_all_cleanup_and_identifies_failed_resources():
    station = Station(Settings(), True, 8766)
    await station.controller.engage()
    station.tunnel.detach = AsyncMock(side_effect=OSError("private details"))
    station.camera.disconnect = AsyncMock(side_effect=RuntimeError("private details"))
    with pytest.raises(RuntimeError, match="tunnel.*camera") as error:
        await station.close()
    assert "private" not in str(error.value)
    assert not station.controller.state()["connected"]


async def test_bind_failure_shuts_down_other_listener_and_station(desk, monkeypatch):
    station, _ = desk
    stopped = asyncio.Event()

    async def serve(listener):
        if listener.config.port == 8766:
            assert "ws_ping_interval" not in vars(listener.config)
            raise SystemExit(3)
        assert listener.config.ws_ping_interval + listener.config.ws_ping_timeout <= 6
        listener.started = True
        while not listener.should_exit:
            await asyncio.sleep(0.01)
        stopped.set()

    monkeypatch.setattr(server, "Station", lambda *_: station)
    monkeypatch.setattr(server.uvicorn, "Config", lambda app, **options: Mock(**options))
    monkeypatch.setattr(server.AppServer, "serve", serve)
    monkeypatch.setattr(asyncio.get_running_loop(), "add_signal_handler", Mock())
    monkeypatch.setattr(server.signal, "signal", Mock())
    with pytest.raises(RuntimeError, match="8766"):
        await asyncio.wait_for(server.main(station.settings, simulate=True, no_browser=True), 2)
    assert stopped.is_set() and station.closing
    assert not station.controller.state()["connected"]


async def test_windows_interrupt_stops_both_listeners_and_releases_arm(desk, monkeypatch):
    station, _ = desk
    station.settings.dashboard_port = 9000
    await station.controller.engage()
    handlers = {}
    stopped = set()
    listeners = []
    detached = []

    async def detach():
        detached.append({listener.config.port for listener in listeners if not listener.should_exit})

    async def serve(listener):
        listeners.append(listener)
        listener.started = True
        if listener.config.port == 9001:
            handlers["interrupt"]()
        while not listener.should_exit:
            await asyncio.sleep(0.01)
        stopped.add(listener.config.port)

    monkeypatch.setattr(station.tunnel, "detach", detach)
    monkeypatch.setattr(server, "sys", Mock(platform="win32"))
    monkeypatch.setattr(
        server,
        "signal",
        Mock(SIGINT="interrupt", SIGBREAK="break", SIGTERM="terminate", signal=handlers.__setitem__),
    )
    monkeypatch.setattr(server, "Station", lambda *_: station)
    monkeypatch.setattr(server.uvicorn, "Config", lambda app, **options: Mock(**options))
    monkeypatch.setattr(server.AppServer, "serve", serve)
    await asyncio.wait_for(server.main(station.settings, simulate=True, no_browser=True), 2)
    assert set(handlers) == {"interrupt", "break", "terminate"}
    assert detached == [{9000, 9001}]
    assert stopped == {9000, 9001}
    assert not station.controller.state()["engaged"] and not station.controller.state()["connected"]


async def test_dashboard_flags_missing_and_stale_hardware_readings(desk, monkeypatch):
    station, _ = desk
    assert not station.state()["readings_stale"]
    monkeypatch.setattr(station.controller, "simulated", False)
    assert station.state()["readings_stale"]
    station.controller.last_read = time.monotonic()
    assert not station.state()["readings_stale"]
    assert station.robot_state()["arm_landmarks_mm"]
    station.controller.last_read -= 2
    assert station.state()["readings_stale"]
    assert station.robot_state()["arm_landmarks_mm"] is None


@pytest.mark.parametrize("upload", [False, True])
async def test_verify_and_send_preserve_still_metadata_and_reuse_upload(desk, monkeypatch, upload):
    station, org = desk
    result = await station.setup("verify", {})
    assert result["ready"]
    org.verify.assert_awaited_once_with(HOST + "/mcp", station.settings.robot_key)
    monkeypatch.setattr(station.camera, "capture", AsyncMock(return_value=(b"image", "webcam")))
    landmarks = station.robot_state()["arm_landmarks_mm"]
    capture, jpeg = await station.capture(upload=upload)
    assert jpeg == b"image"
    photo = station.state()["captures"][0]
    assert "arm_landmarks_mm" not in photo
    # Attaching a saved photo later must retain its original pose
    station.controller._joints["wrist_flex"]["position"] = 45
    assert landmarks != station.robot_state()["arm_landmarks_mm"]
    if not upload:
        assert capture == photo
        org.upload.assert_not_awaited()
    data = {"text": " Inspect this ", "photo": photo["id"]}
    assert await station.send(data) == org.send.return_value
    await station.send(data)
    org.upload.assert_awaited_once_with(b"image")
    if upload:
        assert capture["attachments"] == org.send.await_args.args[1]
    org.send.assert_awaited_with(
        "Inspect this",
        [
            {
                "key": "photo.jpg",
                "name": "workspace",
                "context": {
                    "captured_at": photo["captured_at"],
                    "sha256": hashlib.sha256(b"image").hexdigest(),
                    "source": "webcam",
                    "state_revision": photo["state_revision"],
                    "simulated": True,
                    "arm_landmarks_mm": landmarks,
                },
            }
        ],
        employee_id="manager",
    )
    assert station.controller.state()["mode"] == "disconnected"
    assert station.state()["captures"][0]["key"] == "photo.jpg"


async def test_manipulation_reviews_four_steps_then_manager_verifies_and_closes(
    desk, mcp_client, monkeypatch
):
    station, org = desk
    arm = station.controller
    await arm.engage()
    await station.send({**TASK, "text": "Adjust the tilt to 8°", "state_revision": arm.state()["state_revision"]})
    task = arm.team_task_id
    camera = AsyncMock(return_value=(b"frame", "phone"))
    monkeypatch.setattr(station.camera, "capture", camera)
    org.upload.side_effect = [f"frame-{index}.jpg" for index in range(6, 13)]

    async with mcp_client(station, "manager") as manager:
        ticket = await manager.call("task_board", task_id=task)
        assert ticket["owner"] == "manager" and ticket["objective"] == "Adjust the tilt to 8°"
        await manager.call(
            "task_board",
            task_id=task,
            action="update",
            version=ticket["version"],
            owner="manipulation",
            next_action="Adjust the wrist to 8° and compare the frames after each step",
            criteria="Verify the final wrist angle and pose",
            limits="No additional owner restrictions",
            note="Use the latest stationary frame",
        )
    await org.send(f"{task} · Adjust and verify the tilt", [], employee_id="manipulation")
    async with mcp_client(station) as robot:
        # Only the latest of three frames at the same pose is the baseline
        frames = [(await robot.call("capture_view"))["attachments"][0] for _ in range(3)]
        assert len({frame["context"]["state_revision"] for frame in frames}) == 1
        before = frames[-1]
        for index, target in enumerate((2, 4, 6, 8), start=1):
            ticket = await robot.call("task_board", task_id=task)
            assert ticket["grant_match"] and ticket["owner"] == "manipulation"
            assert ticket["steps"] == index - 1 and ticket["objective"] == "Adjust the tilt to 8°"
            state = await robot.call("get_robot_state")
            assert state["state_revision"] == before["context"]["state_revision"]
            step = {"joint": "wrist_flex", "target": target, "state_revision": state["state_revision"]}
            preview = await robot.call("preview_joint_move", task_id=task, **step)
            assert preview["within_joint_limits"]
            result = await robot.call("move_joint", task_id=task, move_id=preview["move_id"])
            after = (await robot.call("capture_view"))["attachments"][0]
            assert result["target_reached"] and result["state_revision"] == after["context"]["state_revision"]
            decision = (
                {"action": "comment"}
                if index < 4
                else {"action": "update", "owner": "manager", "next_action": "Verify the final pose"}
            )
            updated = await robot.call(
                "task_board",
                task_id=task,
                version=ticket["version"],
                note=f"Wrist at {result['position']}°",
                **decision,
            )
            await org.send(f"{task} · Step {index}", [before, after], employee_id=updated["owner"])
            before = after
    async with mcp_client(station, role="manager") as manager:
        ticket = await manager.call("task_board", task_id=task)
        assert ticket["grant_match"] and ticket["status"] == "review" and ticket["owner"] == "manager"
        assert ticket["steps"] == 4 and ticket["limits"] == "No additional owner restrictions"
        assert ticket["travel"]["wrist_flex"] == pytest.approx(8, abs=0.1)
        state = await manager.call("get_robot_state")
        assert not state["moving"] and state["state_revision"] > after["context"]["state_revision"]
        assert state["arm_landmarks_mm"] == after["context"]["arm_landmarks_mm"]
        closed = await manager.call(
            "task_board", task_id=task, action="complete", version=ticket["version"], note="Verified the tilt"
        )
        assert closed["status"] == "completed" and not closed["grant_match"]
        final = await manager.call("get_robot_state")
        assert final["mode"] == "manual" and not final["moving"]
    assert camera.await_count == org.upload.await_count == 7
    assert arm.team_task_id is None
    pairs = org.send.await_args_list[2:]
    assert pairs[0].args[1][0] == frames[-1]
    assert [call.kwargs["employee_id"] for call in pairs] == ["manipulation"] * 3 + ["manager"]
    for index, call in enumerate(pairs):
        assert task in call.args[0]
        assert [file["key"] for file in call.args[1]] == [f"frame-{8 + index}.jpg", f"frame-{9 + index}.jpg"]
        assert all(file["context"]["arm_landmarks_mm"] for file in call.args[1])
        if index:
            assert pairs[index - 1].args[1][1] == call.args[1][0]


async def test_dashboard_compares_attachment_context_by_original_upload_key(desk, dashboard, monkeypatch):
    station, org = desk
    monkeypatch.setattr(station.camera, "capture", AsyncMock(return_value=(b"image", "webcam")))
    view, _ = await station.capture(upload=True)
    file = view["attachments"][0]
    original = file["context"]
    changed = json.loads(json.dumps(original))
    changed["arm_landmarks_mm"]["fixed_tip"]["z"] -= 18
    files = [
        file,
        {**file, "context": changed},
        {**file, "context": {**original, "source": "phone"}},
        {"key": file["key"]},
        {**file, "key": "unrelated.jpg", "context": changed},
    ]
    org.inbox.return_value = {"result": [{"attachments": files}]}
    station.controller._joints["wrist_flex"]["position"] = 45
    response = await dashboard.get("/api/inbox?id=manager")
    shown = response.json()["result"][0]["attachments"]
    photo_id = station.photos[0][0]["id"]
    assert shown[0]["local_photo"]["id"] == photo_id
    assert "original_context" not in shown[0] and shown[4] == files[4]
    for item in shown[1:4]:
        assert item["original_context"] == original
    assert shown[1]["context"] == changed
    assert all("original_context" not in item for item in files)
    station.photos.clear()
    response = await dashboard.get("/api/inbox?id=manager")
    archived = response.json()["result"][0]["attachments"]
    assert archived[0]["local_photo"]["id"] == photo_id
    assert archived[1]["original_context"] == original and archived[-1] == files[-1]
    assert (await dashboard.get(f"/images/{photo_id}")).content == b"image"


async def test_capture_rejects_motion_and_omits_nonstationary_simulated_geometry(desk, monkeypatch):
    station, org = desk
    arm = station.controller
    camera = AsyncMock(return_value=(b"frame", "webcam"))
    monkeypatch.setattr(station.camera, "capture", camera)
    await arm.engage()
    async with arm._motion(arm.state()["state_revision"], None):
        with pytest.raises(RuntimeError, match="arm to stop"):
            await station.capture(upload=True)
    camera.assert_not_awaited()
    org.upload.assert_not_awaited()
    arm._joints["wrist_roll"]["speed"] = 1
    result, _ = await station.capture(upload=True)
    assert result["attachments"][0]["context"]["arm_landmarks_mm"] is None


@pytest.mark.parametrize("condition", ["still", "speed_before", "speed_after", "drift", "superseded"])
async def test_camera_brackets_frame_with_two_fresh_hardware_samples(desk, bus, monkeypatch, condition):
    station, org = desk
    arm = station.controller
    await arm.disconnect()
    arm.simulated = False
    await arm.connect("mock", "example")
    arm._poller.cancel()
    cached = station.robot_state()["arm_landmarks_mm"]
    bus.raw["wrist_roll"] += 30
    read = bus.sync_read
    checks = []

    def sample(register, **kwargs):
        values = read(register, **kwargs)
        if register == "Present_Speed":
            side = "before" if not checks else "after"
            values["wrist_roll"] = 8 if condition == "speed_" + side else 0
            checks.append(side)
        return values

    async def capture():
        assert checks == ["before"]
        if condition == "drift":
            bus.raw["wrist_roll"] += 1
        elif condition == "superseded":
            await arm.stop("Operator stop")
        return b"frame", "phone"

    monkeypatch.setattr(bus, "sync_read", sample)
    monkeypatch.setattr(station.camera, "capture", capture)
    if condition == "superseded":
        with pytest.raises(RuntimeError, match="moved"):
            await station.capture(upload=True)
        assert not station.photos
        org.upload.assert_not_awaited()
        return
    result, _ = await station.capture(upload=True)
    assert checks == ["before", "after"]
    landmarks = result["attachments"][0]["context"]["arm_landmarks_mm"]
    if condition == "still":
        assert landmarks and landmarks != cached and landmarks == station.robot_state()["arm_landmarks_mm"]
    else:
        assert landmarks is None
        assert station.photos[0][0]["arm_landmarks_mm"] is None
    assert bus.calls == ["connect"]


@pytest.mark.parametrize("outcome", ["success", "cancel", "failure", "switch"])
async def test_capture_upload_shared_with_sender_and_bound_to_owner(desk, monkeypatch, outcome):
    station, org = desk
    started, finish = asyncio.Event(), asyncio.Event()

    async def upload(_):
        started.set()
        await finish.wait()
        if outcome == "failure":
            raise RuntimeError("Upload failed")
        return "shared.jpg"

    org.upload.side_effect = upload
    monkeypatch.setattr(station.camera, "capture", AsyncMock(return_value=(b"frame", "webcam")))
    await station.verify()
    capture = asyncio.create_task(station.capture(upload=True))
    await asyncio.wait_for(started.wait(), timeout=2)
    photo = station.state()["captures"][0]
    assert "key" not in photo
    if outcome == "switch":
        await station.setup("settings", {"organization_id": "next"})
        finish.set()
        with pytest.raises(RuntimeError, match="changed during upload"):
            await capture
        assert not station.photos
        org.send.assert_not_awaited()
        return
    send = asyncio.create_task(station.send({"text": "Inspect", "photo": photo["id"]}))
    await asyncio.sleep(0)
    if outcome == "cancel":
        capture.cancel()
        with pytest.raises(asyncio.CancelledError):
            await capture
    finish.set()
    if outcome == "failure":
        for pending in (capture, send):
            with pytest.raises(RuntimeError, match="Upload failed"):
                await pending
        assert station.state()["captures"] == [photo]
        org.send.assert_not_awaited()
    else:
        await send
        assert station.state()["captures"][0]["key"] == "shared.jpg"
        files = org.send.await_args.args[1]
        assert files[0]["key"] == "shared.jpg"
        if outcome == "success":
            view, jpeg = await capture
            assert view["attachments"] == files and jpeg == b"frame"
    org.upload.assert_awaited_once_with(b"frame")
    assert not station._uploads


async def test_uncommanded_pose_change_during_capture_omits_geometry(desk, monkeypatch):
    station, org = desk
    org.upload.return_value = "photo.jpg"

    async def capture():
        station.controller._joints["gripper"]["position"] = 10
        return b"image", "phone"

    monkeypatch.setattr(station.camera, "capture", capture)
    revision = station.controller.state()["state_revision"]
    result, _ = await station.capture(upload=True)
    context = result["attachments"][0]["context"]
    assert context["state_revision"] == revision
    assert context["arm_landmarks_mm"] is None


async def test_dashboard_sends_message_and_capture_to_selected_employee(desk, dashboard, monkeypatch):
    station, org = desk
    org.verify.return_value["employees"].append({"employee_id": "roll", "robot": "ready"})
    monkeypatch.setattr(station.camera, "capture", AsyncMock(return_value=(b"image", "webcam")))
    photo, _ = await station.capture(upload=False)
    data = {"organization_id": "org", "employee_id": "roll", "text": "Inspect", "photo": photo["id"]}
    assert (await dashboard.post("/api/send", json=data)).is_success
    org.upload.assert_awaited_once_with(b"image")
    org.send.assert_awaited_once()
    assert org.send.await_args.kwargs["employee_id"] == "roll"
    text, files = org.send.await_args.args
    assert text == "Inspect" and files[0]["key"] == "photo.jpg"
    assert station.events[0]["action"] == "Employee message sent"
    assert station.events[0]["details"] == {"message_id": "message-1", "employee_id": "roll"}
    assert not station.controller.active_task_id


@pytest.mark.parametrize(
    "employee_id, motion, reason",
    [
        (None, False, "current employee"),
        ("", False, "current employee"),
        ("unknown", False, "current employee"),
        ("terminated", False, "current employee"),
        ("stale", False, "Reconnect"),
        ("roll", True, "general manager"),
    ],
)
async def test_invalid_recipient_rejected_before_upload_or_grant(
    desk, dashboard, employee_id, motion, reason
):
    station, org = desk
    org.verify.return_value["employees"].extend(
        [
            {"employee_id": "terminated", "employee_status": "terminated", "robot": "ready"},
            {"employee_id": "stale", "robot": "stale"},
            {"employee_id": "roll", "robot": "ready"},
        ]
    )
    await station.controller.engage()
    station.photos.append(({"id": "photo"}, b"image"))
    data = {
        **TASK,
        "organization_id": "org",
        "employee_id": employee_id,
        "arm_context": station.arm_context,
        "photo": "photo",
        "motion": motion,
        "state_revision": station.controller.state()["state_revision"],
    }
    response = await dashboard.post("/api/send", json=data)
    assert response.status_code == 400 and reason in response.json()["error"]
    org.upload.assert_not_awaited()
    org.send.assert_not_awaited()
    assert not station.controller.active_task_id


@pytest.mark.parametrize("malformed", [False, True])
async def test_motion_granted_only_on_explicit_task_and_revoked_on_uncertain_delivery(desk, malformed):
    station, org = desk
    await station.controller.engage()
    if malformed:
        org.send.return_value = {"message_status": "sent"}
    else:
        org.send.side_effect = RuntimeError("unconfirmed")
    with pytest.raises(RuntimeError, match="unconfirmed"):
        await station.send({**TASK, "state_revision": station.controller.state()["state_revision"]})
    org.send.assert_awaited_once()
    token = station.events[1]["details"]["task_id"]
    assert f"Authorized robot task ID: {token}\n" in org.send.await_args.args[0]
    assert token.startswith("task_")
    assert station.controller.state()["mode"] == "manual"
    assert station.controller.active_task_id is None
    stopped, grant, _ = station.events
    assert stopped["details"]["task_id"] == grant["details"]["task_id"] == token
    assert "unconfirmed" in stopped["details"]["reason"]
    assert station.state()["last_grant_end"] == {"task_id": token, "reason": stopped["details"]["reason"]}
    assert stopped["details"]["hold"]["verified"]


async def test_grant_controls_are_scoped_to_one_active_team_task(desk, dashboard):
    station, org = desk
    arm = station.controller
    await arm.engage()
    await station.send({**TASK, "state_revision": arm.state()["state_revision"]})
    task = arm.active_task_id
    assert task and station.state()["team_task_id"] == task and task not in str(station.robot_state())
    request = {"task_id": task}
    assert "remaining_seconds" not in station.state()
    assert (await dashboard.post("/api/extend-grant", json=request)).status_code == 400
    org.send.assert_awaited_once()
    revoked = await dashboard.post("/api/revoke-control", json=request)
    assert revoked.json()["hold"]["verified"] and revoked.json()["hold"] == station.events[0]["details"]["hold"]
    assert station.state()["team_task_id"] is None and arm.state()["engaged"]
    assert arm.last_grant_end == {**request, "reason": "Control revoked by operator"}
    new = arm.grant()
    for data in ({}, request):
        assert (await dashboard.post("/api/revoke-control", json=data)).status_code == 400
    assert arm.active_task_id == new
    stopped = await dashboard.post("/api/stop", json={})
    assert stopped.json()["hold"]["verified"]
    assert arm.last_grant_end == {"task_id": new, "reason": "Operator stop"}


async def test_checked_follow_up_keeps_the_ticket_but_unconfirmed_delivery_revokes_control(desk, dashboard):
    station, org = desk
    arm = station.controller
    await arm.engage()
    first = {**TASK, "state_revision": arm.state()["state_revision"]}
    await station.send(first)
    task = arm.team_task_id
    revision = arm.state()["state_revision"]
    with pytest.raises(RuntimeError, match="grant"):
        await station.send(first)
    org.send.assert_awaited_once()
    follow_up = {**TASK, "task_id": task, "state_revision": revision, "text": "Focus on the left side"}
    await station.send(follow_up)
    record = f"/api/task?id={task}"
    ticket = (await dashboard.get(record)).json()
    assert ticket["objective"] == TASK["text"] and ticket["owner"] == "manager"
    assert ticket["entries"][-1]["note"] == follow_up["text"] and ticket["grant_match"]
    assert org.verify.await_count == 2
    assert task in org.send.await_args.args[0]
    assert station.events[0]["details"]["task_id"] == task
    assert arm.state()["state_revision"] == revision
    await station.send({**follow_up, "motion": False, "text": "Status?"})
    assert org.send.await_args.args == ("Status?", [])
    assert "task_id" not in station.events[0]["details"]
    assert (await dashboard.get(record)).json() == ticket
    org.send.side_effect = RuntimeError("delivery failed")
    with pytest.raises(RuntimeError, match="delivery failed"):
        await station.send(follow_up)
    assert arm.team_task_id is None
    assert (await dashboard.get(record)).json()["status"] == "review"


async def test_follow_up_during_motion_leaves_the_assignment_and_grant_unchanged(desk):
    station, org = desk
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    ticket = station.board.read(task)
    async with arm._motion(arm.state()["state_revision"], task) as revision:
        with pytest.raises(RuntimeError, match="settle"):
            await station.send({**TASK, "task_id": task, "state_revision": revision})
        assert arm.team_task_id == task and arm.state()["moving"]
    assert station.board.read(task) == ticket
    org.send.assert_not_awaited()


async def test_stale_follow_up_never_creates_or_borrows_a_grant(desk):
    station, org = desk
    arm = station.controller
    await arm.engage()
    previous = arm.grant()
    await arm.stop("Revoked")
    for active in (False, True):
        current = arm.grant() if active else None
        with pytest.raises(RuntimeError, match="grant"):
            await station.send({**TASK, "task_id": previous, "state_revision": arm.state()["state_revision"]})
        assert arm.team_task_id == current
    org.verify.assert_not_awaited()
    org.send.assert_not_awaited()


async def test_revocation_during_follow_up_verification_wins(desk):
    station, org = desk
    arm = station.controller
    await arm.engage()
    task = arm.grant()

    async def revoke(*args):
        await arm.stop("Revoked")
        return org.verify.return_value

    org.verify.side_effect = revoke
    with pytest.raises(RuntimeError, match="grant ended"):
        await station.send({**TASK, "task_id": task, "state_revision": arm.state()["state_revision"]})
    assert arm.active_task_id is None
    org.send.assert_not_awaited()


async def test_inspector_grant_has_no_team_controls(desk, dashboard):
    station, _ = desk
    arm = station.controller
    await arm.engage()
    with arm.inspector_grant(arm.state()["state_revision"]) as (task, _):
        assert station.state()["inspector_active"] and station.state()["team_task_id"] is None
        assert (await dashboard.post("/api/revoke-control", json={"task_id": task})).status_code == 400
        assert arm.active_task_id == task


async def test_revocation_still_works_during_connection_loss(desk, dashboard):
    station, _ = desk
    arm = station.controller
    await arm.engage()
    request = {"task_id": arm.grant()}
    station.tunnel.url = ""
    station.dashboards.clear()
    assert (await dashboard.post("/api/revoke-control", json=request)).is_success
    assert arm.active_task_id is None


async def test_late_delivery_failure_does_not_interrupt_manual_move_after_takeover(desk):
    station, org = desk
    arm = station.controller
    await arm.engage()
    sending = asyncio.Event()
    failed = asyncio.Event()

    async def delayed_failure(*_, **kwargs):
        sending.set()
        await failed.wait()
        raise RuntimeError("delivery failed")

    org.send.side_effect = delayed_failure
    message = asyncio.create_task(station.send({**TASK, "state_revision": arm.state()["state_revision"]}))
    await asyncio.wait_for(sending.wait(), 1)
    await arm.stop("Control revoked by operator")
    move = asyncio.create_task(arm.move("wrist_roll", 3, arm.state()["state_revision"]))
    await asyncio.sleep(0)
    assert arm.state()["moving"]
    failed.set()
    with pytest.raises(RuntimeError, match="delivery failed"):
        await message
    assert (await move)["position"] == pytest.approx(3, abs=0.1)
    assert station.state()["last_grant_end"]["reason"] == "Control revoked by operator"


async def test_motor_tuning_is_local_and_confirms_a_single_joint(desk, dashboard):
    station, _ = desk
    state = station.state()
    assert "motor_tuning" not in station.robot_state()
    change = {"state_revision": state["state_revision"], "joint": "elbow_flex", "p": 24, "previous_p": 16}
    assert (await dashboard.post("/api/tune-motor", json=change)).status_code == 200
    assert (await dashboard.post("/api/tune-motor", json=change)).status_code == 400
    after = station.state()
    assert after["motor_tuning"] == {
        **state["motor_tuning"],
        "elbow_flex": {"p": 24, "i": 0, "d": 32, "original_p": 16},
    }
    assert after["joints"] == state["joints"] and not after["engaged"]
    event = next(e for e in station.events if e["action"] == "Motor tuned")
    assert event["details"]["previous_p"] == 16 and event["details"]["p"] == 24


async def test_manual_commands_require_live_dashboard_and_current_motor_confirmation(desk, dashboard):
    station, _ = desk
    arm = station.controller
    before = {"state_revision": arm.state()["state_revision"]}
    await arm.engage()
    current = {"state_revision": arm.state()["state_revision"]}
    station.dashboards.clear()
    for action in (
        "move",
        "test-joints",
        "calibrate-gripper",
        "connect",
        "disconnect",
        "read-gains",
        "tune-motor",
    ):
        response = await dashboard.post(
            f"/api/{action}", json={**current, "joint": "wrist_roll", "target": 3}
        )
        assert response.status_code == 400 and "dashboard" in response.json()["error"]
    station.dashboards.add(object())
    for action in ("connect", "disconnect", "read-gains", "tune-motor"):
        response = await dashboard.post(f"/api/{action}", json=before)
        assert response.status_code == 400 and "stale" in response.json()["error"]
    task_id = arm.grant()
    for action in ("disconnect", "read-gains", "tune-motor"):
        response = await dashboard.post(
            f"/api/{action}", json={"state_revision": arm.state()["state_revision"]}
        )
        assert response.status_code == 400 and "Stop motion" in response.json()["error"]
    assert arm.active_task_id == task_id
    station.dashboards.clear()
    assert (await dashboard.post("/api/stop", json={})).status_code == 200
    assert not arm.active_task_id and arm.state()["engaged"]


@pytest.mark.parametrize("interruption", ["stop", "lost-dashboard", "failed-read"])
async def test_connect_does_not_engage_after_interruption(desk, dashboard, monkeypatch, interruption):
    station, _ = desk
    arm = station.controller
    await arm.disconnect()
    request = {"state_revision": arm.state()["state_revision"]}
    started, resume = asyncio.Event(), asyncio.Event()

    async def first_read(**kwargs):
        started.set()
        await resume.wait()
        if interruption == "failed-read":
            raise RuntimeError("invalid encoder reading")

    monkeypatch.setattr(arm, "_sample", first_read)
    monkeypatch.setattr(arm, "_write", AsyncMock())
    connection = asyncio.create_task(dashboard.post("/api/connect", json=request))
    await asyncio.wait_for(started.wait(), 1)
    if interruption == "stop":
        stop = asyncio.create_task(arm.stop("Operator stop"))
        await asyncio.sleep(0)
    elif interruption == "lost-dashboard":
        station.dashboards.clear()
    resume.set()
    assert (await connection).status_code == 400
    if interruption == "stop":
        await stop
    arm._write.assert_not_awaited()
    assert not arm.state()["connected"] and not arm.state()["engaged"]
    assert not arm.active_task_id


@pytest.mark.parametrize("action", ["connect", "disconnect"])
async def test_cancelled_setup_never_leaves_a_half_open_bus(desk, dashboard, monkeypatch, action):
    station, _ = desk
    arm = station.controller
    await arm.disconnect()
    if action == "disconnect":
        await arm.connect("", "so101")
        await arm.engage()
    started, resume = asyncio.Event(), asyncio.Event()
    operation = "_connect" if action == "connect" else "_release"
    original = getattr(arm, operation)

    async def pause(*args):
        await original(*args)
        started.set()
        await resume.wait()

    monkeypatch.setattr(arm, operation, pause)
    request = dashboard.post(f"/api/{action}", json={"state_revision": arm.state()["state_revision"]})
    work = asyncio.create_task(request)
    await asyncio.wait_for(started.wait(), 1)
    work.cancel()
    await asyncio.sleep(0)
    resume.set()
    with pytest.raises(asyncio.CancelledError):
        await work
    assert not arm._connected and not arm.state()["engaged"] and not arm.transitioning


async def test_disconnect_requires_verified_release_and_preserves_link_on_failure(
    desk, dashboard, monkeypatch
):
    station, _ = desk
    arm = station.controller
    await arm.engage()
    with monkeypatch.context() as mock:
        mock.setattr(arm, "simulated", False)
        mock.setattr(arm, "_arm", Mock())
        mock.setattr(arm, "_read_raw", AsyncMock(return_value={"elbow_flex": 1}))
        result = await dashboard.post(
            "/api/disconnect", json={"state_revision": arm.state()["state_revision"]}
        )
        assert result.status_code == 400 and "confirm release" in result.json()["error"]
        arm._bus.disconnect.assert_not_called()
        assert arm.state()["connected"] and arm.state()["fault"]


async def test_dashboard_task_links_owner_message_and_original_observation_even_after_stop(desk):
    station, _ = desk
    arm = station.controller
    await arm.engage()
    await station.send({**TASK, "state_revision": arm.state()["state_revision"]})
    first = arm.active_task_id
    assert station.events[0]["action"] == "Manager message sent"
    assert station.events[0]["details"] == {
        "task_id": first,
        "message_id": "message-1",
        "employee_id": "manager",
    }
    pending = station.log("mcp", "capture_view", "pending", {})
    await arm.stop("operator")
    second = arm.grant()
    assert first and first != second
    event = station.log("mcp", "capture_view", "error", {"error": "busy"}, pending=pending)
    assert event["details"]["active_task_id"] == first
    assert "task_id" not in event["details"]


async def test_rejects_stale_manager_incomplete_team_and_disconnected_operator(desk):
    station, org = desk
    await station.controller.engage()
    org.verify.return_value["employees"][0]["robot"] = "stale"
    with pytest.raises(RuntimeError, match="manager"):
        await station.send({**TASK, "state_revision": station.controller.state()["state_revision"]})
    org.verify.return_value["employees"][0]["robot"] = "ready"
    org.verify.return_value["ready"] = False
    with pytest.raises(RuntimeError, match="team"):
        await station.send({**TASK, "state_revision": station.controller.state()["state_revision"]})
    org.verify.return_value["ready"] = True
    station.dashboards.clear()
    station.last_heartbeat = time.monotonic()
    with pytest.raises(RuntimeError, match="dashboard"):
        await station.send({**TASK, "state_revision": station.controller.state()["state_revision"]})
    assert station.controller.state()["mode"] == "manual"
    org.send.assert_not_awaited()


async def test_operator_heartbeat_loss_and_tunnel_exit_revoke_authority(desk):
    station, org = desk
    await station.controller.engage()
    await station.send({**TASK, "state_revision": station.controller.state()["state_revision"]})
    assert station.controller.state()["mode"] == "ai"
    task = station.controller.active_task_id
    station.dashboards.clear()
    station.last_heartbeat -= 60
    watcher = asyncio.create_task(station.watch_operator())
    try:
        async with asyncio.timeout(2):
            while station.controller.state()["mode"] == "ai":
                await asyncio.sleep(0.01)
    finally:
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher
    assert station.controller.state()["mode"] == "manual"
    assert station.state()["last_grant_end"] == {"task_id": task, "reason": "Dashboard connection lost"}
    station.dashboards.add(object())
    station.last_heartbeat = time.monotonic()
    await station.send({**TASK, "state_revision": station.controller.state()["state_revision"]})
    assert station.state()["last_grant_end"] is None
    await station.camera.pair(HOST)
    assert station.camera.state()["source"] == "phone"
    station.tunnel.url = ""
    await station.lost_tunnel()
    assert station.controller.state()["mode"] == "manual"
    assert station.state()["last_grant_end"]["reason"] == "Tunnel closed"
    assert station.camera.state()["source"] is None
    assert not station.verified_url
    assert org.send.await_count == 2


async def test_organization_lock_blocks_overlaps_and_active_task_configuration(desk):
    station, org = desk
    async with station.organization_lock:
        with pytest.raises(RuntimeError, match="in progress"):
            await station.send({**TASK, "state_revision": station.controller.state()["state_revision"]})
        with pytest.raises(RuntimeError, match="in progress"):
            await station.setup("staff", {})
    await station.controller.engage()
    await station.send({**TASK, "state_revision": station.controller.state()["state_revision"]})
    with pytest.raises(RuntimeError, match="task"):
        await station.setup("install", {})
    with pytest.raises(RuntimeError, match="task"):
        await station.setup("disconnect-organization", {})
    assert not station.organization_disconnected
    org.install_playbooks.assert_not_awaited()
    org.request_staffing.assert_not_awaited()


async def test_failed_tunnel_preference_write_closes_endpoint(desk, dashboard, monkeypatch):
    station, _ = desk
    station.tunnel.provider = "hostc"
    monkeypatch.setattr(station.tunnel, "start", AsyncMock())
    monkeypatch.setattr(station.tunnel, "stop", AsyncMock())
    monkeypatch.setattr(settings, "set_key", Mock(side_effect=OSError("private details")))
    response = await dashboard.post("/api/start-tunnel", json={"provider": "hostc"})
    assert response.status_code == 400 and "private details" not in response.text
    station.tunnel.stop.assert_awaited_once()
    assert station.settings.tunnel_provider == "cloudflare"


@pytest.mark.parametrize("action", ["disconnect-organization", "forget-organization", "provider-keys"])
async def test_stale_tab_cannot_change_another_organization(desk, dashboard, action):
    station, _ = desk
    response = await dashboard.post(f"/api/{action}", json={"organization_id": "old"})
    assert response.status_code == 400 and station.settings.owner_key
    assert station.settings.organization_id == "org"


async def test_provider_keys_update_only_the_connected_organization(desk, dashboard, mcp_client):
    station, org = desk
    org.details.return_value["has_anthropic_key"] = True
    await station.setup("settings", {"organization_id": "org"})
    assert station.state()["model_providers"] == ["Anthropic"]
    team = await station.verify()
    assert station.state()["model_providers"] == []
    org.update_provider_keys.return_value = ["OpenAI"]
    data = {"organization_id": "org", "openai_key": "private-input"}
    async with mcp_client(station) as public:
        assert (await public.post("/api/provider-keys", json=data)).status_code == 404
    result = await dashboard.post("/api/provider-keys", json=data)
    assert result.json() == team["model_providers"] == station.state()["model_providers"] == ["OpenAI"]
    assert "private-input" not in str((station.events, station.state(), settings.CONFIG_FILE.read_text()))
    org.update_provider_keys.side_effect = RuntimeError("Unavailable")
    assert (await dashboard.post("/api/provider-keys", json=data)).status_code == 400
    assert station.state()["model_providers"] == ["OpenAI"]
    await station.setup("disconnect-organization", {})
    assert station.state()["model_providers"] == []
    assert (await dashboard.post("/api/provider-keys", json=data)).status_code == 400
    assert org.update_provider_keys.await_count == 2


async def test_provider_keys_cannot_change_during_authorized_motion(desk, dashboard):
    station, org = desk
    await station.controller.engage()
    task = station.controller.grant()
    data = {"organization_id": "org", "remove_openai_key": True}
    result = await dashboard.post("/api/provider-keys", json=data)
    assert result.status_code == 400 and "Stop the current task" in result.text
    assert station.controller.active_task_id == task
    org.update_provider_keys.assert_not_awaited()


async def test_secret_redaction_covers_nested_messages_and_events(desk):
    station, _ = desk
    values = [station.settings.robot_key, station.settings.owner_key, "task_" + "a" * 32]
    payload = {"messages": [{"response": " • ".join(values)}], "valid": True, "position": 13.2}
    station.log("dashboard", "Authorization", "success", payload)
    transport = httpx.ASGITransport(app=dashboard_app(station, 8765))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
        events = (await client.get("/api/activity")).json()
    assert events == list(station.events)
    assert events[0]["details"]["messages"][0]["response"] == f"[private] • [private] • {values[2]}"
    assert not any(value in json.dumps([station.redact(payload), station.state()]) for value in values)
    assert station.redact(payload)["position"] == 13.2


@pytest.mark.parametrize(
    "action,method",
    [
        ("organizations", "organizations"),
        ("create-organization", "create_organization"),
        ("settings", "details"),
    ],
)
async def test_failed_organization_setup_preserves_current_connection(desk, monkeypatch, action, method):
    station, org = desk
    team = await station.verify()
    station.photos.append(({"id": "existing"}, b"image"))
    keys = station.settings.owner_key, station.settings.robot_key
    monkeypatch.setattr(station.settings, "save_organization", Mock())
    getattr(org, method).side_effect = RuntimeError("unavailable")
    with pytest.raises(RuntimeError, match="unavailable"):
        await station.setup(action, {"owner_key": "new-key", "name": "New", "organization_id": "next"})
    station.settings.save_organization.assert_not_called()
    assert (station.settings.owner_key, station.settings.robot_key) == keys
    assert station.settings.organization_id == "org" and station.find_photo("existing")[1] == b"image"
    assert station.team is team and station.verified_url == HOST + "/mcp"


async def test_saved_connection_and_rotated_robot_key_survive_restart(desk):
    station, _ = desk
    station.settings.save_arm(CONFIG)
    await station.verify()
    station.photos.append(({"id": "previous"}, b"previous-owner"))
    old_key = station.settings.robot_key
    view = await station.setup("settings", {"organization_id": "next", "owner_key": "new-user-key"})
    assert station.settings.owner_key == "new-user-key" and view["has_owner_key"]
    assert "new-user-key" not in json.dumps(view)
    assert not station.photos and not station.team and not station.verified_url
    robot_key = station.settings.robot_key
    assert robot_key != old_key
    await station.setup("settings", {"organization_id": "next", "robot_key": "unexpected-override"})
    assert station.settings.robot_key == robot_key and station.settings.owner_key == "new-user-key"
    loaded = Settings.load()
    assert loaded.public() == view
    assert loaded.owner_key == "new-user-key" and loaded.robot_key == robot_key
    assert loaded.robot_key not in json.dumps(station.state())


async def test_disconnect_preserves_settings_and_requires_reconnection(desk):
    station, org = desk
    config = station.settings
    config.save_organization("org", config.owner_key)
    original = settings.CONFIG_FILE.read_bytes()
    await station.verify()
    await station.controller.engage()
    station.photos.append(({"id": "existing"}, b"image"))
    await station.setup("disconnect-organization", {})
    assert station.state()["organization_disconnected"]
    assert not station.team and not station.verified_url
    assert station.controller.state()["connected"] and station.tunnel.url == HOST
    assert not station.photos
    assert settings.CONFIG_FILE.read_bytes() == original
    with pytest.raises(ValueError, match="Connect"):
        await station.send({"text": "Inspect"})
    org.send.assert_not_awaited()
    org.details.side_effect = RuntimeError("Unavailable")
    with pytest.raises(RuntimeError, match="Unavailable"):
        await station.setup("settings", {"organization_id": "org"})
    assert station.organization_disconnected
    org.details.side_effect = None
    await station.setup("settings", {"organization_id": "org"})
    assert not station.organization_disconnected
    assert settings.CONFIG_FILE.read_bytes() == original
    assert await station.verify()


async def test_forgetting_connection_removes_credentials_and_revokes_previous_team(desk):
    station, _ = desk
    await station.verify()
    station.photos.append(({"id": "private"}, b"private"))
    config = station.settings
    config.save_arm(CONFIG)
    config.save_organization("org", config.owner_key)
    previous = config.robot_key
    await station.setup("forget-organization", {})
    restored = Settings.load()
    assert not restored.owner_key and not restored.organization_id
    assert restored.robot_key == config.robot_key != previous
    assert restored.port == CONFIG["port"]
    assert not station.photos and not station.team and not station.verified_url
    assert "private-owner-key" not in settings.CONFIG_FILE.read_text()


async def test_partial_write_never_replaces_live_connection(desk, monkeypatch):
    station, _ = desk
    config = station.settings
    config.save_organization("org", config.owner_key)
    old = (config.owner_key, config.organization_id, config.robot_key)
    original = settings.CONFIG_FILE.read_bytes()
    write = settings.set_key

    def fail_on_secret(path, key, *args, **kwargs):
        if key == "PROMPT_FUNCTIONS_API_KEY":
            raise OSError("write failed")
        return write(path, key, *args, **kwargs)

    monkeypatch.setattr(settings, "set_key", fail_on_secret)
    with pytest.raises(OSError, match="write failed"):
        await station.setup("settings", {"organization_id": "other", "owner_key": "other-owner"})
    assert (config.owner_key, config.organization_id, config.robot_key) == old
    assert settings.CONFIG_FILE.read_bytes() == original
    assert list(settings.CONFIG_FILE.parent.iterdir()) == [settings.CONFIG_FILE]


async def test_robot_key_cannot_be_submitted_as_user_key(desk):
    station, org = desk
    with pytest.raises(ValueError, match="separate"):
        await station.setup("organizations", {"owner_key": station.settings.robot_key})
    org.organizations.assert_not_awaited()


async def test_local_setup_persists_without_remote_access(desk):
    station, org = desk
    station.settings = Settings()
    arm = {"port": "/dev/tty.usbmodem1", "robot_id": "desk"}
    async with station.organization_lock:
        result = await station.setup("arm-settings", {**arm, "owner_key": "ignored"})
    assert "ignored" not in settings.CONFIG_FILE.read_text()
    assert Settings.load().public() == result
    assert not org.mock_calls
    assert station.state()["joint_test"] == station.controller.joint_test


async def test_concurrent_dashboard_writes_preserve_unrelated_settings():
    config = Settings.load()
    await asyncio.gather(
        asyncio.to_thread(config.save_arm, CONFIG),
        asyncio.to_thread(config.save_organization, "org", "user-key"),
        asyncio.to_thread(config.save_tunnel_provider, "hostc"),
    )
    loaded = Settings.load()
    assert loaded.public() == {**CONFIG, "has_owner_key": True}
    assert loaded.owner_key == "user-key" and loaded.robot_key == config.robot_key
    assert loaded.tunnel_provider == "hostc"


async def test_arm_save_preserves_existing_team_and_secret_settings(desk, monkeypatch):
    station, _ = desk
    station.settings.save_organization("org", station.settings.owner_key)
    team = await station.verify()
    keys = station.settings.owner_key, station.settings.robot_key
    arm = {"robot_id": "follower", "port": "/dev/tty.new"}
    await station.setup("arm-settings", {**arm, "organization_id": "ignored"})
    loaded = Settings.load()
    assert loaded.public() == {**CONFIG, **arm, "has_owner_key": True}
    assert (loaded.owner_key, loaded.robot_key) == keys
    assert (station.settings.owner_key, station.settings.robot_key) == keys
    assert station.team is team and station.verified_url == HOST + "/mcp"
    await station.controller.engage()
    monkeypatch.setattr(station.controller, "simulated", False)
    assert station.controller.state()["connected"]
    with pytest.raises(RuntimeError, match="Disconnect"):
        await station.setup("arm-settings", CONFIG)
    assert station.settings.robot_id == "follower"


async def test_discovery_prefers_tty_and_lists_only_follower_files(monkeypatch, tmp_path):
    dev = tmp_path / "dev"
    directory = tmp_path / "so_follower"
    dev.mkdir()
    detected = []
    monkeypatch.setitem(sys.modules, "serial.tools.list_ports", Mock(comports=lambda: detected))
    monkeypatch.setitem(
        sys.modules, "lerobot.utils.constants", Mock(HF_LEROBOT_CALIBRATION=tmp_path, ROBOTS=".")
    )
    assert settings.discover_arm() == {"ports": [], "robot_ids": []}
    for name in [
        "tty.usbmodem1",
        "cu.usbmodem1",
        "cu.usbserial2",
        "tty.Bluetooth-Incoming-Port",
        "cu.debug-console",
        "cu.WirelessHeadphones",
        "tty0",
    ]:
        (dev / name).touch()
        detected.append(Mock(device=str(dev / name), vid=42 if "usb" in name else None))
    directory.mkdir()
    for name in ["workbench.json", "so101.json", "backup.txt"]:
        (directory / name).touch()
    (directory / "not-a-file.json").mkdir()
    assert settings.discover_arm() == {
        "ports": [str(dev / "cu.usbserial2"), str(dev / "tty.usbmodem1")],
        "robot_ids": ["so101", "workbench"],
    }
    detected[:] = [Mock(device=name, vid=None) for name in ("COM10", "ttyACM0", "ttyUSB1", "tty0")]
    assert settings.discover_arm()["ports"] == ["COM10", "ttyACM0", "ttyUSB1"]


async def test_discovery_requires_hardware_dependencies_only_on_demand(monkeypatch):
    monkeypatch.setitem(sys.modules, "lerobot.utils.constants", None)
    with pytest.raises(RuntimeError, match="requirements.txt"):
        settings.discover_arm()


@pytest.mark.parametrize("port,robot_id", [("", "arm"), ("/dev/usb", "../wrong"), ("/dev/usb", ".")])
async def test_invalid_arm_settings_leave_existing_file_unchanged(port, robot_id):
    path = settings.CONFIG_FILE
    path.write_text("ARM_ID=example")
    with pytest.raises(ValueError):
        Settings().save_arm({"port": port, "robot_id": robot_id})
    assert path.read_text() == "ARM_ID=example"


async def test_hardware_groups_available_on_startup_without_authorizing_motion(bus):
    config = Settings.load()
    station = Station(config, False, config.dashboard_port + 1)
    try:
        state = station.state()
        assert state["group_mode"] == "team"
        assert not state["connected"] and not state["engaged"] and not state["team_task_id"]
        assert not bus.calls
        await station.controller.connect("mock", "so101")
        assert station.state()["mode"] == "disconnected"
        assert bus.calls == ["connect"]
        assert not station.controller.active_task_id
    finally:
        await station.close()


async def test_manual_config_prefills_setup_without_connecting(monkeypatch):
    text = (
        "ARM_PORT=COM5\nARM_ID=desk\nPROMPT_FUNCTIONS_ORGANIZATION_ID=example\n"
        "TUNNEL_PROVIDER=HostC\nDASHBOARD_PORT=9000\n"
    )
    settings.CONFIG_FILE.write_text(text)
    config = Settings.load()
    assert config.public() == {
        "port": "COM5",
        "robot_id": "desk",
        "organization_id": "example",
        "has_owner_key": False,
    }
    assert config.dashboard_port == 9000
    assert config.robot_key == Settings.load().robot_key
    station = Station(config, False, config.dashboard_port + 1)
    try:
        assert not station.state()["connected"]
        assert station.tunnel.provider == "hostc" and not station.tunnel.reader
        assert not station.tunnel.url and not station.team
        monkeypatch.setattr(station.tunnel, "start", AsyncMock())
        origin = "http://127.0.0.1:9000"
        transport = httpx.ASGITransport(app=dashboard_app(station, config.dashboard_port))
        async with httpx.AsyncClient(
            transport=transport, base_url=origin, headers={"Origin": origin}
        ) as client:
            assert (await client.post("/api/start-tunnel", json={})).is_success
        station.tunnel.start.assert_awaited_once_with("hostc")
    finally:
        await station.close()
    assert settings.CONFIG_FILE.read_text().startswith(text)


async def test_first_start_creates_a_private_config_and_reuses_robot_key(monkeypatch, tmp_path):
    path = tmp_path / "local" / ".config"
    monkeypatch.setattr(settings, "CONFIG_FILE", path)
    config = Settings.load()
    assert config.public() == Settings().public()
    assert config.dashboard_port == 8765 and config.tunnel_provider == "cloudflare"
    assert list(path.parent.iterdir()) == [path]
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    restarted = Settings.load(dashboard_port=65533)
    assert restarted.dashboard_port == 65533
    assert Settings.load().dashboard_port == 8765
    restarted.save_dashboard_port()
    assert Settings.load().dashboard_port == 65533
    assert Settings.load().robot_key == config.robot_key


@pytest.mark.parametrize("value", ["0", "65534", "-1", "abc"])
async def test_invalid_dashboard_port_can_be_overridden_from_cli(value):
    settings.CONFIG_FILE.write_text(f"DASHBOARD_PORT={value}\n")
    with pytest.raises(ValueError, match="65533"):
        Settings.load()
    assert Settings.load(dashboard_port=8765).dashboard_port == 8765


async def test_invalid_tunnel_choice_is_rejected_before_launch():
    settings.CONFIG_FILE.write_text("TUNNEL_PROVIDER=wrong-provider\n")
    with pytest.raises(ValueError, match="cloudflare or hostc"):
        Settings.load()


async def test_dashboard_keeps_manual_edits_and_literal_secret_characters(desk, monkeypatch, tmp_path):
    station, _ = desk
    settings.CONFIG_FILE.write_text("# Custom settings\nDASHBOARD_PORT=9000\nOTHER='keep me'\n")
    workdir = tmp_path / "other"
    workdir.mkdir()
    (workdir / ".config").write_text("PROMPT_FUNCTIONS_API_KEY=wrong-file")
    monkeypatch.chdir(workdir)
    station.settings = Settings.load()
    assert not station.settings.owner_key
    key = r"key-${LITERAL}='foo'#\\bar"
    await station.setup("settings", {"organization_id": "org", "owner_key": key})
    restored = Settings.load()
    assert restored.owner_key == key and restored.robot_key == station.settings.robot_key
    assert restored.organization_id == "org" and restored.dashboard_port == 9000
    assert "# Custom settings\n" in settings.CONFIG_FILE.read_text()
    assert "OTHER='keep me'" in settings.CONFIG_FILE.read_text()
    visible = repr(restored) + json.dumps(station.state())
    assert all(secret not in visible for secret in (key, restored.robot_key))
    assert "PROMPT_FUNCTIONS_API_KEY" not in os.environ and "ROBOT_MCP_API_KEY" not in os.environ
    if os.name == "posix":
        assert settings.CONFIG_FILE.stat().st_mode & 0o777 == 0o600


async def test_explicit_private_signing_key_is_retained(monkeypatch):
    monkeypatch.setenv("ROBOT_ACCESS", "scoped")
    monkeypatch.setenv("ROBOT_MCP_API_KEY", "robot-key-from-process-environment")
    first = Settings.load()
    assert Settings.load().robot_key == first.robot_key == "robot-key-from-process-environment"


async def test_process_keys_do_not_leak_to_subprocesses_or_restore_a_previous_team(monkeypatch):
    monkeypatch.setenv("PROMPT_FUNCTIONS_API_KEY", "process-owner")
    monkeypatch.setenv("ROBOT_MCP_API_KEY", "robot-key-from-process-environment")
    config = Settings.load()
    assert config.owner_key == "process-owner"
    assert config.robot_key != "robot-key-from-process-environment"
    assert "PROMPT_FUNCTIONS_API_KEY" not in os.environ and "ROBOT_MCP_API_KEY" not in os.environ
    assert "process-owner" not in settings.CONFIG_FILE.read_text()
    config.save_organization("first", config.owner_key)
    config.save_organization("second", "new-owner")
    monkeypatch.setenv("ROBOT_MCP_API_KEY", "robot-key-from-process-environment")
    monkeypatch.setenv("PROMPT_FUNCTIONS_API_KEY", "process-owner")
    loaded = Settings.load()
    assert loaded.owner_key == "new-owner" and loaded.robot_key == config.robot_key
    assert loaded.robot_key != "robot-key-from-process-environment"


@pytest.mark.parametrize(
    "bad", ["short", "contains spaces in the robot key", "invalid-" + "é" * 30, "a" * 32]
)
async def test_invalid_or_shared_robot_key_rejected_without_echoing(bad, monkeypatch):
    monkeypatch.setenv("PROMPT_FUNCTIONS_API_KEY", "a" * 32)
    monkeypatch.setenv("ROBOT_MCP_API_KEY", bad)
    with pytest.raises(ValueError, match="ROBOT_MCP_API_KEY") as error:
        Settings.load()
    assert bad not in str(error.value)


@pytest.mark.parametrize("motion", [True, False])
async def test_message_size_checked_before_upload_or_motion_grant(desk, motion):
    station, org = desk
    arm = station.controller
    await arm.engage()
    suffix = motion_message("", "task_" + "0" * 32, True) if motion else ""
    text = "x" * (15 * 1024 - len(suffix.encode()) - 2)
    data = {"motion": motion, "state_revision": arm.state()["state_revision"]}
    with pytest.raises(ValueError, match="15 KiB"):
        await station.send({**data, "text": text + "€", "photo": "photo"})
    org.upload.assert_not_awaited()
    org.verify.assert_not_awaited()
    org.send.assert_not_awaited()
    assert not arm.active_task_id and not arm.last_grant_end
    await station.send({**data, "text": text + "é"})
    assert len(org.send.await_args.args[0].encode()) == 15 * 1024


@pytest.mark.parametrize("change", ["access", "role", "python", "operator", "assignment", "unassigned"])
async def test_verified_access_drift_revokes_an_active_grant(desk, change):
    station, org = desk
    arm = station.controller
    await arm.engage()
    operator = {
        "employee_id": "first", "specialty": "manipulation", "role_aligned": False,
        "role": "Specialty: manipulation\nCustom work", "robot": "ready", "python": "ready",
    }
    people = org.verify.return_value["employees"]
    people.append(operator)
    await station.send({**TASK, "state_revision": arm.state()["state_revision"]})
    task = arm.team_task_id
    org.verify.side_effect = RuntimeError("Service unavailable")
    with pytest.raises(RuntimeError, match="unavailable"):
        await station.verify()
    assert arm.team_task_id == task
    org.verify.side_effect = None
    operator["title"] = "Bench specialist"
    operator["role_aligned"] = True
    people.append({"employee_id": "other", "robot": "ready"})
    await station.verify()
    assert arm.team_task_id == task
    if change == "access":
        operator["robot"] = "missing"
    elif change == "role":
        operator["role"] += " changed"
    elif change == "python":
        operator["python"] = "missing"
    elif change == "operator":
        operator["employee_id"] = "replacement"
    elif change == "assignment":
        operator["specialty"] = "learning"
    else:
        people[-1]["robot"] = "stale"
    await station.setup("verify", {})
    assert not arm.team_task_id
    assert arm.last_grant_end == {"task_id": task, "reason": "Team roles or robot access changed"}


@pytest.mark.parametrize("change", ["missing", "duplicate", "edited"])
async def test_confirmed_guide_drift_ends_grant_but_a_read_failure_does_not(desk, change):
    station, org = desk
    arm = station.controller
    await arm.engage()
    team = org.verify.return_value
    team["playbooks"] = [{"name": "Motion", "body": "Custom instructions", "content_version": 1}]
    await station.send({**TASK, "state_revision": arm.state()["state_revision"]})
    task = arm.team_task_id
    team["playbooks"][0]["content_version"] = 2
    await station.verify()
    assert arm.team_task_id == task
    team.update(ready=False, policy_issues=[{"status": "unreadable"}], playbooks=[])
    await station.verify()
    assert task and arm.team_task_id == task
    if change == "missing":
        team.update(missing_playbooks=["Motion"], policy_issues=[])
    elif change == "edited":
        team.update(ready=True, policy_issues=[], playbooks=[{"name": "Motion", "body": "Revised"}])
    else:
        team.update(policy_issues=[{"status": change}])
    await station.verify()
    assert not arm.team_task_id
    assert arm.last_grant_end["task_id"] == task and "playbooks changed" in arm.last_grant_end["reason"]


async def test_invalid_robot_access_ends_the_grant_before_a_follow_up(desk):
    station, org = desk
    arm = station.controller
    await arm.engage()
    await station.send({**TASK, "state_revision": arm.state()["state_revision"]})
    org.verify.side_effect = ValueError("Duplicate robot credential")
    with pytest.raises(ValueError, match="Duplicate"):
        await station.send(
            {**TASK, "state_revision": arm.state()["state_revision"], "task_id": arm.team_task_id}
        )
    assert not arm.team_task_id and "robot access" in arm.last_grant_end["reason"]
    org.send.assert_awaited_once()


async def test_each_new_grant_rechecks_hosted_team_before_upload(desk):
    station, org = desk
    await station.controller.engage()
    cached = await station.verify()
    org.verify.return_value = {**cached, "ready": False}
    await station.send({"text": "Inspect the team"})
    org.verify.assert_awaited_once()
    org.send.reset_mock()
    station.photos.append(({"id": "still"}, b"image"))
    with pytest.raises(RuntimeError, match="complete team"):
        await station.send({**TASK, "photo": "still", "state_revision": station.state()["state_revision"]})
    assert org.verify.await_count == 2 and not station.team["ready"]
    assert not station.controller.active_task_id
    org.upload.assert_not_awaited()
    org.send.assert_not_awaited()


@pytest.mark.parametrize("phase", ["verify", "reconnect", "upload", "upload-reconnect"])
async def test_endpoint_change_during_task_preparation_never_grants_motion(desk, monkeypatch, phase):
    station, org = desk
    await station.controller.engage()
    monkeypatch.setattr(station.camera, "capture", AsyncMock(return_value=(b"image", "webcam")))
    photo, _ = await station.capture(upload=False)

    async def change_endpoint(*args):
        if "reconnect" in phase:
            station.tunnel.losses += 1
        else:
            station.tunnel.url = "https://other.trycloudflare.com"
        return "capture.jpg" if phase.startswith("upload") else org.verify.return_value

    operation = org.upload if phase.startswith("upload") else org.verify
    operation.side_effect = change_endpoint
    with pytest.raises(RuntimeError, match="Verify"):
        await station.send(
            {**TASK, "photo": photo["id"], "state_revision": station.state()["state_revision"]}
        )
    operation.assert_awaited_once()
    assert not station.controller.active_task_id
    org.send.assert_not_awaited()
    if not phase.startswith("upload"):
        org.upload.assert_not_awaited()
        assert station.team is station.verified_url is None


async def test_verification_failure_clears_previous_motion_readiness(desk):
    station, org = desk
    await station.controller.engage()
    assert (await station.verify())["ready"]
    org.verify.side_effect = RuntimeError("verification failed")
    with pytest.raises(RuntimeError, match="verification failed"):
        await station.verify()
    with pytest.raises(RuntimeError):
        await station.send({**TASK, "state_revision": station.controller.state()["state_revision"]})
    org.send.assert_not_awaited()
    assert station.controller.state()["mode"] == "manual"


async def test_redaction_preserves_json_structure_on_short_mistyped_key(desk):
    station, _ = desk
    station.settings.owner_key = "1"
    payload = {"count": 1, "reading": 31.2, "message": "key 1 supplied", "nested": ["1", True, None]}
    result = station.redact(payload)
    assert result["count"] == 1 and result["reading"] == 31.2
    assert "1" not in result["message"] and result["nested"][0] != "1"
    assert result["nested"][1:] == [True, None]


@pytest.mark.parametrize("shutdown", [False, True])
async def test_stop_during_upload_prevents_late_authorization(desk, monkeypatch, shutdown):
    station, org = desk
    await station.controller.engage()
    await station.verify()
    monkeypatch.setattr(station.camera, "capture", AsyncMock(return_value=(b"image", "webcam")))
    photo, _ = await station.capture(upload=False)

    async def delayed_upload(jpeg):
        if shutdown:
            await station.close()
        else:
            await station.controller.stop("Operator stop")
        return "late-photo.jpg"

    org.upload.side_effect = delayed_upload
    with pytest.raises(RuntimeError):
        await station.send(
            {**TASK, "photo": photo["id"], "state_revision": station.controller.state()["state_revision"]}
        )
    org.upload.assert_awaited_once()
    org.send.assert_not_awaited()
    if shutdown:
        assert not station.controller.state()["connected"]
    else:
        assert station.controller.state()["mode"] == "manual"
    assert station.controller.active_task_id is None


async def test_authorization_requires_explicit_consent_and_current_confirmation(desk):
    station, org = desk
    await station.controller.engage()
    revision = station.controller.state()["state_revision"]
    with pytest.raises(ValueError, match="explicitly"):
        await station.send({**TASK, "motion": "false", "state_revision": revision})
    assert not station.controller.motion_active
    await station.controller.stop("Operator cancelled")
    for stale in [None, revision, True]:
        with pytest.raises(RuntimeError, match="Arm state changed"):
            await station.send({**TASK, "state_revision": stale})
    org.send.assert_not_awaited()
    assert station.controller.active_task_id is None


@pytest.mark.parametrize("extra", [{"unknown": None}, {"motoin": False}, {"limit": {"steps": 1}}])
async def test_send_rejects_unknown_fields_before_side_effects(desk, extra):
    station, org = desk
    await station.controller.engage()
    data = {**TASK, "state_revision": station.state()["state_revision"], "photo": "photo", **extra}
    for motion in (True, False):
        with pytest.raises(ValueError, match="Unknown message field"):
            await station.send({**data, "motion": motion})
    assert not station.controller.active_task_id
    org.verify.assert_not_awaited()
    org.upload.assert_not_awaited()
    org.send.assert_not_awaited()


@pytest.mark.parametrize("data", [{}, {"text": None}, {"text": 42}])
async def test_send_requires_message_text(desk, dashboard, data):
    _, org = desk
    response = await dashboard.post("/api/send", json={"organization_id": "org", **data})
    assert response.status_code == 400 and "Enter a message" in response.json()["error"]
    org.verify.assert_not_awaited()
    org.send.assert_not_awaited()


@pytest.mark.parametrize("simulated", [False, True])
async def test_owner_motion_uses_one_grant_without_follow_up_confirmation(desk, monkeypatch, simulated):
    station, org = desk
    arm = station.controller
    await arm.engage()
    with monkeypatch.context() as scoped:
        scoped.setattr(arm, "simulated", simulated)
        arm.last_read = time.monotonic()
        await station.send({**TASK, "state_revision": station.state()["state_revision"]})
        text, attachments = org.send.await_args.args
        label = "\nSimulation only." if simulated else ""
        assert text == f"{TASK['text']}\n\nAuthorized robot task ID: {arm.active_task_id}{label}"
        assert not attachments


async def test_connect_preserves_manager_identity_without_loading_inbox_or_verifying_team(desk):
    station, org = desk
    await station.setup("settings", {"organization_id": "org"})
    state = station.state()
    org.details.assert_awaited_once()
    org.verify.assert_not_awaited()
    org.inbox.assert_not_awaited()
    assert state["organization_name"] == "Robot Arm Operations" and state["manager_id"] == "manager"
    assert not station.team
    org.verify.side_effect = RuntimeError("team unavailable")
    with pytest.raises(RuntimeError, match="team unavailable"):
        await station.setup("verify", {})
    assert station.state()["manager_id"] == "manager"
    await station.setup("disconnect-organization", {})
    assert station.state()["organization_name"] is None and station.state()["manager_id"] is None


async def test_dashboard_socket_accepts_only_state_heartbeats(desk):
    station, _ = desk
    station.dashboards.clear()
    app = dashboard_app(station, 8765)
    local = b"127.0.0.1:8765"
    scope = {
        "type": "websocket",
        "path": "/live",
        "headers": [(b"host", local), (b"origin", b"http://" + local)],
    }
    station.last_heartbeat = 0
    receive = AsyncMock(
        side_effect=[
            {"type": "websocket.connect"},
            {"type": "websocket.receive", "text": "hold:21"},
        ]
    )
    await app(scope, receive, AsyncMock())
    assert not station.last_heartbeat and not station.dashboards
    receive = AsyncMock(
        side_effect=[
            {"type": "websocket.connect"},
            {"type": "websocket.receive", "text": "state"},
            {"type": "websocket.disconnect", "code": 1001},
        ]
    )
    send = AsyncMock()
    await app(scope, receive, send)
    assert station.last_heartbeat and send.await_count == 2 and not station.dashboards


async def test_idle_dashboard_tabs_and_disconnect_cleanup(desk):
    station, _ = desk
    station.dashboards.clear()
    app = dashboard_app(station, 8765)
    local = b"127.0.0.1:8765"
    scope = {
        "type": "websocket",
        "path": "/live",
        "headers": [(b"host", local), (b"origin", b"http://" + local)],
    }
    tabs = []
    try:
        for _ in range(2):
            incoming, outgoing = asyncio.Queue(), asyncio.Queue()
            tabs.append(asyncio.create_task(app(scope.copy(), incoming.get, outgoing.put)))
            await incoming.put({"type": "websocket.connect"})
            await incoming.put({"type": "websocket.receive", "text": "state"})
            assert (await asyncio.wait_for(outgoing.get(), 1))["type"] == "websocket.accept"
            assert (await asyncio.wait_for(outgoing.get(), 1))["type"] == "websocket.send"
        station.last_heartbeat -= 60
        assert len(station.dashboards) == 2
        station.require_dashboard()
        await incoming.put({"type": "websocket.disconnect", "code": 1001})
        await asyncio.wait_for(tabs[-1], 1)
        assert len(station.dashboards) == 1
        station.require_dashboard()
    finally:
        for tab in tabs:
            tab.cancel()
        await asyncio.gather(*tabs, return_exceptions=True)
    assert not station.dashboards


async def test_inspector_runs_the_same_sdk_tools_without_tunnel_or_owner_access(desk, dashboard, mcp_client):
    station, org = desk
    async with mcp_client(station) as remote:
        tools = (await remote.rpc("tools/list", {}))["tools"]
        state = await remote.call("get_robot_state")
    station.tunnel.url = None
    station.organization_disconnected = True
    for method, params in (("tools/list", {}), ("tools/call", {"name": "get_robot_state", "arguments": {}})):
        response = await dashboard.post("/api/inspector", json={"method": method, "params": params})
        assert response.status_code == 200
        assert (
            station.settings.robot_key not in response.text
            and station.settings.owner_key not in response.text
        )
        exchange = response.json()
        assert exchange["request"] == {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        assert exchange["response"]["id"] == 1 and exchange["elapsed_ms"] >= 0
        result = exchange["response"]["result"]
        if method == "tools/list":
            assert result["tools"] == [tool for tool in tools if tool["name"] != "task_board"]
        else:
            assert result["structuredContent"] == state
    assert station.events[0]["kind"] == "inspector"
    org.send.assert_not_awaited()


@pytest.mark.parametrize(
    "payload",
    [
        {"method": "initialize", "params": {}},
        {"method": "tools/list", "params": {"cursor": "next"}},
        {"method": "tools/call", "params": {"name": "other", "arguments": {}}},
        {"method": "tools/call", "params": {"name": "task_board", "arguments": {}}},
        {
            "method": "tools/call",
            "params": {"name": "capture_view", "arguments": {}},
            "organization_id": "org",
        },
        {
            "method": "tools/call",
            "params": {"name": "capture_view", "arguments": {}},
            "confirmed": True,
            "organization_id": "old",
        },
        {
            "method": "tools/call",
            "params": {"name": "move_joint", "arguments": {"task_id": "borrowed"}},
            "confirmed": True,
        },
    ],
)
async def test_inspector_rejects_unapproved_requests(desk, dashboard, payload):
    station, org = desk
    before = station.controller.state()
    response = await dashboard.post("/api/inspector", json=payload)
    assert response.status_code == 400
    assert station.controller.state() == before
    org.upload.assert_not_awaited()


async def test_inspector_keeps_the_confirmed_organization_through_capture_and_upload(
    desk, dashboard, monkeypatch, fault_review
):
    station, org = desk

    async def capture():
        with pytest.raises(RuntimeError, match="in progress"):
            await station.setup("disconnect-organization", {})
        return b"workspace", "webcam"

    monkeypatch.setattr(station.camera, "capture", capture)
    monkeypatch.setattr(station.camera, "state", lambda: {"source": "webcam", "connected": True})
    request = {
        "method": "tools/call",
        "params": {"name": "capture_view", "arguments": {}},
        "organization_id": "org",
        "camera_source": "webcam",
        "confirmed": True,
    }
    async with station.organization_lock:
        assert (await dashboard.post("/api/inspector", json=request)).status_code == 400
    org.upload.assert_not_awaited()
    response = await dashboard.post("/api/inspector", json=request)
    assert not response.json()["response"]["result"]["isError"]
    org.upload.assert_awaited_once_with(b"workspace")
    assert (await dashboard.get("/api/history")).json()["photos"][0]["task_id"] is None
    await station.setup("disconnect-organization", {})
    assert station.organization_disconnected


async def inspector_call(dashboard, name, **arguments):
    payload = {"method": "tools/call", "params": {"name": name, "arguments": arguments}, "confirmed": True}
    response = await dashboard.post("/api/inspector", json=payload)
    return response.json()["response"]["result"]


async def test_inspector_cannot_take_over_a_grant_or_move_on_stale_confirmation(desk, dashboard):
    station, _ = desk
    arm = station.controller
    await arm.engage()
    initial = arm.state()["joints"]["wrist_roll"]["position"]
    task = arm.grant()
    args = {"joint": "wrist_roll", "target": 5, "state_revision": arm.state()["state_revision"]}
    plan = (await inspector_call(dashboard, "preview_joint_move", **args))["structuredContent"]
    commit = {"move_id": plan["move_id"]}
    payload = {"method": "tools/call", "params": {"name": "move_joint", "arguments": commit}}
    assert (await dashboard.post("/api/inspector", json=payload)).status_code == 400
    payload["confirmed"] = True
    station.dashboards.clear()
    assert (await dashboard.post("/api/inspector", json=payload)).status_code == 400
    station.dashboards.add(object())
    assert (await inspector_call(dashboard, "move_joint", **commit))["isError"]
    assert arm.active_task_id == task
    await arm.stop("manual takeover")
    assert (await inspector_call(dashboard, "move_joint", **commit))["isError"]
    assert arm.state()["joints"]["wrist_roll"]["position"] == initial and not arm.active_task_id


async def test_inspector_releases_grant_on_sdk_validation_or_motion_error(desk, dashboard):
    station, _ = desk
    arm = station.controller
    await arm.engage()
    args = {"joint": "wrist_roll", "state_revision": arm.state()["state_revision"]}
    assert (await inspector_call(dashboard, "preview_joint_move", target="bad", **args))["isError"]
    invalid = await inspector_call(dashboard, "preview_joint_move", target=999, **args)
    assert invalid["structuredContent"]["move_id"] is None
    target = arm.state()["joints"]["wrist_roll"]["position"]
    refused = (await inspector_call(dashboard, "preview_joint_move", target=target, **args))[
        "structuredContent"
    ]
    assert refused["move_id"] is None and "rounds to" in refused["rejection_reason"]
    assert arm.active_task_id is arm.inspector_task_id is None

    preview = (await inspector_call(dashboard, "preview_joint_move", target=3, **args))["structuredContent"]
    assert preview["move_id"]
    # Simulate reaching the target between preview and commit
    await arm._write({"wrist_roll": arm._encoder("wrist_roll", 3)})
    receipt = {"move_id": preview["move_id"]}
    assert (await inspector_call(dashboard, "move_joint", **receipt))["isError"]
    assert arm.active_task_id is arm.inspector_task_id is None
    assert arm.state()["mode"] == "manual" and not arm.state()["moving"]
    result = await inspector_call(dashboard, "get_joint_group", **receipt)
    assert result["structuredContent"]["status"] == "rejected"


async def test_public_mcp_cannot_use_even_a_known_inspector_id(desk, dashboard, mcp_client):
    station, _ = desk
    arm = station.controller
    await arm.engage()
    preview = await inspector_call(
        dashboard,
        "preview_joint_move",
        joint="wrist_roll",
        target=3,
        state_revision=arm.state()["state_revision"],
    )
    move_id = preview["structuredContent"]["move_id"]
    async with mcp_client(station) as remote:
        with arm.inspector_grant(arm.state()["state_revision"]) as (task_id, revision):
            assert station.state()["inspector_active"]
            for tool in ("move_joint", "get_joint_group"):
                failure = await remote.call(tool, task_id=task_id, move_id=move_id, error=True)
                assert "Unknown move" in failure
            assert arm.active_task_id == task_id and arm.state()["state_revision"] == revision
        assert not station.state()["inspector_active"]


async def test_calibration_rejects_a_simulated_arm(desk, dashboard):
    station, _ = desk
    arm = station.controller
    await arm.engage()
    payload = {"state_revision": arm.state()["state_revision"]}
    response = await dashboard.post("/api/calibrate-gripper", json=payload)
    assert response.status_code == 400 and "simulated" in response.json()["error"]
    assert not arm.gripper.history


async def test_grant_requires_the_reviewed_arm_and_server_session(desk, dashboard):
    station, org = desk
    await station.controller.engage()
    context = station.state()["arm_context"]
    data = {**TASK, "organization_id": "org", "state_revision": station.state()["state_revision"]}
    for stale in (
        None,
        {**context, "launch_id": "older"},
        {**context, "robot_id": "other"},
        {**context, "port": "other"},
        {**context, "simulated": False},
        {**context, "group_mode": "team"},
    ):
        response = await dashboard.post("/api/send", json={**data, "arm_context": stale})
        assert response.status_code == 400 and "Arm or session changed" in response.json()["error"]
    org.verify.assert_not_awaited()
    org.send.assert_not_awaited()
    assert not station.controller.team_task_id
    assert (await dashboard.post("/api/send", json={**data, "arm_context": context})).is_success
    grant = next(event for event in station.events if event["action"] == "Motion authorized")
    assert grant["details"]["group_mode"] == "simulation"
    task = station.controller.team_task_id
    assert task and (await dashboard.post("/api/send", json={**data, "motion": False})).is_success
    assert station.controller.team_task_id == task


async def test_policy_differences_use_the_redacted_version_comparison(desk, dashboard):
    station, org = desk
    org.verify.return_value["playbooks"] = [{"name": "Motion", "body": "Internal guide text"}]
    org.verify.return_value["template_changes"] = [
        {"name": "Manager", "kind": "role", "hosted": "Old private-owner-key", "local": "New"},
        {"name": "Motion", "kind": "playbook", "hosted": "x" * 250001, "local": "New"},
    ]
    response = await dashboard.post("/api/verify", json={})
    assert response.is_success and "private-owner-key" not in response.text
    edited, long_text = response.json()["template_changes"]
    assert edited["changes"] and "hosted" not in edited and "local" not in edited
    assert "too long" in long_text["error"] and "hosted" not in long_text
    assert "body" not in response.json()["playbooks"][0]
    assert station.team["template_changes"][0]["hosted"] == "Old private-owner-key"


async def test_unscoped_key_is_replaced_once():
    unscoped = "example-unscoped-test-key"
    settings.CONFIG_FILE.write_text(f"ROBOT_MCP_API_KEY={unscoped}\nARM_ID=bench\n")
    current = Settings.load()
    assert current.robot_key != unscoped and current.robot_id == "bench"
    assert unscoped not in settings.CONFIG_FILE.read_text()
    assert Settings.load().robot_key == current.robot_key


async def test_derived_robot_credentials_are_redacted_in_messages_and_events(desk):
    station, _ = desk
    tokens = [robot_token(station.settings.robot_key, role) for role, tools in ROLE_TOOLS.items() if tools]
    event = station.log("mcp", "get_robot_state", "success", {"values": tokens})
    assert event["details"]["values"] == ["[private]"] * len(tokens)
    assert station.redact(" ".join(tokens), show_task_ids=True) == " ".join(["[private]"] * len(tokens))


@pytest.mark.parametrize("action", ["update-templates", "bind", "configure", "reconnect"])
async def test_setup_writes_require_the_reviewed_snapshot(desk, dashboard, action):
    station, org = desk
    previous = (await station.verify())["review_id"]
    org.verify.return_value = {**org.verify.return_value, "name": "Changed"}
    current = await station.verify()
    for value in ("", previous):
        result = await dashboard.post(f"/api/{action}", json={"organization_id": "org", "review_id": value})
        assert result.status_code == 400 and "Verify setup" in result.json()["error"]
    org.align_employees.assert_not_awaited()
    org.update_templates.assert_not_awaited()
    if action == "update-templates":
        org.update_templates.return_value = {"updated": 2}
        response = await dashboard.post(
            "/api/update-templates",
            json={"organization_id": "org", "review_id": current["review_id"], "template_ids": ["role:manager"]},
        )
        assert response.json() == {"updated": 2}
        org.update_templates.assert_awaited_once_with(
            current, ["role:manager"], station.tunnel.endpoint, station.settings.robot_key
        )
        assert station.team is None


async def test_stale_tunnel_cannot_be_used_for_a_reviewed_tool_update(desk):
    station, org = desk
    reviewed = await station.verify()
    station.tunnel.url = "https://other.trycloudflare.com"
    with pytest.raises(ValueError, match="Verify setup"):
        await station.setup("reconnect", {"review_id": reviewed["review_id"]})
    org.align_employees.assert_not_awaited()


@pytest.mark.parametrize("manager_close", [False, True])
async def test_interrupted_hold_stays_with_original_organization(desk, monkeypatch, manager_close):
    station, _ = desk
    arm = station.controller
    await arm.engage()
    task = arm.grant()
    station.board.open(task, "Stay with this team")
    pending, finish = asyncio.Event(), asyncio.Event()
    original_hold = arm._hold

    async def hold():
        pending.set()
        await finish.wait()
        return await original_hold()

    monkeypatch.setattr(arm, "_hold", hold)
    stop = asyncio.create_task(
        station.board.close(task, "manager", 1, "Reviewed", "complete")
        if manager_close else arm.stop("Operator stop")
    )
    try:
        await asyncio.wait_for(pending.wait(), 1)
        for action in ("disconnect-organization", "forget-organization", "settings"):
            with pytest.raises(RuntimeError, match="Stop the current task"):
                await station.setup(action, {"organization_id": "other"})
    finally:
        finish.set()
        await stop

    assert station.state()["last_grant_end"]["task_id"] == task
    await station.setup("disconnect-organization", {})
    assert station.state()["last_grant_end"] is None
    await station.setup("settings", {"organization_id": "other"})
    assert station.state()["last_grant_end"] is None
    assert not station.board.list_tasks()
    for team in ("", "other"):
        assert not await station.history.read(station.history.events, team, task, None)
    events = await station.history.read(station.history.events, "org", task, None)
    assert events[0]["action"] == "Stopped" and events[0]["details"]["hold"]["verified"]


async def test_switching_organizations_isolates_tickets_and_move_receipts(desk, mcp_client):
    station, _ = desk
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    async with mcp_client(station) as client:
        plan = await client.call(
            "preview_joint_move",
            task_id=task,
            joint="wrist_roll",
            target=3,
            state_revision=arm.state()["state_revision"],
        )
        receipt = dict(task_id=task, move_id=plan["move_id"])
        await client.call("move_joint", **receipt)
        await arm.stop("Operator stop")
        await station.setup("settings", {"organization_id": "org"})
        assert (await client.call("get_joint_group", **receipt))["status"] == "settled"
    await station.setup("settings", {"organization_id": "other"})
    async with mcp_client(station) as client:
        assert "Unknown move" in await client.call("get_joint_group", **receipt, error=True)
        assert "Unknown task" in await client.call("task_board", task_id=task, error=True)
