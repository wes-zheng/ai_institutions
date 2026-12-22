import asyncio
import base64
import hashlib
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from markdown_it import MarkdownIt

import link_gaps
from conftest import assign_task
from controller import JOINTS, group_displacements_mm
from organization import ROBOT_TOOLS, ROLE_TOOLS, Organization, robot_token
from robot_mcp import inspect_tool
from server import dashboard_app

pytestmark = pytest.mark.asyncio
LOCAL = "http://127.0.0.1:8765"


async def test_mcp_initialize_discovery_and_descriptions(station, mcp_client):
    async with mcp_client(station) as client:
        result = await client.rpc(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        )
        assert result["protocolVersion"] == "2025-11-25"
        assert "tools" in result["capabilities"]
        instructions = result["instructions"]
        assert "uncertain execution" in instructions and "planning" in instructions
        assert "unknown target depth" in instructions and "observation step" in instructions
        assert "read-only previews" in instructions and "explicit movement assignment" in instructions
        notification = await client.post(
            "/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}
        )
        assert notification.status_code == 202
        listing = await client.rpc("tools/list", {})
        tools = {item["name"]: item for item in listing["tools"]}
        assert set(tools) == {*ROBOT_TOOLS, "task_board"}
        assert "task_board" in instructions
        assert "capture_view(include_image=true)" in instructions
        assert "not a Python file path" in instructions
        board = tools["task_board"]
        assert board["inputSchema"]["properties"]["action"]["default"] == "read"
        limits = board["inputSchema"]["properties"]["limits"]["description"]
        assert "No additional owner restrictions" in limits and "Do not invent" in limits
        assert "single or group move counts as one step" in board["description"]
        assert {"grant_match", "owner", "objective", "version", "next_action", "status"} <= set(
            board["outputSchema"]["required"]
        )
        assert tools["stop_motion"]["inputSchema"]["properties"] == {}
        assert "emergency" in tools["stop_motion"]["description"].lower()
        assert station.settings.robot_key not in json.dumps(listing)
        for tool in tools.values():
            assert tool["description"]
            assert tool["inputSchema"]["additionalProperties"] is False
            assert tool["outputSchema"]["type"] == "object"
            for prop in tool["inputSchema"]["properties"].values():
                assert prop["description"]
        assert tools["get_robot_state"]["annotations"]["readOnlyHint"]
        assert tools["get_joint_group"]["annotations"]["readOnlyHint"]
        assert tools["move_joint_group"]["annotations"]["destructiveHint"]
        for name in ("move_joint", "move_joint_group", "stop_motion"):
            assert not tools[name]["annotations"]["openWorldHint"]
            assert not tools[name]["annotations"]["idempotentHint"]
        group_schema = tools["preview_joint_group"]["inputSchema"]
        targets = group_schema["properties"]["targets"]
        assert targets["minProperties"] == 2 and targets["maxProperties"] == len(JOINTS)
        assert targets["propertyNames"]["enum"] == list(JOINTS)
        for name in ("move_joint", "move_joint_group", "get_joint_group"):
            schema = tools[name]["inputSchema"]
            assert set(schema["required"]) == set(schema["properties"]) == {"move_id", "task_id"}
        for name in ("preview_joint_move", "preview_joint_group"):
            assert tools[name]["inputSchema"]["properties"]["task_id"]["default"] is None
            assert not tools[name]["annotations"]["readOnlyHint"]
            assert not tools[name]["annotations"]["idempotentHint"]
            assert not tools[name]["annotations"]["destructiveHint"]
        assert "remaining_seconds" not in tools["get_robot_state"]["outputSchema"]["properties"]
        preview = tools["preview_joint_move"]
        assert not preview["annotations"]["openWorldHint"]
        assert set(preview["inputSchema"]["required"]) == {"joint", "target", "state_revision"}
        assert preview["outputSchema"]["properties"]["collision_checked"]["const"] is False
        state_schema = tools["get_robot_state"]["outputSchema"]
        assert "arm_landmarks_mm" in state_schema["required"]
        assert "grant_match" not in state_schema["properties"]
        assert "task_board" in tools["get_robot_state"]["description"]
        assert tools["get_robot_state"]["inputSchema"]["properties"] == {}
        selector = preview["inputSchema"]["properties"]["compare_landmark"]
        assert set(selector["anyOf"][0]["enum"]) == {*JOINTS, "fixed_tip", "moving_tip", "both_tips"}
        projection = preview["outputSchema"]["$defs"]["Projection"]
        assert "model_link_gaps" in projection["properties"]
        assert not {"move_id", "elevation_deg"} & projection["properties"].keys()
        assert "trend" not in preview["outputSchema"]["$defs"]["ProjectedLinkGap"]["properties"]
        assert "model_link_gaps" in preview["outputSchema"]["required"]
        group_preview = tools["preview_joint_group"]["outputSchema"]["$defs"]["GroupPreview"]
        assert "model_sweep" in preview["outputSchema"]["required"]
        sweep = preview["outputSchema"]["$defs"]["ModelSweep"]
        assert {"covered_pairs", "limiting_pair"} <= set(sweep["required"])
        assert "covered_pairs" in preview["description"] and "limiting_pair" in preview["description"]
        assert "covered_pairs" in sweep["properties"]["limiting_pair"]["description"]
        assert "model_sweep" not in projection["properties"]
        assert "model_sweep" not in group_preview["properties"]
        for schema in (group_preview, preview["outputSchema"]):
            assert {
                "tip_displacements_mm",
                "max_link_displacement_mm",
                "model_link_gaps",
                "excluded_hinges",
                "scene_geometry",
            } <= set(schema["required"])
        for name in ("preview_joint_move", "preview_joint_group"):
            description = tools[name]["description"]
            assert "excluded_hinges" in description and "nonadjacent" in description
            assert "model_link_gaps" in description and "changing_at_start" in description
            assert "tip_displacements_mm" in description and "signed base XYZ" in description
        assert "without a sweep lower bound" in tools["preview_joint_group"]["description"]
        assert {"motion_warning", "rejection_reason"} <= set(preview["outputSchema"]["required"])
        assert "motion_warning" in preview["description"] and "rejection_reason" in preview["description"]
        assert "compare_landmark requires compare" in preview["description"]
        assert "landmark_displacement_mm" in projection["properties"]
        assert "landmark_displacement_mm" not in projection["required"]
        assert "tip_displacements_mm" in projection["properties"]
        assert "tip_displacements_mm" not in projection["required"]
        assert "both_tips" in selector["description"]
        assert set(state_schema["properties"]["group_mode"]["enum"]) == {"simulation", "team"}
        assert "fixed_tip" in tools["get_robot_state"]["description"]
        assert state_schema["$defs"]["JointState"]["properties"]["unit"]["enum"] == ["deg", "%"]
        for schema in (state_schema, preview["outputSchema"]):
            assert "gripper_orientation" in schema["required"]
            assert set(schema["$defs"]["GripperOrientation"]["required"]) == {
                "approach",
                "jaw_opening",
                "elevation_deg",
            }
        assert {
            "max_link_displacement_mm",
            "predicted_arm_landmarks_mm",
            "predicted_gripper_orientation",
            "predicted_approach_change_deg",
            "predicted_jaw_opening_change_deg",
        } <= set(preview["outputSchema"]["required"])
        assert set(tools["capture_view"]["outputSchema"]["$defs"]["CaptureContext"]["required"]) == {
            "source",
            "captured_at",
            "sha256",
            "state_revision",
            "simulated",
            "arm_landmarks_mm",
        }
        capture = tools["capture_view"]["inputSchema"]
        assert not capture.get("required")
        assert capture["properties"]["include_image"]["type"] == "boolean"
        assert capture["properties"]["include_image"]["default"] is False
        assert not tools["capture_view"]["annotations"]["readOnlyHint"]
        assert "upload" in tools["capture_view"]["description"]
        assert "MCP image block" in capture["properties"]["include_image"]["description"]
        for cue in (
            "include_image=true",
            "in this turn",
            "forward the original attachment once",
            "message_employee",
            "comparison frames",
            "Python",
            "context.sha256 in the receiving message",
        ):
            assert cue in tools["capture_view"]["description"]
        assert tools["get_joint_group"]["description"].startswith("Recover a single or group move receipt.")
        assert "For a grasp" in tools["move_joint"]["description"]
        assert "arm_landmarks_mm" in tools["capture_view"]["description"]
        assert tools["move_joint"]["annotations"]["destructiveHint"]
        schema = preview["inputSchema"]
        assert set(schema["properties"]["joint"]["enum"]) == set(JOINTS)
        assert {"move_id", "contact_mode", "start_encoders"} <= set(preview["outputSchema"]["required"])
        assert schema["properties"]["contact_mode"]["default"] == "avoid"
        assert schema["properties"]["contact_mode"]["enum"] == ["avoid", "detect"]
        assert "gripper_contact" in state_schema["required"]
        assert {"travel_counts", "tolerance_counts"} <= set(preview["outputSchema"]["required"])
        assert {"start_position", "unit", "error_counts", "tolerance_counts"} <= set(
            tools["move_joint"]["outputSchema"]["required"]
        )


async def test_only_current_authenticated_tunnel_reaches_tools_and_never_operator_endpoints(
    station, mcp_client
):
    async with mcp_client(station) as client:
        assert (await client.get("/mcp")).status_code == 405
        assert (await client.post("/mcp", headers={"Origin": "https://elsewhere.example"})).status_code == 403
        for path in [
            "/",
            "/api/settings",
            "/api/activity",
            "/api/tasks",
            "/api/task",
            "/api/preview",
            "/api/connect",
            "/images/preview",
            "/mcp/",
        ]:
            assert (await client.post(path, json={})).status_code == 404
            assert (await client.get(path)).status_code == 404
        client.headers["Authorization"] = robot_token(station.settings.robot_key, "manipulation")
        state = await client.call("get_robot_state")
        assert state["simulated"] and not state["connected"] and not state["engaged"]
        assert state["mode"] == "disconnected" and state["group_mode"] == "simulation"
        assert set(state["joints"]) == set(JOINTS)
        assert state["camera"]["connected"] is False
        for value in ("Bearer wrong", "wrong", "Bearer "):
            client.headers["Authorization"] = value
            assert (await client.post("/mcp")).status_code == 401
        del client.headers["Authorization"]
        assert (await client.post("/mcp")).status_code == 401
        station.tunnel.url = ""
        assert (await client.post("/mcp")).status_code == 403
        transport = httpx.ASGITransport(app=dashboard_app(station, 8765))
        async with httpx.AsyncClient(transport=transport, base_url=LOCAL) as dashboard:
            assert (await dashboard.get("/mcp")).status_code == 404
            assert (await dashboard.post("/api/connect", json={})).status_code == 403
            assert (await dashboard.get(str(client.base_url.join("/api/activity")))).status_code == 403
            station.dashboards.add(object())
            payload = {"state_revision": station.controller.state()["state_revision"]}
            assert (
                await dashboard.post("/api/connect", headers={"Origin": LOCAL}, json=payload)
            ).status_code == 200


async def test_only_active_hostc_ingress_is_accepted_on_the_public_listener(station, mcp_client):
    async with mcp_client(station) as client:
        station.tunnel.ingress_port = 43210
        headers = {"Host": "127.0.0.1:43210"}
        assert (await client.post("/mcp", headers=headers)).status_code == 403
        station.tunnel.provider = "hostc"
        station.tunnel.url = "https://demo.hostc.app"
        assert (await client.get("/mcp", headers=headers)).status_code == 405
        assert (await client.get("/camera", headers={"Host": "127.0.0.1:43211"})).status_code == 403
        assert (await client.get("/camera", headers={**headers, "Origin": LOCAL})).status_code == 403
        transport = httpx.ASGITransport(app=dashboard_app(station, 8765))
        async with httpx.AsyncClient(transport=transport, base_url=LOCAL) as dashboard:
            assert (await dashboard.get("/api/activity", headers=headers)).status_code == 403
        station.tunnel.url = ""
        assert (await client.get("/camera", headers=headers)).status_code == 403


async def test_disconnect_pauses_mcp_without_closing_phone_access(station, mcp_client, monkeypatch):
    await station.controller.engage()
    async with mcp_client(station) as client:
        station.settings.organization_id = "test"
        station.settings.owner_key = "test-owner"
        monkeypatch.setattr(
            Organization,
            "details",
            AsyncMock(return_value={"name": "Robot Arm Operations", "manager_employee_id": "manager"}),
        )
        await station.setup("disconnect-organization", {})
        assert (await client.post("/mcp")).status_code == 403
        assert (await client.get("/camera")).status_code == 200
        await station.setup("settings", {"organization_id": "test"})
        assert (await client.call("get_robot_state"))["connected"]


async def test_capture_returns_exact_still_and_reusable_attachment(station, mcp_client, monkeypatch):
    async with mcp_client(station) as client:
        assert "organization" in (await client.call("capture_view", error=True)).lower()
        station.settings.owner_key = "owner-secret"
        station.settings.organization_id = "org"
        upload = AsyncMock(return_value="photo.jpg")
        monkeypatch.setattr(Organization, "upload", upload)
        assert "camera" in (await client.call("capture_view", error=True)).lower()
        upload.assert_not_awaited()
        camera = AsyncMock(return_value=(b"fresh-jpeg", "phone"))
        monkeypatch.setattr(station.camera, "capture", camera)
        before = station.controller.state()["state_revision"]
        response = await client.rpc("tools/call", {"name": "capture_view", "arguments": {}})
        (text,) = response["content"]
        result = response["structuredContent"]
        assert text["type"] == "text" and json.loads(text["text"]) == result
        upload.assert_awaited_once_with(b"fresh-jpeg")
        photo, image = station.photos[0]
        assert image == b"fresh-jpeg"
        assert datetime.fromisoformat(photo["captured_at"]).utcoffset().total_seconds() == 0
        assert result == {
            "attachments": [
                {
                    "key": "photo.jpg",
                    "name": "workspace",
                    "context": {
                        "captured_at": photo["captured_at"],
                        "sha256": hashlib.sha256(image).hexdigest(),
                        "source": "phone",
                        "state_revision": before,
                        "simulated": True,
                        "arm_landmarks_mm": station.robot_state()["arm_landmarks_mm"],
                    },
                }
            ]
        }
        upload.side_effect = RuntimeError("Unable to upload")
        assert "Unable to upload" in await client.call("capture_view", include_image=True, error=True)
        assert "key" not in station.photos[0][0]
        assert camera.await_count == 2
        calls = [event for event in station.events if event["action"] == "capture_view"]
        assert [event["outcome"] for event in calls] == ["error", "success", "error", "error"]
        assert calls[0]["details"]["error"] == "Unable to upload"
        assert calls[1]["details"]["result"] == result


async def test_inline_capture_keeps_its_own_jpeg_when_uploads_finish_out_of_order(
    station, mcp_client, monkeypatch
):
    station.settings.owner_key = "owner-secret"
    station.settings.organization_id = "org"
    first, second = b"first-still", b"second-still"
    started, finish = asyncio.Event(), asyncio.Event()

    async def upload(jpeg):
        if jpeg == first:
            started.set()
            await finish.wait()
            return "first.jpg"
        return "second.jpg"

    camera = AsyncMock(side_effect=[(first, "phone"), (second, "webcam")])
    uploader = AsyncMock(side_effect=upload)
    monkeypatch.setattr(station.camera, "capture", camera)
    monkeypatch.setattr(Organization, "upload", uploader)
    request = {"name": "capture_view", "arguments": {"include_image": True}}
    async with mcp_client(station, role="perception") as client:
        pending = asyncio.create_task(client.rpc("tools/call", request))
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            later = await client.rpc("tools/call", request)
            station.photos.clear()  # Gallery eviction must not change the in-flight result
        finally:
            finish.set()
        earlier = await pending

    revision = station.controller.state()["state_revision"]
    assert camera.await_count == uploader.await_count == 2
    assert [call.args[0] for call in uploader.await_args_list] == [first, second]
    events = json.dumps(list(station.events))
    for result, jpeg, key, source in (
        (earlier, first, "first.jpg", "phone"),
        (later, second, "second.jpg", "webcam"),
    ):
        text, image = result["content"]
        assert text["type"] == "text" and json.loads(text["text"]) == result["structuredContent"]
        (attachment,) = result["structuredContent"]["attachments"]
        assert attachment["key"] == key
        assert attachment["context"]["source"] == source
        assert attachment["context"]["state_revision"] == revision
        assert image["type"] == "image" and image["mimeType"] == "image/jpeg"
        assert base64.b64decode(image["data"], validate=True) == jpeg
        assert image["data"] not in events and image["data"] not in text["text"]


async def test_capture_inline_option_requires_a_boolean_and_inspector_stays_descriptor_only(
    station, mcp_client, monkeypatch
):
    station.settings.owner_key = "owner-secret"
    station.settings.organization_id = "org"
    camera = AsyncMock(return_value=(b"workspace", "phone"))
    monkeypatch.setattr(station.camera, "capture", camera)
    monkeypatch.setattr(Organization, "upload", AsyncMock(return_value="photo.jpg"))
    async with mcp_client(station) as client:
        for invalid in ("true", 1, None):
            await client.call("capture_view", include_image=invalid, error=True)
        camera.assert_not_awaited()
        params = {"name": "capture_view", "arguments": {"include_image": False}}
        result = await client.rpc("tools/call", params)
        assert [item["type"] for item in result["content"]] == ["text"]
    params["arguments"]["include_image"] = True
    monkeypatch.setattr(station.camera, "state", lambda: {"source": "phone", "connected": True})
    request = {"method": "tools/call", "params": params, "organization_id": "org", "confirmed": True}
    with pytest.raises(ValueError, match="camera changed"):
        await inspect_tool(station, request | {"camera_source": "webcam"})
    exchange = await inspect_tool(station, request | {"camera_source": "phone"})
    result = exchange["response"]["result"]
    assert [item["type"] for item in result["content"]] == ["text"]
    assert result["structuredContent"]["attachments"][0]["key"] == "photo.jpg"
    assert base64.b64encode(b"workspace").decode() not in json.dumps(exchange)


async def test_fresh_views_can_share_a_revision_after_one_step(station, mcp_client, monkeypatch):
    station.settings.owner_key = "owner-secret"
    station.settings.organization_id = "org"
    frames = [b"before", b"after", b"new-angle"]
    camera = AsyncMock(side_effect=[(frame, "phone") for frame in frames])
    upload = AsyncMock(side_effect=["before.jpg", "after.jpg", "new-angle.jpg"])
    monkeypatch.setattr(station.camera, "capture", camera)
    monkeypatch.setattr(Organization, "upload", upload)
    async with mcp_client(station) as client:
        await station.controller.engage()
        task = assign_task(station)
        initial = await client.call("get_robot_state")
        before = await client.call("capture_view")
        args = {"joint": "wrist_flex", "target": 5, "state_revision": initial["state_revision"]}
        preview = await client.call("preview_joint_move", **args, task_id=task)
        move = await client.call("move_joint", move_id=preview["move_id"], task_id=task)
        after = await client.call("capture_view")
        latest = await client.call("capture_view")
        current = await client.call("get_robot_state")
        photos = [view["attachments"][0] for view in (before, after, latest)]
        assert [photo["key"] for photo in photos] == ["before.jpg", "after.jpg", "new-angle.jpg"]
        assert [photo["context"]["state_revision"] for photo in photos] == [
            initial["state_revision"],
            move["state_revision"],
            move["state_revision"],
        ]
        at_capture = [photo["context"]["arm_landmarks_mm"] for photo in photos]
        assert at_capture == [
            initial["arm_landmarks_mm"],
            current["arm_landmarks_mm"],
            current["arm_landmarks_mm"],
        ]
        assert at_capture[0]["moving_tip"] != at_capture[1]["moving_tip"]
        assert preview["predicted_arm_landmarks_mm"] == at_capture[1]
        assert current["mode"] == "ai" and current["state_revision"] == move["state_revision"]
        assert current["gripper_orientation"]["elevation_deg"] == pytest.approx(
            preview["predicted_gripper_orientation"]["elevation_deg"], abs=0.1
        )
        assert sum(event["action"] == "move_joint" for event in station.events) == 1


def tip_travel(plan, tip):
    return tuple(sum(step["tip_displacements_mm"][tip][axis] for step in plan) for axis in "xyz")


async def test_documented_preview_compares_both_tips_without_authorizing_motion(station, mcp_client):
    guide = (Path(__file__).parents[1] / "docs" / "robot-mcp.md").read_text(encoding="utf-8")
    (example,) = (
        json.loads(block.content)
        for block in MarkdownIt().parse(guide)
        if block.type == "fence" and block.info == "json" and "compare_landmark" in block.content
    )
    async with mcp_client(station, role="perception") as client:
        state = await client.call("get_robot_state")
        example["state_revision"] = state["state_revision"]
        result = await client.call("preview_joint_move", **example)
        nominal, short = result["comparisons"]
        assert len(nominal) == len(short) == 2
        for step in nominal + short:
            assert "issue" not in step
            assert set(step["tip_displacements_mm"]) == {"fixed_tip", "moving_tip"}
        assert short[0]["predicted_position"] > nominal[0]["predicted_position"]
        assert result["move_id"] is None
        assert short[0]["shortfall_counts"] == 12
        assert all("gripper_position_mm" not in step for step in nominal + short)
        for tip in ("fixed_tip", "moving_tip"):
            # The wrist gives back some of the elbow's height gain in both projections
            assert 0 < tip_travel(short, tip)[2] < tip_travel(nominal, tip)[2]
            for plan in (nominal, short):
                assert tip_travel(plan, tip)[2] < plan[0]["tip_displacements_mm"][tip]["z"]
        assert await client.call("get_robot_state") == state
        assert station.controller.active_task_id is None


async def test_compare_candidate_directions_without_motor_authority_or_consuming_revision(
    station, mcp_client
):
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        assert not state["readings_stale"] and not state["engaged"]
        args = {"joint": "shoulder_lift", "state_revision": state["state_revision"], "target": -3}
        up = await client.call("preview_joint_move", **args)
        down = await client.call("preview_joint_move", **(args | {"target": 3}))
        assert up["simulated"] and up["unit"] == "deg" and up["within_joint_limits"]
        assert up["move_id"] is up["rejection_reason"] is None
        assert "hold tolerance" in up["motion_warning"]
        assert up["tolerance_counts"] == 11
        assert up["gripper_position_mm"] == state["gripper_position_mm"]
        assert (
            up["predicted_gripper_displacement_mm"]["z"] > 0 > down["predicted_gripper_displacement_mm"]["z"]
        )
        for axis in "xyz":
            assert up["predicted_gripper_position_mm"][axis] == pytest.approx(
                state["gripper_position_mm"][axis] + up["predicted_gripper_displacement_mm"][axis]
            )
        jaw = await client.call("preview_joint_move", **(args | {"joint": "gripper", "target": 90}))
        assert jaw["unit"] == "%" and jaw["predicted_gripper_displacement_mm"] == dict.fromkeys("xyz", 0)
        assert jaw["predicted_gripper_orientation"] == state["gripper_orientation"]
        assert jaw["tip_displacements_mm"]["fixed_tip"] == dict.fromkeys("xyz", 0)
        assert any(jaw["tip_displacements_mm"]["moving_tip"].values())
        landmarks = state["arm_landmarks_mm"]
        assert set(landmarks) == {*JOINTS, "fixed_tip", "moving_tip"}
        assert {
            key for key, point in jaw["predicted_arm_landmarks_mm"].items() if point != landmarks[key]
        } == {"moving_tip"}
        assert jaw["predicted_approach_change_deg"] == jaw["predicted_jaw_opening_change_deg"] == 0
        outside = await client.call("preview_joint_move", **(args | {"target": 300}))
        assert not outside["within_joint_limits"] and not outside["collision_checked"]
        assert outside["motion_warning"] is outside["tip_displacements_mm"] is None
        assert "outside calibrated limits" in outside["rejection_reason"]
        assert outside["max_link_displacement_mm"] == {}
        assert outside["travel_counts"] is outside["tolerance_counts"] is None
        assert outside["gripper_orientation"] == state["gripper_orientation"]
        assert all(value is None for name, value in outside.items() if name.startswith("predicted_"))
        for bad in [{"state_revision": -1}, {"state_revision": False}, {"joint": "bad"}, {"target": True}]:
            assert await client.call("preview_joint_move", error=True, **(args | bad))
        transport = httpx.ASGITransport(app=dashboard_app(station, 8765))
        async with httpx.AsyncClient(transport=transport, base_url=LOCAL) as dashboard:
            assert (await dashboard.post("/api/preview", json=args)).status_code == 403
            response = await dashboard.post("/api/preview", json=args, headers={"Origin": LOCAL})
            assert response.json() | {"move_id": None, "contact_mode": "avoid"} == up
        assert await client.call("get_robot_state") == state


async def test_compare_approaches_and_jaw_travel_without_motion_authority(station, mcp_client):
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        pan = {"joint": "shoulder_pan", "target": 10}
        tilt = {"joint": "wrist_flex", "target": 10}
        roll = {"joint": "wrist_roll", "target": 30}
        opening = {"joint": "gripper", "target": 80}
        preview = await client.call(
            "preview_joint_move",
            **tilt,
            state_revision=state["state_revision"],
            compare=[[pan], [tilt], [opening, roll], [roll, opening]],
        )
        base, wrist, open_first, roll_first = preview["comparisons"]
        for plan in preview["comparisons"]:
            for step in plan:
                assert "landmark_displacement_mm" not in step and "tip_displacements_mm" not in step
        assert not preview["collision_checked"]
        assert set(base[0]["max_link_displacement_mm"]) == set(JOINTS)
        assert all(value > 0 for value in base[0]["max_link_displacement_mm"].values())
        assert set(preview["max_link_displacement_mm"]) == {"wrist_flex", "wrist_roll", "gripper"}
        assert wrist[0]["max_link_displacement_mm"] == preview["max_link_displacement_mm"]
        assert wrist[0]["gripper_orientation"] == preview["predicted_gripper_orientation"]

        # The fixed tool frame does not move when opening, but the moving jaw does
        assert open_first[0]["gripper_position_mm"] == state["gripper_position_mm"]
        assert open_first[0]["gripper_orientation"] == state["gripper_orientation"]
        assert open_first[0]["max_link_displacement_mm"]["gripper"] > 0
        assert (
            roll_first[0]["gripper_orientation"]["jaw_opening"] != state["gripper_orientation"]["jaw_opening"]
        )
        assert open_first[1]["gripper_position_mm"] == roll_first[1]["gripper_position_mm"]
        assert open_first[1]["gripper_orientation"] == roll_first[1]["gripper_orientation"]
        assert set(open_first[1]["max_link_displacement_mm"]) == {"wrist_roll", "gripper"}
        # The same turn with wider jaws sweeps the moving jaw farther
        assert (
            open_first[1]["max_link_displacement_mm"]["gripper"]
            > roll_first[0]["max_link_displacement_mm"]["gripper"]
        )
        assert set(roll_first[1]["max_link_displacement_mm"]) == {"gripper"}
        assert await client.call("get_robot_state") == state
        assert station.controller.active_task_id is None


@pytest.mark.parametrize("landmark", ["fixed_tip", "moving_tip", "wrist_roll"])
async def test_comparison_reports_each_step_from_its_own_start(station, mcp_client, landmark):
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        tilt = {"joint": "wrist_flex", "target": 25}
        grip = {"joint": "gripper", "target": 90}
        args = {"state_revision": state["state_revision"], "compare_landmark": landmark}
        preview = await client.call(
            "preview_joint_move", **tilt, **args, compare=[[tilt, grip], [grip, tilt], [tilt]]
        )
        first, reverse, single = preview["comparisons"]
        assert first[0] == single[0]
        start = state["arm_landmarks_mm"][landmark]
        end = preview["predicted_arm_landmarks_mm"][landmark]
        delta = "landmark_displacement_mm"
        assert first[0][delta] == {axis: end[axis] - start[axis] for axis in start}
        assert any(reverse[0][delta].values()) is (landmark == "moving_tip")
        for axis in start:
            assert first[0][delta][axis] + first[1][delta][axis] == (
                reverse[0][delta][axis] + reverse[1][delta][axis]
            )
        assert await client.call("get_robot_state") == state


async def test_folded_arm_distinguishes_opening_and_fixed_pairs_without_motion(station, mcp_client):
    pytest.importorskip("coal")
    arm = station.controller
    for name, value in zip(JOINTS, (0, -90, 92, -80, 90, 25), strict=True):
        arm._joints[name].update(position=value, encoder=arm._encoder(name, value))
    elbow = {"joint": "elbow_flex", "target": 87}
    wrist = {"joint": "wrist_flex", "target": -65}
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        revision = state["state_revision"]
        preview = await client.call(
            "preview_joint_move",
            **elbow,
            state_revision=revision,
            compare=[[wrist, elbow], [elbow, wrist], [elbow | {"shortfall_counts": 10}]],
        )
        wrist_preview = await client.call("preview_joint_move", **wrist, state_revision=revision)
        group = await client.call(
            "preview_joint_group", targets={"shoulder_lift": -85, "elbow_flex": 87}, state_revision=revision
        )
        assert await client.call("get_robot_state") == state
    assert group["move_id"] is None
    assert not preview["collision_checked"] and not group["preview"]["collision_checked"]
    first, second, short = preview["comparisons"]
    sweep = preview["model_sweep"]
    assert sweep["uncertainty_mm"] is None
    assert set(sweep["bounds_mm"]) == {"x", "y", "z"}
    assert sweep["limiting_pair"]["lower_bound_mm"] == 0
    assert sweep["limiting_pair"]["links"] in sweep["covered_pairs"]
    assert ["base", "gripper"] in sweep["covered_pairs"]
    assert ["shoulder_lift", "elbow_flex"] not in sweep["covered_pairs"]
    gap = preview["model_link_gaps"][0]
    projected = {key: value for key, value in gap.items() if key != "trend"}
    assert projected == second[0]["model_link_gaps"][0] == first[1]["model_link_gaps"][0]
    assert gap["links"] == ["shoulder_pan", "elbow_flex"]
    assert gap["relative_pose_changes"] and gap["trend"] == "opening"
    assert gap["start_mm"] == gap["sampled_min_mm"] == 0
    assert gap["sampled_zero"] == "changing_at_start"
    assert preview["excluded_hinges"] == ["elbow_flex"]
    assert set(group["preview"]["excluded_hinges"]) == {"shoulder_lift", "elbow_flex"}
    assert gap["end_mm"] == pytest.approx(8.2, abs=0.2)
    assert 0 < short[0]["model_link_gaps"][0]["end_mm"] < gap["end_mm"]
    assert group["preview"]["model_link_gaps"][0]["end_mm"] == pytest.approx(8.4, abs=0.2)
    fixed, moving = first[0]["model_link_gaps"]
    assert not fixed["relative_pose_changes"] and moving["relative_pose_changes"]
    assert fixed["sampled_zero"] == "fixed_at_start"
    assert fixed["links"] == gap["links"] and fixed["end_mm"] == 0
    # The conservative bound reaches zero even though the sampled wrist gap stays positive
    limiting = wrist_preview["model_sweep"]["limiting_pair"]
    assert limiting["links"] == moving["links"] and limiting["lower_bound_mm"] == 0
    assert moving["sampled_zero"] == "none" and moving["sampled_min_mm"] > 0
    assert second[1]["model_link_gaps"][0]["start_mm"] == gap["end_mm"]


async def test_decision_fields_precede_diagnostics_in_both_mcp_formats(station, mcp_client):
    async with mcp_client(station) as client:

        async def outputs(name, **arguments):
            result = await client.rpc("tools/call", {"name": name, "arguments": arguments})
            return json.loads(result["content"][0]["text"]), result["structuredContent"]

        for state in await outputs("get_robot_state"):
            fields = list(state)
            assert fields.index("state_revision") < fields.index("joints")
            assert fields.index("readings_stale") < fields.index("joints")
        rev = station.controller.state()["state_revision"]
        single = await outputs("preview_joint_move", joint="wrist_roll", target=5, state_revision=rev)
        group = await outputs(
            "preview_joint_group", targets={"wrist_roll": 5, "elbow_flex": -5}, state_revision=rev
        )
        for preview in (*single, *(value["preview"] for value in group)):
            fields = list(preview)
            early = ["tip_displacements_mm", "max_link_displacement_mm", "model_link_gaps"]
            early += ["motion_warning", "rejection_reason"] if "joint" in preview else ["precision"]
            assert all(fields.index(key) < fields.index("predicted_arm_landmarks_mm") for key in early)


async def test_lightweight_previews_leave_surface_distances_unknown(station, mcp_client, monkeypatch):
    monkeypatch.setattr(link_gaps, "coal", None)
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        revision = state["state_revision"]
        step = {"joint": "wrist_roll", "target": 15}
        single = await client.call("preview_joint_move", **step, state_revision=revision, compare=[[step]])
        group = await client.call(
            "preview_joint_group", targets={"wrist_roll": 15, "elbow_flex": 10}, state_revision=revision
        )
        sweep = single["model_sweep"]
        assert sweep["bounds_mm"] and sweep["covered_pairs"] is sweep["limiting_pair"] is None
        assert sweep["uncertainty_mm"] is None
        assert single["move_id"] is group["move_id"] is None
        for preview in (single, group["preview"]):
            assert preview["scene_geometry"] == "unknown" and not preview["collision_checked"]
            assert preview["predicted_arm_landmarks_mm"] != state["arm_landmarks_mm"]
            assert set(preview["tip_displacements_mm"]) == {"fixed_tip", "moving_tip"}
        assert (await client.call("get_robot_state"))["state_revision"] == revision
        for result in (single, single["comparisons"][0][0], group["preview"]):
            assert result["model_link_gaps"] is None and result["max_link_displacement_mm"]


async def test_compare_both_tips_in_one_turn_including_order_and_shortfall(station, mcp_client):
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        tilt = {"joint": "wrist_flex", "target": 25}
        grip = {"joint": "gripper", "target": 90}
        lag = grip | {"shortfall_counts": 20}
        args = {
            **tilt,
            "state_revision": state["state_revision"],
            "compare": [[tilt, grip], [grip, tilt], [lag, tilt], [tilt, grip, grip]],
        }
        result = await client.rpc(
            "tools/call",
            {"name": "preview_joint_move", "arguments": {**args, "compare_landmark": "both_tips"}},
        )
        both = result["structuredContent"]
        text = result["content"][0]["text"]
        assert json.loads(text) == both and text == json.dumps(both, separators=(",", ":"))
        assert "motion_warning" in both and "model_sweep" in both
        assert {"travel_counts", "tolerance_counts"} <= both["comparisons"][0][0].keys()
        plans = both["comparisons"]
        assert both["tip_displacements_mm"] == plans[0][0]["tip_displacements_mm"]
        for tip in ("fixed_tip", "moving_tip"):
            single = await client.call("preview_joint_move", **args, compare_landmark=tip)
            for plan, reference in zip(plans, single["comparisons"], strict=True):
                for step, expected in zip(plan, reference, strict=True):
                    assert "landmark_displacement_mm" not in step
                    if "issue" in expected:
                        assert "tip_displacements_mm" not in step
                    else:
                        assert step["tip_displacements_mm"][tip] == expected["landmark_displacement_mm"]
        assert "issue" in plans[3][-1]
        assert await client.call("get_robot_state") == state


async def test_compare_contact_across_openings_without_moving(station, mcp_client):
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        arc = [{"joint": "gripper", "target": target} for target in (80, 55, 30)]
        preview = await client.call(
            "preview_joint_move",
            **arc[0],
            state_revision=state["state_revision"],
            compare=[arc, [*arc[:-1], arc[-1] | {"shortfall_counts": 20}]],
            compare_landmark="both_tips",
        )
        nominal, short = preview["comparisons"]
        assert nominal[:-1] == short[:-1] and len(nominal) == len(arc)
        assert short[-1]["predicted_position"] > nominal[-1]["predicted_position"]
        for step in nominal:
            assert not any(step["tip_displacements_mm"]["fixed_tip"].values())
            assert any(step["tip_displacements_mm"]["moving_tip"].values())
        assert tip_travel(nominal, "moving_tip") != tip_travel(short, "moving_tip")
        assert not preview.get("move_id")
        assert await client.call("get_robot_state") == state


async def test_compare_opening_height_and_reserve_return_travel_before_descending(station, mcp_client):
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        descend = {"joint": "shoulder_lift", "target": 12}
        align = {"joint": "shoulder_pan", "target": 8}
        opening = {"joint": "gripper", "target": 80}
        finish = {"joint": "shoulder_lift", "target": 4}
        preview = await client.call(
            "preview_joint_move",
            **descend,
            state_revision=state["state_revision"],
            compare=[
                [descend, opening, align, finish],
                [align, opening, descend | {"target": 8}, finish],
            ],
            compare_landmark="both_tips",
        )
        low, high = preview["comparisons"]
        for tip in ("fixed_tip", "moving_tip"):
            assert tip_travel(low, tip) == tip_travel(high, tip)
            assert low[0]["tip_displacements_mm"][tip]["z"] < high[0]["tip_displacements_mm"][tip]["z"]

        # Both routes finish near 4°, but only the higher route fits the owner's 16° shoulder limit
        travel = [
            sum(step["travel_counts"] for step in plan if step["joint"] == "shoulder_lift")
            for plan in (low, high)
        ]
        start = state["joints"]["shoulder_lift"]["encoder"]
        owner_limit = abs(station.controller._encoder("shoulder_lift", 16) - start)
        assert travel[0] > owner_limit > travel[1]
        assert not preview["collision_checked"]
        assert await client.call("get_robot_state") == state


async def test_plan_lift_and_tilt_from_one_pose_before_assigning_a_move(station, mcp_client):
    arm = station.controller
    for name, angle in zip(JOINTS, (0, -88, 77, -79, -46, 10), strict=True):
        arm._joints[name].update(position=angle, encoder=arm._encoder(name, angle))
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        elbow = {"joint": "elbow_flex", "target": 70}
        level = {"joint": "wrist_flex", "target": -72}
        lag = elbow | {"shortfall_counts": 20}
        finish = {"joint": "elbow_flex", "target": 68.5, "shortfall_counts": 20}
        args = {**elbow, "state_revision": state["state_revision"]}
        plans = [[elbow, level], [lag, level, finish], [level, elbow], [finish]]
        preview = await client.call("preview_joint_move", **args, compare=plans)
        nominal, trailing, reversed_order, direct = preview["comparisons"]
        assert nominal[0]["gripper_position_mm"] == preview["predicted_gripper_position_mm"]
        assert nominal[0]["travel_counts"] == trailing[0]["travel_counts"] == preview["travel_counts"]
        assert nominal[0]["tolerance_counts"] == trailing[0]["tolerance_counts"] == 24
        assert trailing[0]["predicted_position"] - nominal[0]["predicted_position"] == pytest.approx(
            1.76, abs=0.01
        )
        assert nominal[1]["gripper_position_mm"] == reversed_order[1]["gripper_position_mm"]
        assert (
            nominal[0]["gripper_orientation"]["elevation_deg"]
            != reversed_order[0]["gripper_orientation"]["elevation_deg"]
        )
        assert nominal[1]["gripper_orientation"]["elevation_deg"] > 89
        assert trailing[1]["gripper_position_mm"]["z"] < nominal[1]["gripper_position_mm"]["z"]
        assert trailing[2]["travel_counts"] < direct[0]["travel_counts"]
        assert trailing[2]["tolerance_counts"] < 20 and "exceeds tolerance" in trailing[2]["issue"]
        assert "predicted_position" in direct[0]
        assert await client.call("get_robot_state") == state
        assert (await client.call("preview_joint_move", **args))["comparisons"] == []


async def test_comparison_never_projects_past_an_invalid_step_or_mutates_the_grant(station, mcp_client):
    arm = station.controller
    async with mcp_client(station) as client:
        await arm.engage()
        task = arm.grant()
        state = arm.state()
        args = {"joint": "wrist_roll", "target": 10, "state_revision": state["state_revision"]}
        tilt = {"joint": "wrist_flex", "target": 5}
        grip = {"joint": "gripper", "target": 70}
        arm._shortfalls["wrist_flex", True] = (state["joints"]["wrist_flex"]["encoder"], 23)
        plans = [[grip | {"target": 110}, tilt], [grip, grip], [tilt], [grip | {"shortfall_counts": 4}]]
        selector = {"compare_landmark": "moving_tip"}
        result = await client.call("preview_joint_move", **args, compare=plans, **selector)
        outside, same, prior, feasible = result["comparisons"]
        assert len(outside) == 1 and "limits" in outside[0]["issue"]
        assert "No projected travel" in same[1]["issue"]
        assert "previously stopped" in prior[0]["issue"]
        for issue in (outside[0], same[1], prior[0]):
            assert "max_link_displacement_mm" not in issue and "gripper_orientation" not in issue
            assert "landmark_displacement_mm" not in issue
        assert feasible[0]["predicted_position"] < grip["target"]
        assert "gripper_position_mm" not in feasible[0]
        assert feasible[0]["gripper_orientation"] == result["gripper_orientation"]
        # The shortfall changes the moving jaw even though the fixed tool frame is unchanged
        endpoint = grip | {"target": feasible[0]["predicted_position"]}
        check = await client.call("preview_joint_move", **args, compare=[[endpoint]], **selector)
        delta = feasible[0]["landmark_displacement_mm"]
        assert delta == check["comparisons"][0][0]["landmark_displacement_mm"]
        assert delta != same[0]["landmark_displacement_mm"]
        assert "compare" in await client.call("preview_joint_move", **args, **selector, error=True)
        assert await client.call(
            "preview_joint_move", **args, compare=plans, compare_landmark="camera", error=True
        )
        for bad in (
            [[]],
            [[grip] * 7],
            [[tilt]] * 5,
            [[{}]],
            [[grip | {"shortfall_counts": -1}]],
            [[tilt | {"target": True}]],
            [[grip | {"shortfal_counts": 2}]],
        ):
            assert await client.call("preview_joint_move", **args, compare=bad, error=True)
        assert arm.active_task_id == task and arm.state()["state_revision"] == state["state_revision"]
        assert arm.state()["joints"] == state["joints"]
        await arm.stop("end test")
        assert "stale" in await client.call("preview_joint_move", **args, compare=plans, error=True)


async def test_compare_tilt_and_roll_for_a_nearly_upright_gripper(station, mcp_client):
    arm = station.controller
    for name, angle in zip(JOINTS, (4, -82.73, 82.24, -84, -8.92, 8.11), strict=True):
        arm._joints[name].update(position=angle, encoder=arm._encoder(name, angle))
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        revision = state["state_revision"]
        orientation = state["gripper_orientation"]
        assert orientation["elevation_deg"] == 84.49
        assert orientation["approach"] == pytest.approx({"x": 0.0958, "y": -0.0067, "z": 0.9954}, abs=0.0001)
        for target, elevation in [(-79, 79.49), (-89, 89.49)]:
            tilt = await client.call(
                "preview_joint_move", joint="wrist_flex", target=target, state_revision=revision
            )
            assert tilt["gripper_orientation"] == orientation
            assert tilt["predicted_gripper_orientation"]["elevation_deg"] == pytest.approx(
                elevation, abs=0.05
            )
            assert tilt["predicted_approach_change_deg"] == pytest.approx(5, abs=0.05)
        roll = await client.call(
            "preview_joint_move", joint="wrist_roll", target=-3.92, state_revision=revision
        )
        assert roll["predicted_approach_change_deg"] == 0
        assert roll["predicted_jaw_opening_change_deg"] == pytest.approx(5, abs=0.05)
        assert roll["predicted_gripper_orientation"]["elevation_deg"] == 84.49
        assert await client.call("get_robot_state") == state
        await arm.disconnect()
        offline = await client.call("get_robot_state")
        assert (
            offline["arm_landmarks_mm"]
            is offline["gripper_orientation"]
            is offline["gripper_position_mm"]
            is None
        )


async def test_preview_warns_about_small_steps_without_moving_or_enlarging_them(station, mcp_client):
    async with mcp_client(station) as client:
        arm = station.controller
        state = await client.call("get_robot_state")
        joint = "shoulder_lift"
        start = state["joints"][joint]["encoder"]
        for counts in (0, 11, -24, 25, -36, 37, -46, 71, 72):
            target = arm._position(joint, start + counts)
            result = await client.call(
                "preview_joint_move",
                joint=joint,
                target=target,
                state_revision=state["state_revision"],
            )
            assert result["target"] == target and result["within_joint_limits"]
            assert result["travel_counts"] == abs(counts)
            assert bool(result["rejection_reason"]) == (counts == 0)
            if not counts:
                assert "rounds to the current position" in result["rejection_reason"]
                assert result["motion_warning"] is None
                assert result["tolerance_counts"] == 0
                assert result["max_link_displacement_mm"] == {}
                assert result["predicted_gripper_displacement_mm"] == dict.fromkeys("xyz", 0)
                assert result["predicted_gripper_orientation"] == state["gripper_orientation"]
                assert result["predicted_arm_landmarks_mm"] == state["arm_landmarks_mm"]
                assert (
                    result["predicted_approach_change_deg"] == result["predicted_jaw_opening_change_deg"] == 0
                )
            elif abs(counts) <= 24:
                assert f"{abs(counts)}-count step" in result["motion_warning"]
            elif abs(counts) < 72:
                assert "Compare other in-scope previews" in result["motion_warning"]
                assert "24-count hold tolerance" in result["motion_warning"]
                assert "recent comparable errors" in result["motion_warning"]
                if counts == -46:
                    assert result["tolerance_counts"] == 15
                    assert "31 counts of travel" in result["motion_warning"]
            else:
                assert result["motion_warning"] is None
        assert await client.call("get_robot_state") == state


async def test_manipulation_can_replan_rejected_target_and_use_measured_feedback(
    station, mcp_client, monkeypatch
):
    async with mcp_client(station) as client:
        arm = station.controller
        await arm.engage()
        task = assign_task(station)
        initial = await client.call("get_robot_state")
        joint = "elbow_flex"
        start = initial["joints"][joint]
        args = {"joint": joint, "state_revision": initial["state_revision"]}
        write = arm._write
        goal = start["encoder"] - 45

        async def follow(values):
            await write({joint: max(values[joint], goal + 5)})

        motor = AsyncMock(side_effect=follow)
        monkeypatch.setattr(arm, "_write", motor)
        small = await client.call(
            "preview_joint_move", **args, target=arm._position(joint, start["encoder"] - 28)
        )
        assert small["travel_counts"] == 28 and small["tolerance_counts"] == 9
        assert "Compare other in-scope previews" in small["motion_warning"]
        outside = await client.call("preview_joint_move", **args, target=200, task_id=task)
        assert not outside["within_joint_limits"] and outside["move_id"] is None
        unchanged = await client.call("preview_joint_move", **args, target=start["position"], task_id=task)
        assert "rounds to the current position" in unchanged["rejection_reason"]
        assert unchanged["motion_warning"] is unchanged["move_id"] is None
        assert await client.call("get_robot_state") == initial
        # A warning permits review. Commit still checks for a comparable tracking miss.
        reviewed = await client.call("preview_joint_move", **args, target=small["target"], task_id=task)
        assert reviewed["motion_warning"] and reviewed["rejection_reason"] is None
        receipt = {"move_id": reviewed["move_id"], "task_id": task}
        assert receipt["move_id"]
        arm._shortfalls[joint, False] = (start["encoder"], 12)
        error = await client.call("move_joint", **receipt, error=True)
        assert "No movement commanded" in error and "12 counts short" in error
        assert "get_robot_state" in error and "preview_joint_move" in error
        assert (await client.call("get_joint_group", **receipt))["status"] == "rejected"
        motor.assert_not_awaited()
        fresh = await client.call("get_robot_state")
        assert fresh["mode"] == "ai" and fresh["state_revision"] > initial["state_revision"]
        assert fresh["joints"] == initial["joints"]
        args.update(state_revision=fresh["state_revision"], target=arm._position(joint, goal))
        preview = await client.call("preview_joint_move", **args, task_id=task)
        assert preview["travel_counts"] == 45
        receipt = {"task_id": task, "move_id": preview["move_id"]}
        moved = await client.call("move_joint", **receipt)
        assert moved["unit"] == "deg" and moved["start_position"] == start["position"]
        assert moved["error_counts"] == 5 and moved["tolerance_counts"] == 15
        assert moved["position"] == arm._position(joint, goal + 5)
        assert moved["position"] != moved["target"]
        current = await client.call("get_robot_state")
        assert current["mode"] == "ai" and current["state_revision"] == moved["state_revision"]
        assert current["joints"][joint]["position"] == moved["position"]
        motor.reset_mock()
        assert "unused preview" in await client.call("move_joint", **receipt, error=True)
        motor.assert_not_awaited()


async def test_elbow_stall_reports_physical_failure_instead_of_replanning(station, mcp_client, monkeypatch):
    async with mcp_client(station) as client:
        arm = station.controller
        await arm.engage()
        task = assign_task(station)
        state = await client.call("get_robot_state")
        joint = "elbow_flex"
        start = state["joints"][joint]["encoder"]
        write = arm._write

        async def stall(values):
            await write({joint: max(values[joint], start - 7)})

        monkeypatch.setattr(arm, "_write", stall)
        preview = await client.call(
            "preview_joint_move",
            joint=joint,
            target=arm._position(joint, start - 28),
            state_revision=state["state_revision"],
            task_id=task,
        )
        receipt = {"task_id": task, "move_id": preview["move_id"]}
        error = await client.call("move_joint", **receipt, error=True)
        assert (await client.call("get_joint_group", **receipt))["status"] == "unverified"
        assert "travel 7 of 28 counts" in error and "error 21" in error
        assert "Motion locked. Do not retry" in error and "preview_joint_move" not in error
        stopped = await client.call("get_robot_state")
        assert stopped["mode"] == "fault" and arm.active_task_id is None
        assert (
            stopped["arm_landmarks_mm"]
            is stopped["gripper_orientation"]
            is stopped["gripper_position_mm"]
            is None
        )


async def test_grant_match_survives_long_handoffs_but_never_bypasses_revision_or_revocation(
    station, mcp_client, monkeypatch
):
    arm = station.controller
    await arm.engage()
    now = 0
    monkeypatch.setattr("controller.time", SimpleNamespace(monotonic=lambda: now))
    task = assign_task(station)
    async with mcp_client(station) as client:
        for unknown in ("", "wrong", None):
            assert await client.call("task_board", task_id=unknown, error=True)
        assert "Unknown tool argument" in await client.call("get_robot_state", task_id=task, error=True)
        before = await client.call("get_robot_state")
        assert "grant_match" not in before and task not in json.dumps(before)
        ticket = await client.call("task_board", task_id=task)
        assert ticket["grant_match"] and "remaining_seconds" not in ticket
        now += 3600
        assert await client.call("task_board", task_id=task) == ticket
        assert await client.call("get_robot_state") == before
        revision = before["state_revision"]
        args = {"joint": "wrist_roll", "target": 10, "task_id": task}
        assert "stale" in await client.call(
            "preview_joint_move", **args, state_revision=revision - 1, error=True
        )
        plan = await client.call("preview_joint_move", **args, state_revision=revision)
        receipt = {"task_id": task, "move_id": plan["move_id"]}
        await arm.stop("Owner revoked control")
        revoked = await client.call("task_board", task_id=task)
        assert not revoked["grant_match"] and revoked["status"] == "review"
        assert "authorization" in await client.call("move_joint", **receipt, error=True)
        assert (await client.call("get_joint_group", **receipt))["status"] == "rejected"
        assert arm.state()["joints"] == before["joints"]


async def test_local_inspector_grant_never_matches_a_remote_task(station, mcp_client):
    arm = station.controller
    await arm.engage()
    async with mcp_client(station) as client:
        with arm.inspector_grant(arm.state()["state_revision"]) as (task, _):
            state = await client.call("get_robot_state")
            assert await client.call("task_board", task_id=task, error=True)
            assert "grant_match" not in state and "remaining_seconds" not in state
            assert task not in json.dumps(state)
            pose = {"task_id": task, "state_revision": state["state_revision"]}
            targets = {"shoulder_pan": 4, "wrist_flex": -3}
            assert await client.call("preview_joint_group", **pose, targets=targets, error=True)
            assert await client.call("preview_joint_move", **pose, joint="wrist_roll", target=2, error=True)
            assert await client.call("move_joint_group", task_id=task, move_id="pair", error=True)
            assert arm.state()["state_revision"] == state["state_revision"]


async def test_move_requires_current_authority_and_rejects_wrong_types_and_replays(station, mcp_client):
    async with mcp_client(station) as client:
        arm = station.controller
        await arm.engage()
        task_id = assign_task(station)
        state = await client.call("get_robot_state")
        assert state["mode"] == "ai" and "remaining_seconds" not in state
        assert task_id not in json.dumps(state)
        args = {
            "joint": "wrist_roll",
            "target": 1,
            "task_id": task_id,
            "state_revision": state["state_revision"],
        }
        for bad in [
            {"task_id": ""},
            {"task_id": "wrong"},
            {"joint": "unknown"},
            {"target": True},
            {"target": "1"},
            {"state_revision": False},
            {"state_revision": "1"},
        ]:
            assert await client.call("preview_joint_move", error=True, **(args | bad))
            assert arm.state()["state_revision"] == state["state_revision"]
        observation = await client.call("preview_joint_move", **(args | {"task_id": None}))
        assert observation["move_id"] is None
        preview = await client.call(
            "preview_joint_move", **args, compare=[[{"joint": "shoulder_lift", "target": 5}]]
        )
        assert task_id not in json.dumps(preview)
        assert "move_id" not in preview["comparisons"][0][0]
        receipt = {"task_id": task_id, "move_id": preview["move_id"]}
        assert receipt["move_id"] and preview["contact_mode"] == "avoid"
        for invalid in (
            {"task_id": "wrong"},
            {"move_id": ""},
            {"move_id": "unknown"},
            {"joint": "elbow_flex"},
            {"target": 2},
            {"state_revision": state["state_revision"]},
            {"contact_mode": "detect"},
        ):
            assert await client.call("move_joint", **(receipt | invalid), error=True)
        assert "matching" in await client.call("move_joint_group", **receipt, error=True)
        saved = await client.call("get_joint_group", **receipt)
        assert saved["targets"] == {"wrist_roll": 1} and saved["contact_mode"] == "avoid"
        assert "preview" not in saved and "start_encoders" not in saved
        assert arm.state()["joints"] == state["joints"]
        moved = await client.call("move_joint", **receipt)
        assert moved["joint"] == "wrist_roll" and moved["target"] == 1
        assert moved["start_encoder"] == state["joints"]["wrist_roll"]["encoder"]
        assert moved["encoder"] == moved["target_encoder"] == arm.state()["joints"]["wrist_roll"]["encoder"]
        assert moved["position"] == pytest.approx(1, abs=0.1)
        assert moved["state_revision"] > state["state_revision"]
        recovered = await client.call("get_joint_group", **receipt)
        assert recovered["status"] == "settled" and "preview" not in recovered
        assert recovered["results"] == {"wrist_roll": moved}
        assert "unused preview" in await client.call("move_joint", **receipt, error=True)
        stopped = await client.call("stop_motion")
        assert arm.active_task_id is None and stopped["mode"] == "manual"
        assert task_id not in json.dumps(stopped)
        assert station.state()["last_grant_end"] == {"task_id": task_id, "reason": "MCP stop"}
        assert "last_grant_end" not in stopped
        assert stopped["gripper_position_mm"] == pytest.approx(
            preview["predicted_gripper_position_mm"], abs=0.1
        )
        for axis in ("approach", "jaw_opening"):
            assert stopped["gripper_orientation"][axis] == pytest.approx(
                preview["predicted_gripper_orientation"][axis], abs=0.002
            )
        assert "authorization" in await client.call("move_joint", error=True, **receipt)
        assert await client.call("get_joint_group", **receipt) == recovered
        successes = [event for event in station.events if event["outcome"] == "success"]
        by_name = {event["action"]: event["details"] for event in successes}
        for action in ("Motion authorized", "move_joint", "Stopped"):
            assert by_name[action]["task_id"] == task_id
        assert stopped["hold"]["verified"]
        assert stopped["hold"] == by_name["Stopped"]["hold"] == by_name["stop_motion"]["result"]
        assert by_name["move_joint"]["result"] == moved
        assert "Move joint" not in by_name
        for action in ("get_robot_state", "stop_motion"):
            assert by_name[action]["active_task_id"] == task_id
            assert "task_id" not in by_name[action]
        assert by_name["move_joint"]["move_id"] == receipt["move_id"]
        assert by_name["move_joint"]["target"] == 1 and by_name["move_joint"]["joint"] == "wrist_roll"


async def test_grant_closure_requires_a_manager_review(station, mcp_client):
    arm = station.controller
    await arm.engage()
    task = arm.grant()
    station.board.open(task, "Check first touch")
    before = arm.state()
    review = {"task_id": task, "action": "block", "version": 1, "note": "No support at first touch."}
    listing = await inspect_tool(station, {"method": "tools/list", "params": {}})
    assert "task_board" not in {t["name"] for t in listing["response"]["result"]["tools"]}
    for role in ("manipulation", "perception", "learning"):
        async with mcp_client(station, role) as client:
            assert await client.call("task_board", error=True, **review)
    async with mcp_client(station, "manager") as manager:
        tools = {t["name"]: t for t in (await manager.rpc("tools/list", {}))["tools"]}
        schema = tools["task_board"]["inputSchema"]
        assert schema["required"] == ["task_id"]
        action = schema["properties"]["action"]
        assert "manager" in action["description"].lower() and "stationary" in action["description"]
        assert set(action["enum"]) == {"read", "update", "comment", "complete", "block"}
        for field in review:
            missing = {k: v for k, v in review.items() if k != field}
            assert await manager.call("task_board", error=True, **missing)
        for bad in ({"task_id": ""}, {"action": "pending"}, {"note": " \t"}, {"role": "manager"}):
            assert await manager.call("task_board", error=True, **(review | bad))
        assert arm.team_task_id == task and arm.state() == before
        closed = await manager.call("task_board", **review)
        assert closed["status"] == "blocked" and closed["summary"] == review["note"]
        assert not closed["grant_match"] and arm.state()["mode"] == "manual"
        event = station.events[0]
        assert event["action"] == "task_board" and event["outcome"] == "success"
        assert event["details"]["active_task_id"] == event["details"]["task_id"] == task
        assert event["details"]["role"] == "manager" and event["details"]["action"] == "block"
        assert event["details"]["result"]["status"] == "blocked" and review["note"] not in str(event)
        held = arm.state()
        assert await manager.call("task_board", error=True, **review)
        assert arm.team_task_id is None and arm.state() == held


@pytest.mark.parametrize("role", ["manager", "manipulation"])
async def test_emergency_alone_can_interrupt_movement(station, mcp_client, role):
    arm = station.controller
    await arm.engage()
    task = arm.grant()
    station.board.open(task, "Hold the pose")
    async with mcp_client(station, "manager") as client, arm._motion(arm.state()["state_revision"], task):
        error = await client.call(
            "task_board", task_id=task, action="complete", version=1, note="Done", error=True
        )
        assert "movement" in error and arm.team_task_id == task and arm.state()["moving"]
        client.headers["Authorization"] = "Bearer " + robot_token(station.settings.robot_key, role)
        stopped = await client.call("stop_motion")
        assert not stopped["moving"] and stopped["mode"] == "manual" and not arm.active_task_id
        event = station.events[0]["details"]
        assert event["role"] == role and event["stop_type"] == "emergency"
        assert event["active_task_id"] == task and "task_id" not in event
        assert (await client.call("task_board", task_id=task))["status"] == "review"


async def test_late_closeout_cannot_end_a_new_task_but_emergency_stop_always_can(station, mcp_client):
    arm = station.controller
    async with mcp_client(station, "manager") as client:
        await arm.engage()
        first = arm.grant()
        station.board.open(first, "Verify the pose")
        review = {"task_id": first, "action": "complete", "version": 1, "note": "Target reached."}
        closed = await client.call("task_board", **review)
        assert closed["status"] == "completed" and arm.state()["mode"] == "manual"
        assert not (await client.call("task_board", task_id=first))["grant_match"]
        assert station.events[0]["details"]["task_id"] == first
        assert "active_task_id" not in station.events[0]["details"]
        current = arm.grant()
        station.board.open(current, "Second request")
        stale = await client.call("task_board", task_id=first)
        assert stale["task_id"] == first and not stale["grant_match"] and current not in json.dumps(stale)
        assert (await client.call("task_board", task_id=current))["grant_match"]
        assert await client.call("get_joint_group", task_id=first, move_id="old", error=True)
        revision = arm.state()["state_revision"]
        error = await client.call("task_board", error=True, **review)
        assert current not in error
        stale_events = [
            e
            for e in station.events
            if e["details"].get("task_id") == first and e["details"].get("active_task_id") == current
        ]
        assert [(e["action"], e["outcome"]) for e in stale_events] == [
            ("task_board", "error"),
            ("get_joint_group", "error"),
            ("task_board", "success"),
        ]
        await client.call("task_board", task_id=station.settings.robot_key, error=True)
        assert station.events[0]["details"]["task_id"] == "[private]"
        for invalid in ("", first, None):
            assert "Unknown tool argument" in await client.call("stop_motion", error=True, task_id=invalid)
        assert arm.team_task_id == current and arm.state()["state_revision"] == revision
        emergency = await client.call("stop_motion")
        assert emergency["mode"] == "manual" and arm.team_task_id is None


async def test_capture_discards_frame_if_state_changed_during_exposure(station, mcp_client, monkeypatch):
    async with mcp_client(station) as client:
        station.settings.owner_key = "owner-secret"
        station.settings.organization_id = "org"
        upload = AsyncMock()
        monkeypatch.setattr(Organization, "upload", upload)

        async def interrupted():
            await station.controller.stop("operator takeover")
            return b"pre-takeover-jpeg", "webcam"

        monkeypatch.setattr(station.camera, "capture", interrupted)
        error = await client.call("capture_view", error=True)
        assert "moved" in error.lower()
        with pytest.raises(RuntimeError, match="moved"):
            await station.capture(upload=False)
        upload.assert_not_awaited()
        assert not station.photos


async def test_manipulation_can_coordinate_several_joints_on_one_task_until_stop(station, mcp_client):
    async with mcp_client(station) as client:
        arm = station.controller
        await arm.engage()
        task = assign_task(station)
        for joint, target in (("shoulder_lift", -4), ("wrist_roll", 3)):
            state = await client.call("get_robot_state")
            assert state["mode"] == "ai" and task not in json.dumps(state)
            preview = await client.call(
                "preview_joint_move",
                joint=joint,
                target=target,
                task_id=task,
                state_revision=state["state_revision"],
            )
            movement = await client.call("move_joint", move_id=preview["move_id"], task_id=task)
            assert movement["position"] == pytest.approx(target, abs=0.1)
        state = await client.call("stop_motion")
        assert state["mode"] == "manual"
        assert "authorization" in await client.call(
            "move_joint", task_id=task, move_id=preview["move_id"], error=True
        )


async def test_authorized_elbow_stopping_short_reports_error_and_revokes_task(
    station, mcp_client, monkeypatch
):
    async with mcp_client(station) as client:
        arm = station.controller
        await arm.engage()
        joint = "elbow_flex"
        task = assign_task(station)
        state = await client.call("get_robot_state")
        start = state["joints"][joint]["encoder"]
        args = {"joint": joint, "target": -3, "state_revision": state["state_revision"]}
        preview = await client.call("preview_joint_move", **args, task_id=task)
        receipt = {"task_id": task, "move_id": preview["move_id"]}
        assert "34-count" in preview["motion_warning"] and "11 counts" in preview["motion_warning"]
        write = arm._write

        async def partial_travel(values):
            await write({joint: max(values[joint], start - 14)})

        monkeypatch.setattr(arm, "_write", partial_travel)
        error = await client.call("move_joint", **receipt, error=True)
        assert "stopped short" in error and "14 of 34" in error
        event = next(item for item in station.events if item["action"] == "move_joint")
        assert event["outcome"] == "error" and "stopped short" in event["details"]["error"]

        stopped = await client.call("get_robot_state")
        assert stopped["mode"] == "manual" and stopped["fault"] is None
        assert arm.active_task_id is None
        assert stopped["joints"][joint]["encoder"] == start - 14
        assert "stopped short" in station.state()["motion_error"]
        assert (await client.call("get_joint_group", **receipt))["status"] == "unverified"
        assert "authorization" in await client.call("move_joint", **receipt, error=True)
        assert await client.call("get_robot_state") == stopped

        # A separate owner task requests a 20 mm lift from the simulator's new pose
        monkeypatch.setattr(arm, "_write", write)
        new_task = assign_task(station)
        fresh = await client.call("get_robot_state")
        args["state_revision"] = fresh["state_revision"]
        retry = await client.call("preview_joint_move", **args, task_id=new_task)
        assert "20 counts short" in retry["rejection_reason"]
        assert retry["move_id"] is retry["motion_warning"] is None
        assert await client.call("get_robot_state") == fresh
        assert fresh["mode"] == "ai" and fresh["joints"] == stopped["joints"]
        alternative = {"joint": "wrist_flex", "target": -7.2, "state_revision": fresh["state_revision"]}
        preview = await client.call("preview_joint_move", **alternative, task_id=new_task)
        assert preview["motion_warning"] is None
        assert 19 < preview["predicted_gripper_displacement_mm"]["z"] <= 20
        await client.call("move_joint", task_id=new_task, move_id=preview["move_id"])
        result = await client.call("stop_motion")
        assert 19 < result["gripper_position_mm"]["z"] - fresh["gripper_position_mm"]["z"] <= 20
        assert result["joints"][joint]["encoder"] == start - 14


@pytest.mark.parametrize("change", ["disconnect", "rotate", "endpoint", "shutdown"])
async def test_mcp_rechecks_access_when_a_slow_body_arrives(station, mcp_client, monkeypatch, change):
    station.settings.organization_id = "test"
    station.settings.owner_key = "owner"
    capture = AsyncMock(return_value=(b"jpeg", "phone"))
    monkeypatch.setattr(station.camera, "capture", capture)
    monkeypatch.setattr(Organization, "upload", AsyncMock(return_value="photo.jpg"))

    async def body():
        yield b'{"jsonrpc":"2.0","id":1,"method":"tools/call",'
        if change == "disconnect":
            await station.setup("disconnect-organization", {})
        elif change == "rotate":
            station.settings.robot_key = "rotated"
        elif change == "endpoint":
            station.tunnel.url = ""
        else:
            station.closing = True
        yield b'"params":{"name":"capture_view","arguments":{}}}'

    async with mcp_client(station) as client:
        response = await client.post("/mcp", content=body(), headers={"Content-Type": "application/json"})
        assert response.status_code == (503 if change == "shutdown" else 403)
        capture.assert_not_awaited()


async def test_detected_contact_is_distinct_from_grasp_and_normal_position_completion(station, mcp_client):
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        assert state["gripper_contact"]["ready"] and "Virtual object" in state["gripper_contact"]["reason"]
        args = {"joint": "gripper", "target": 25, "task_id": task, "contact_mode": "detect"}
        revision = state["state_revision"]
        for invalid in ({"joint": "wrist_roll"}, {"contact_mode": "force"}):
            assert await client.call(
                "preview_joint_move", **(args | invalid), state_revision=revision, error=True
            )
        for target in (65, 0):
            invalid = await client.call(
                "preview_joint_move", **(args | {"target": target}), state_revision=revision
            )
            assert "reference range" in invalid["rejection_reason"]
            assert invalid["move_id"] is invalid["motion_warning"] is None
            assert arm.active_task_id == task and await client.call("get_robot_state") == state
            assert not arm.gripper.history
        preview = await client.call("preview_joint_move", **args, state_revision=revision)
        assert preview["contact_mode"] == "detect"
        receipt = {"move_id": preview["move_id"], "task_id": task}
        assert "Unknown tool argument" in await client.call(
            "move_joint", **receipt, contact_mode="avoid", error=True
        )
        assert not arm.gripper.history
        hit = await client.call("move_joint", **receipt)
        assert hit["outcome"] == "contact_detected" and not hit["target_reached"]
        assert hit["contact"]["position_hold_verified"] and hit["contact"]["position"] == 30
        assert hit["contact"]["current"] and hit["contact"]["load"]
        assert hit["position"] == 30 and hit["target"] == 25
        assert hit["error_counts"] == abs(hit["target_encoder"] - hit["encoder"])
        assert hit["error_counts"] > hit["tolerance_counts"]
        assert station.events[0]["outcome"] == "contact" and arm.team_task_id == task
        recovered = await client.call("get_joint_group", **receipt)
        assert recovered["status"] == "settled" and recovered["results"] == {"gripper": hit}
        assert "unused preview" in await client.call("move_joint", **receipt, error=True)
        current = await client.call("get_robot_state")
        assert not current["fault"] and current["joints"]["gripper"]["target"] == 30
        assert current["gripper_contact"]["contact_latched"] and current["gripper_contact"]["ready"]
        another = await client.call("preview_joint_move", **args, state_revision=current["state_revision"])
        assert "Open the gripper" in another["rejection_reason"] and another["move_id"] is None
        assert await client.call("get_robot_state") == current
        opening = await client.call(
            "preview_joint_move",
            joint="gripper",
            target=32,
            task_id=task,
            state_revision=current["state_revision"],
        )
        opened = await client.call("move_joint", move_id=opening["move_id"], task_id=task)
        assert opened["outcome"] == "target_reached" and opened["contact"] is None
        closing = await client.call(
            "preview_joint_move",
            joint="gripper",
            target=26,
            task_id=task,
            state_revision=opened["state_revision"],
        )
        empty = await client.call("move_joint", move_id=closing["move_id"], task_id=task)
        assert empty["position"] == 26 and empty["target_reached"] and empty["contact"] is None
        assert arm.state()["gripper_contact"] == state["gripper_contact"]
        await client.call("stop_motion")


async def test_unrecognized_arguments_cannot_disable_detection_or_stop_another_task(station, mcp_client):
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    async with mcp_client(station) as client:
        state = arm.state()
        for name, args in [
            (
                "preview_joint_move",
                {
                    "joint": "gripper",
                    "target": 20,
                    "task_id": task,
                    "state_revision": state["state_revision"],
                    "contactMode": "detect",
                },
            ),
            ("stop_motion", {"taskId": "another-task"}),
        ]:
            error = await client.call(name, **args, error=True)
            assert "Unknown tool argument" in error
            assert arm.active_task_id == task and arm.state()["state_revision"] == state["state_revision"]
            assert not arm.gripper.history


async def test_review_exact_group_once_then_reconcile_a_lost_reply(station, mcp_client):
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    targets = {"shoulder_lift": 3, "wrist_flex": -5}
    args = {"targets": targets, "state_revision": arm.state()["state_revision"]}
    async with mcp_client(station) as client:
        observation = await client.call("preview_joint_group", **args)
        assert observation["move_id"] is None
        plan = await client.call("preview_joint_group", task_id=task, **args)
        assert plan["status"] == "previewed" and plan["targets"] == targets
        assert task not in json.dumps(plan)
        assert plan["preview"] == observation["preview"]
        preview = plan["preview"]
        assert set(preview["start_encoders"]) == set(JOINTS)
        assert preview["simultaneous"] and not preview["collision_checked"]
        assert preview["scene_geometry"] == "unknown"
        assert set(preview["max_tip_displacement_mm"]) == {"fixed_tip", "moving_tip"}
        start = (await client.call("get_robot_state"))["arm_landmarks_mm"]
        for tip in ("fixed_tip", "moving_tip"):
            end = preview["predicted_arm_landmarks_mm"][tip]
            assert preview["tip_displacements_mm"][tip] == {
                axis: end[axis] - start[tip][axis] for axis in "xyz"
            }
            assert preview["max_tip_displacement_mm"][tip] > 0
        receipt = {"task_id": task, "move_id": plan["move_id"]}
        assert "matching" in await client.call("move_joint", **receipt, error=True)
        for invalid in (
            {"move_id": "unreviewed"},
            {"task_id": "other"},
            {"targets": targets | {"wrist_flex": 6}},
            {"contact_mode": "detect"},
            {"state_revision": args["state_revision"] + 1},
        ):
            assert await client.call("move_joint_group", **(receipt | invalid), error=True)
            assert arm.state()["state_revision"] == args["state_revision"]
        settled = await client.call("move_joint_group", **receipt)
        assert settled["status"] == "settled" and "preview" not in settled
        assert settled["state_revision"] == arm.state()["state_revision"]
        for joint, target in targets.items():
            measured = settled["results"][joint]
            assert measured["target"] == target and measured["target_reached"]
            assert measured["position"] == arm.state()["joints"][joint]["position"]
            assert measured["encoder"] == measured["target_encoder"]
        assert "unused preview" in await client.call("move_joint_group", **receipt, error=True)
        assert await client.call("get_joint_group", **receipt) == settled
        assert arm.state()["state_revision"] == settled["state_revision"]
        await client.call("stop_motion")
        assert await client.call("get_joint_group", **receipt) == settled
        assert await client.call("get_joint_group", task_id="wrong", move_id=plan["move_id"], error=True)


async def test_concurrent_commits_move_once_and_capture_the_settled_pose(station, mcp_client, monkeypatch):
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    targets = {"wrist_flex": 2, "shoulder_pan": -3}
    args = {"task_id": task, "targets": targets, "state_revision": arm.state()["state_revision"]}
    station.settings.owner_key = "owner-secret"
    station.settings.organization_id = "org"
    capture = AsyncMock(return_value=(b"frame", "webcam"))
    upload = AsyncMock(return_value="settled.jpg")
    monkeypatch.setattr(station.camera, "capture", capture)
    monkeypatch.setattr(Organization, "upload", upload)
    async with mcp_client(station) as client:
        reviewed = await client.call("preview_joint_group", **args)
        shared = {"task_id": task, "move_id": reviewed["move_id"]}
        assert reviewed["status"] == "previewed" and reviewed["preview"]["targets"] == targets
        assert await client.call("get_joint_group", **shared) == {
            k: v for k, v in reviewed.items() if k != "preview"
        }
        assert arm.state()["state_revision"] == args["state_revision"]
        attempts = await asyncio.gather(
            *(client.rpc("tools/call", {"name": "move_joint_group", "arguments": shared}) for _ in range(2))
        )
        assert sum(result["isError"] for result in attempts) == 1
        result = await client.call("get_joint_group", **shared)
        assert result["status"] == "settled" and set(result["results"]) == set(targets)
        capture.assert_not_awaited()
        still = await client.call("capture_view")
        capture.assert_awaited_once()
        upload.assert_awaited_once_with(b"frame")
        assert still["attachments"][0]["context"]["state_revision"] == result["state_revision"]
        assert (
            sum(e["action"] == "move_joint_group" and e["outcome"] == "success" for e in station.events) == 1
        )


async def test_single_move_lookup_during_commit_and_after_lost_reply(station, mcp_client, monkeypatch):
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    started, release = asyncio.Event(), asyncio.Event()
    move = arm.move

    async def pause(*args, **kwargs):
        started.set()
        await release.wait()
        return await move(*args, **kwargs)

    motor = AsyncMock(side_effect=pause)
    monkeypatch.setattr(arm, "move", motor)
    async with mcp_client(station) as client:
        plan = await client.call(
            "preview_joint_move",
            task_id=task,
            joint="wrist_roll",
            target=2,
            state_revision=arm.state()["state_revision"],
        )
        receipt = {"move_id": plan["move_id"], "task_id": task}
        commit = asyncio.create_task(client.call("move_joint", **receipt))
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            pending = await client.call("get_joint_group", **receipt)
            assert pending["status"] == "moving" and pending["results"] is None and "preview" not in pending
            assert "unused preview" in await client.call("move_joint", **receipt, error=True)
        finally:
            release.set()
            await commit
        recovered = await client.call("get_joint_group", **receipt)
        assert recovered["status"] == "settled" and recovered["results"]["wrist_roll"]["target_reached"]
        assert recovered["state_revision"] == arm.state()["state_revision"]
        assert "unused preview" in await client.call("move_joint", **receipt, error=True)
        motor.assert_awaited_once()


async def test_revoked_group_preview_cannot_transfer_to_another_grant(station, mcp_client):
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    before = arm.state()
    targets = {"wrist_roll": 3, "elbow_flex": 5}
    args = {"task_id": task, "state_revision": before["state_revision"], "targets": targets}
    async with mcp_client(station) as client:
        plan = await client.call("preview_joint_group", **args)
        receipt = {"move_id": plan["move_id"], "task_id": task}
        await arm.stop("Operator revoked control")
        new_task = assign_task(station)
        assert "authorization" in await client.call("move_joint_group", **receipt, error=True)
        assert "Unknown" in await client.call(
            "move_joint_group", move_id=plan["move_id"], task_id=new_task, error=True
        )
        assert (await client.call("get_joint_group", **receipt))["status"] == "rejected"
        assert arm.team_task_id == new_task and arm.state()["joints"] == before["joints"]


@pytest_asyncio.fixture
async def hardware(station, bus):
    arm = station.controller
    await arm.disconnect()
    arm.simulated = False
    await arm.connect("mock", "so101")
    await arm.engage()
    station.dashboards.add(object())
    bus.calls.clear()
    return arm


async def test_stop_reports_its_own_unconfirmed_hold(station, hardware, bus, mcp_client, monkeypatch):
    task = assign_task(station)
    read = bus.sync_read

    def moving_wrist(register, **kwargs):
        values = read(register, **kwargs)
        if register == "Present_Speed":
            values["wrist_roll"] = 100
        return values

    with monkeypatch.context() as patch:
        patch.setattr(bus, "sync_read", moving_wrist)
        async with mcp_client(station) as client:
            result = await client.call("stop_motion")
    assert hardware.team_task_id is None
    assert result["hold"]["verified"] is False and result["hold"]["fault"]
    assert station.board.read(task)["hold_verified"] is False
    stopped = next(event for event in station.events if event["action"] == "Stopped")
    assert stopped["details"]["hold"] == result["hold"]
    assert stopped["outcome"] == station.events[0]["outcome"] == "error"


async def test_physical_single_requires_unchanged_primary_preview(station, hardware, bus, mcp_client):
    task = assign_task(station)
    async with mcp_client(station) as client:
        args = {"joint": "wrist_roll", "target": 4, "state_revision": hardware.state()["state_revision"]}
        preview = await client.call("preview_joint_move", **args, task_id=task)
        receipt = {"task_id": task, "move_id": preview["move_id"]}
        assert preview["start_encoders"] == bus.raw
        for replacement in (None, {}, bus.raw):
            assert "Unknown tool argument" in await client.call(
                "move_joint", **receipt, start_encoders=replacement, error=True
            )
        bus.raw["elbow_flex"] += 10
        error = await client.call("move_joint", **receipt, error=True)
        assert "No movement commanded" in error and not bus.calls
        assert (await client.call("get_joint_group", **receipt))["status"] == "rejected"
        assert hardware.active_task_id == task
        state = await client.call("get_robot_state")
        args["state_revision"] = state["state_revision"]
        fresh = await client.call("preview_joint_move", **args, task_id=task)
        result = await client.call("move_joint", task_id=task, move_id=fresh["move_id"])
        assert result["target_reached"] and result["start_encoder"] == fresh["start_encoders"]["wrist_roll"]


async def test_inspector_and_team_cannot_use_each_others_single_move_ids(station, hardware, bus, mcp_client):
    async def inspect(name, **args):
        request = {"method": "tools/call", "params": {"name": name, "arguments": args}, "confirmed": True}
        return (await inspect_tool(station, request))["response"]["result"]

    target = {"joint": "wrist_roll", "target": 4}
    async with mcp_client(station) as client:
        local = await inspect(
            "preview_joint_move", **target, state_revision=hardware.state()["state_revision"]
        )
        private = local["structuredContent"]["move_id"]
        assert private
        task = assign_task(station)
        team = await client.call(
            "preview_joint_move", **target, state_revision=hardware.state()["state_revision"], task_id=task
        )
        for name in ("move_joint", "get_joint_group"):
            assert "Unknown move" in await client.call(name, move_id=private, task_id=task, error=True)
            denied = await inspect(name, move_id=team["move_id"])
            assert denied["isError"] and "Unknown move" in denied["content"][0]["text"]
        assert not bus.calls and hardware.team_task_id == task
        receipt = {"task_id": task, "move_id": team["move_id"]}
        assert (await client.call("get_joint_group", **receipt))["status"] == "previewed"


async def test_hardware_team_access_keeps_inspector_group_confirmation_local(
    station, hardware, bus, mcp_client
):
    arm = hardware
    targets = {"shoulder_pan": 4, "wrist_flex": -3}
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        assert state["group_mode"] == "team" and not state["simulated"]
        tools = {t["name"]: t for t in (await client.rpc("tools/list", {}))["tools"]}
        for name in ("move_joint", "move_joint_group", "stop_motion"):
            assert tools[name]["annotations"]["openWorldHint"]
        axes = set(JOINTS) - {"gripper"}
        schema = tools["preview_joint_group"]["inputSchema"]["properties"]["targets"]
        assert schema["maxProperties"] == len(axes) and set(schema["propertyNames"]["enum"]) == axes
        assert "targets" not in tools["move_joint_group"]["inputSchema"]["properties"]

        pose = {"task_id": "ungranted", "state_revision": state["state_revision"]}
        assert await client.call("preview_joint_group", **pose, targets=targets, error=True)
        assert not bus.calls and not arm.motion_active

        args = {"targets": targets, "state_revision": arm.state()["state_revision"]}
        request = {"method": "tools/call", "params": {"name": "preview_joint_group", "arguments": args}}
        preview = (await inspect_tool(station, request))["response"]["result"]["structuredContent"]
        assert not preview["simulated"] and preview["preview"]["start_encoders"] == bus.raw
        command = {"move_id": preview["move_id"]}
        assert await client.call("move_joint_group", **command, task_id="inspector", error=True)
        request["params"] = {"name": "move_joint_group", "arguments": command}
        with pytest.raises(ValueError, match="confirm"):
            await inspect_tool(station, request)
        assert not bus.calls
        request["confirmed"] = True
        result = (await inspect_tool(station, request))["response"]["result"]["structuredContent"]
        assert result["status"] == "settled" and not result["simulated"]
        assert result["state_revision"] == arm.state()["state_revision"] and not arm.motion_active
        assert bus.calls and all(set(write) == set(targets) for write in bus.calls)


@pytest.mark.parametrize("drift", [False, True])
async def test_team_hardware_group_commits_only_the_reviewed_pose(station, hardware, bus, mcp_client, drift):
    task = assign_task(station)
    targets = {"wrist_flex": 4, "wrist_roll": -5}
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        assert state["group_mode"] == "team"
        pose = {"task_id": task, "state_revision": state["state_revision"]}
        for invalid in ({"gripper": 25}, {"wrist_flex": 11}):
            assert await client.call("preview_joint_group", targets=targets | invalid, **pose, error=True)
        plan = await client.call("preview_joint_group", targets=targets, **pose)
        receipt = {"task_id": task, "move_id": plan["move_id"]}
        assert not plan["preview"]["simulated"] and plan["preview"]["start_encoders"] == bus.raw
        for joint, target in targets.items():
            single = await client.call(
                "preview_joint_move", joint=joint, target=target, state_revision=pose["state_revision"]
            )
            assert plan["preview"]["precision"][joint] == {
                key: single[key] for key in ("travel_counts", "tolerance_counts", "motion_warning")
            }
        assert await client.call("move_joint_group", **receipt, start_encoders=bus.raw, error=True)
        assert not bus.calls
        if drift:
            # The pose revision alone cannot detect small movement on a held joint
            bus.raw["shoulder_pan"] += 3
            assert await client.call("move_joint_group", **receipt, error=True)
            assert (await client.call("get_joint_group", **receipt))["status"] == "rejected"
            assert all(set(write) == set(JOINTS) for write in bus.calls)
        else:
            result = await client.call("move_joint_group", **receipt)
            assert result["status"] == "settled" and not result["simulated"]
            for joint, target in targets.items():
                reading = result["results"][joint]
                assert reading["target"] == target and reading["encoder"] == bus.raw[joint]
            assert (await client.call("get_joint_group", **receipt)) == result
        count = len(bus.calls)
        assert await client.call("move_joint_group", **receipt, error=True)
        assert len(bus.calls) == count


async def test_group_target_and_pose_checks_precede_motion(station, mcp_client):
    arm = station.controller
    await arm.engage()
    args = {"task_id": assign_task(station), "state_revision": arm.state()["state_revision"]}
    targets = {"wrist_roll": 3, "elbow_flex": 5}
    async with mcp_client(station) as client:
        for bad in (
            {"gripper": 30},
            targets | {"unknown": 1},
            targets | {"elbow_flex": "5"},
            targets | {"wrist_roll": True},
        ):
            assert await client.call("preview_joint_group", targets=bad, **args, error=True)
        plan = await client.call("preview_joint_group", targets=targets, **args)
        single = await client.call("preview_joint_move", joint="shoulder_pan", target=2, **args)
        await client.call("move_joint", task_id=args["task_id"], move_id=single["move_id"])
        after = arm.state()
        receipt = {"task_id": args["task_id"], "move_id": plan["move_id"]}
        assert "unused preview" in await client.call("move_joint_group", **receipt, error=True)
        assert (await client.call("get_joint_group", **receipt))["status"] == "rejected"
        assert arm.state() == after


async def test_revocation_during_geometry_calculation_cannot_issue_a_preview(
    station, mcp_client, monkeypatch
):
    arm = station.controller
    await arm.engage()
    args = {"task_id": assign_task(station), "state_revision": arm.state()["state_revision"]}
    targets = {"elbow_flex": 3, "wrist_flex": 5}
    project = asyncio.to_thread

    async def interrupt(function, *args, **kwargs):
        geometry = await project(function, *args, **kwargs)
        if function is group_displacements_mm:
            await arm.stop("Operator revoked control")
        return geometry

    monkeypatch.setattr(asyncio, "to_thread", interrupt)
    async with mcp_client(station) as client:
        assert "stale" in await client.call("preview_joint_group", **args, targets=targets, error=True)
        assert not arm.team_task_id


async def test_preview_churn_preserves_settled_results_without_enabling_replay(
    station, mcp_client, monkeypatch
):
    monkeypatch.setattr("move_plans.MAX_PLANS", 2)
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    args = {
        "task_id": task,
        "state_revision": arm.state()["state_revision"],
        "targets": {"wrist_flex": 4, "shoulder_lift": 3},
    }
    async with mcp_client(station) as client:
        reviewed = await client.call("preview_joint_group", **args)
        receipt = {"task_id": task, "move_id": reviewed["move_id"]}
        settled = await client.call("move_joint_group", **receipt)
        fresh = {
            "task_id": task,
            "state_revision": settled["state_revision"],
            "targets": {"wrist_flex": 2, "shoulder_lift": 7},
        }
        earlier = await client.call("preview_joint_group", **fresh)
        latest = await client.call(
            "preview_joint_move",
            joint="wrist_flex",
            target=2,
            task_id=task,
            state_revision=fresh["state_revision"],
        )
        assert latest["move_id"] != earlier["move_id"]
        assert "Unknown" in await client.call(
            "move_joint_group", move_id=earlier["move_id"], task_id=task, error=True
        )
        assert await client.call("get_joint_group", **receipt) == settled
        assert await client.call("move_joint_group", **receipt, error=True)
        assert arm.state()["state_revision"] == fresh["state_revision"]


@pytest.mark.parametrize(
    ("preview_tool", "move_tool", "target"),
    [
        ("preview_joint_move", "move_joint", {"joint": "elbow_flex", "target": 3}),
        ("preview_joint_group", "move_joint_group", {"targets": {"elbow_flex": 3, "wrist_flex": 4}}),
    ],
)
async def test_write_failure_is_not_mistaken_for_a_rejected_preview(
    station, hardware, bus, mcp_client, monkeypatch, preview_tool, move_tool, target
):
    arm = hardware
    pose = {"task_id": assign_task(station), "state_revision": arm.state()["state_revision"]}
    write = arm._write

    async def lost_acknowledgement(command):
        await write(command)
        raise ValueError("missing acknowledgement")

    monkeypatch.setattr(arm, "_write", lost_acknowledgement)
    async with mcp_client(station) as client:
        plan = await client.call(preview_tool, **pose, **target)
        receipt = {"task_id": pose["task_id"], "move_id": plan["move_id"]}
        assert await client.call(move_tool, **receipt, error=True)
        result = await client.call("get_joint_group", **receipt)
        assert result["status"] == "unverified" and not result["results"]
        count = len(bus.calls)
        assert count and not arm.active_task_id
        assert await client.call(move_tool, **receipt, error=True)
        assert len(bus.calls) == count


async def test_role_scoped_discovery_and_dispatch_on_same_server(station, mcp_client):
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    start = arm.state()
    key = station.settings.robot_key
    async with mcp_client(station) as client:

        def use(role):
            client.headers["Authorization"] = "Bearer " + robot_token(key, role)

        movement = {
            "joint": "shoulder_pan",
            "target": 5,
            "state_revision": start["state_revision"],
            "task_id": task,
        }
        # Alternate privileges on one SDK instance, including calls without fresh discovery
        assert len((await client.rpc("tools/list", {}))["tools"]) == len(ROLE_TOOLS["manipulation"])
        group = {
            "targets": {"shoulder_pan": 4, "elbow_flex": 5},
            "state_revision": start["state_revision"],
            "task_id": task,
        }
        reviewed = await client.call("preview_joint_group", **group)
        receipt = {"move_id": reviewed["move_id"], "task_id": task}
        single = await client.call("preview_joint_move", **movement)
        single_receipt = {"move_id": single["move_id"], "task_id": task}
        for role in ("perception", "manager"):
            use(role)
            assert "unavailable" in await client.call("move_joint", **single_receipt, error=True)
            assert "Manipulation" in await client.call("preview_joint_move", **movement, error=True)
            observed = await client.call("preview_joint_move", **(movement | {"task_id": None}))
            assert observed["move_id"] is None and observed["within_joint_limits"]
            listed = await client.rpc("tools/list", {})
            assert {t["name"] for t in listed["tools"]} == set(ROLE_TOOLS[role])
            assert (await client.call("task_board", task_id=task))["grant_match"]
            assert (await client.call("get_robot_state"))["joints"] == start["joints"]
            assert "unavailable" in await client.call("preview_joint_group", **group, error=True)
            assert "unavailable" in await client.call("move_joint_group", **receipt, error=True)
        assert await client.call("get_joint_group", **receipt) == {
            k: v for k, v in reviewed.items() if k != "preview"
        }
        use("perception")
        assert "unavailable" in await client.call("get_joint_group", **receipt, error=True)
        assert "unavailable" in await client.call("stop_motion", error=True)
        assert arm.team_task_id == task
        use("learning")
        assert [tool["name"] for tool in (await client.rpc("tools/list", {}))["tools"]] == ["task_board"]
        assert "unavailable" in await client.call("get_robot_state", error=True)
        assert "unavailable" in await client.call("move_joint", **single_receipt, error=True)
        assert "unavailable" in await client.call("stop_motion", error=True)
        for token in (key, robot_token(key, "other")):
            client.headers["Authorization"] = "Bearer " + token
            assert (await client.post("/mcp")).status_code == 401
        use("manipulation")
        result = await client.call("move_joint", **single_receipt)
        assert result["target_reached"] and result["position"] == pytest.approx(5, abs=0.1)
        assert result["start_position"] == 0
        measured = arm.state()["joints"]
        for joint, initial in start["joints"].items():
            if joint != "shoulder_pan":
                assert measured[joint]["encoder"] == initial["encoder"]
        ticket = await client.call(
            "task_board",
            task_id=task,
            action="update",
            version=2,
            owner="manager",
            next_action="Verify shoulder pan",
            note=f"Shoulder pan settled at {result['position']}°",
        )
        use("manager")
        lookup = await client.call("get_joint_group", **single_receipt)
        assert lookup["status"] == "settled" and lookup["results"] == {"shoulder_pan": result}
        closed = await client.call(
            "task_board", task_id=task, action="complete", version=ticket["version"], note="Verified pan"
        )
        assert arm.state()["mode"] == "manual" and not arm.team_task_id
        use("learning")
        assert await client.call("task_board", task_id=task) == closed


async def test_handoff_during_group_preflight_rejects_without_motor_writes(
    station, hardware, bus, mcp_client, monkeypatch
):
    task = assign_task(station)
    sample = hardware._sample_group

    async def pause_during_read(limits):
        await sample(limits)
        station.board.update(
            task, "manager", 2, "Pause", owner="manager", next_action="Check the new request"
        )

    monkeypatch.setattr(hardware, "_sample_group", pause_during_read)
    async with mcp_client(station) as client:
        plan = await client.call(
            "preview_joint_group",
            task_id=task,
            targets={"wrist_flex": 4, "wrist_roll": -5},
            state_revision=hardware.state()["state_revision"],
        )
        receipt = dict(task_id=task, move_id=plan["move_id"])
        assert "No movement commanded" in await client.call("move_joint_group", **receipt, error=True)
        assert (await client.call("get_joint_group", **receipt))["status"] == "rejected"
        ticket = await client.call("task_board", task_id=task)
        assert ticket["owner"] == "manager" and ticket["grant_match"] and ticket["steps"] == 0
        assert not bus.calls and not hardware.state()["fault"]
