import asyncio
import json
import sqlite3
from unittest.mock import AsyncMock

import httpx
import pytest

import settings
from conftest import assign_task
from organization import robot_token
from server import dashboard_app
from station import Station

pytestmark = pytest.mark.asyncio


def handoff(task_id, version, owner):
    return dict(
        task_id=task_id,
        action="update",
        version=version,
        note="Review the measured position.",
        owner=owner,
        next_action="Compare the view with the earlier one.",
    )


async def test_review_round_trip_pauses_movement_and_retires_old_previews(station, mcp_client):
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    async with (
        mcp_client(station) as mover,
        mcp_client(station, "perception") as reviewer,
        mcp_client(station, "manager") as manager,
    ):
        start = arm.state()
        targets = {"shoulder_pan": 2, "wrist_flex": -3}
        plan = await mover.call(
            "preview_joint_group", task_id=task, targets=targets, state_revision=start["state_revision"]
        )
        request = handoff(task, 2, "perception")
        for client in (reviewer, manager):
            assert await client.call(
                "task_board", task_id=task, action="complete", version=2, note="Done", error=True
            )
        assert await mover.call("task_board", **request, limits="Extra travel", error=True)
        ticket = await mover.call("task_board", **request)
        assert ticket["status"] == "review" and ticket["review_for"] == "manipulation"
        assert ticket["grant_match"] and ticket["owner"] == "perception"
        assert "stale" in await mover.call("task_board", **request, error=True)
        assert await mover.call("task_board", **handoff(task, 3, "manipulation"), error=True)
        state = await mover.call("get_robot_state")
        args = {"targets": targets, "state_revision": state["state_revision"]}
        assert await mover.call("preview_joint_group", **args, task_id=task, error=True)
        assert (await mover.call("preview_joint_group", **args))["move_id"] is None
        returned = await reviewer.call("task_board", **handoff(task, 3, "manipulation"))
        assert returned["owner"] == "manipulation" and returned["review_for"] is None
        assert returned["criteria"] == ticket["criteria"] and returned["limits"] == ticket["limits"]
        assert await mover.call("move_joint_group", task_id=task, move_id=plan["move_id"], error=True)
        assert start["joints"] == arm.state()["joints"]

        totals = dict.fromkeys(targets, 0.0)
        for sign in (1, -1):
            selected = {k: sign * v for k, v in targets.items()}
            preview = await mover.call(
                "preview_joint_group",
                task_id=task,
                targets=selected,
                state_revision=arm.state()["state_revision"],
            )
            receipt = await mover.call("move_joint_group", task_id=task, move_id=preview["move_id"])
            for name, actual in receipt["results"].items():
                totals[name] += abs(actual["position"] - actual["start_position"])
        state = await mover.call("task_board", task_id=task)
        assert state["version"] == 4 and state["steps"] == 2
        assert state["travel"] == pytest.approx(totals)
        assert "shoulder_pan" in state["last_move"]
        assert state["objective"] == ticket["objective"]

        station.board.follow_up(task, "Limit the whole task to three moves.")
        paused = await manager.call("task_board", task_id=task)
        assert paused["owner"] == "manager" and paused["criteria"] == paused["limits"] == ""
        revised = await manager.call(
            "task_board",
            **handoff(task, paused["version"], "manipulation"),
            criteria=state["criteria"],
            limits="Empty arm only. Three moves total.",
        )
        assert revised["limits"] == "Empty arm only. Three moves total."
        for field in ("steps", "travel", "last_move"):
            assert revised[field] == state[field]


async def test_manager_pause_supersedes_review_without_restoring_movement(station, mcp_client):
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    async with (
        mcp_client(station) as mover,
        mcp_client(station, "perception") as reviewer,
        mcp_client(station, "manager") as manager,
    ):
        review = await mover.call("task_board", **handoff(task, 2, "perception"))
        paused = await manager.call("task_board", **handoff(task, review["version"], "manager"))
        assert paused["grant_match"] and paused["review_for"] is None
        for version in (review["version"], paused["version"]):
            assert await reviewer.call("task_board", **handoff(task, version, "manipulation"), error=True)
        finding = await reviewer.call(
            "task_board", task_id=task, action="comment", version=paused["version"], note="Target obscured"
        )
        assert finding["owner"] == "manager" and finding["steps"] == 0
        target = dict(task_id=task, joint="shoulder_pan", target=2)
        assert await mover.call(
            "preview_joint_move", **target, state_revision=arm.state()["state_revision"], error=True
        )
        await manager.call("task_board", **handoff(task, finding["version"], "manipulation"))
        plan = await mover.call("preview_joint_move", **target, state_revision=arm.state()["state_revision"])
        assert plan["move_id"]


async def test_advice_cannot_create_movement_authority(station, mcp_client):
    await station.controller.engage()
    task = station.controller.grant()
    station.board.open(task, "Assess the workspace")
    async with mcp_client(station, "manager") as manager, mcp_client(station, "perception") as reviewer:
        request = handoff(task, 1, "perception")
        for missing in (
            {},
            {"criteria": "Visible"},
            {"limits": "Report only"},
            {"limits": " ", "criteria": "Visible"},
        ):
            assert await manager.call("task_board", **request, **missing, error=True)
        await manager.call("task_board", **request, criteria="Visible", limits="Report only")
        assert await reviewer.call("task_board", **handoff(task, 2, "manipulation"), error=True)
        assert await reviewer.call(
            "task_board", **handoff(task, 2, "manager"), criteria="New goal", error=True
        )
        ticket = await reviewer.call("task_board", **handoff(task, 2, "manager"))
        assert ticket["owner"] == "manager" and ticket["status"] == "review"
        assert ticket["steps"] == 0


async def test_history_pins_request_and_distinguishes_directions_from_notes(station, mcp_client):
    await station.controller.engage()
    task = assign_task(station)
    station.board.follow_up(task, "Keep the gripper open")
    station.board.update(
        task,
        "manager",
        3,
        "Amended assignment",
        owner="manipulation",
        next_action="Verify pose",
        criteria="Open and stationary",
        limits="Empty arm only. Keep the gripper open.",
    )
    async with mcp_client(station) as client, mcp_client(station, "learning") as learning:
        write = dict(task_id=task, action="comment", version=4, note="Fresh image")
        assert await learning.call("task_board", **write, error=True)
        for error in (
            {"before_version": 2},
            {"owner": "manager"},
            {"version": True},
            {"version": "4"},
            {"note": " "},
            {"note": "x" * 4097},
            {"action": "read"},
            {"action": "update"},
        ):
            assert await client.call("task_board", **(write | error), error=True)
        for version in (4, 5, 6):
            ticket = await client.call("task_board", **(write | {"version": version}))
            assert ticket["owner"] == "manipulation" and ticket["next_action"] == "Verify pose"
        earlier = await client.call("task_board", task_id=task, before_version=3)
        assert [e["version"] for e in earlier["entries"]] == [1, 2]
        page = await client.call("task_board", task_id=task, before_version=5)
        assert [e["version"] for e in page["entries"]] == [2, 3, 4]
        assert [e["version"] for e in ticket["entries"]] == [5, 6, 7]
        assert page["version"] == ticket["version"] == 7
        assert page["objective"] == ticket["objective"] == "Exercise the assigned joints. Empty arm only."
        assert page["latest_direction"] == ticket["latest_direction"] == "Keep the gripper open"
        assert page["entries"][1]["role"] == "owner"
        assert [e["version"] for e in page["entries"] if e.get("handoff")] == [2, 4]
        assert all("handoff" not in e for e in ticket["entries"])
        assert page["entries"][1]["criteria"] == page["entries"][1]["limits"] == ""
        assert all("limits" not in entry and "criteria" not in entry for entry in ticket["entries"])
        saved = station.board.read(task)
        for item in earlier["entries"] + page["entries"] + ticket["entries"]:
            full = saved["entries"][item["version"] - 1]
            assert {**{key: ticket[key] for key in ("criteria", "limits")}, **item} == full
        assert all("criteria" in entry and "limits" in entry for entry in saved["entries"])
        await station.controller.stop("Operator stop")
        assert (await learning.call("task_board", task_id=task))["status"] == "review"
        incident = await client.call("task_board", **(write | {"version": 8}))
        assert incident["owner"] == "manager" and not incident["grant_match"]
        assert (
            incident["grant_end_reason"] == "Operator stop"
            and incident["entries"][-1]["state_revision"] is None
        )
        assert await client.call("task_board", **handoff(task, 9, "manipulation"), error=True)
        assert await client.call("task_board", **(write | {"version": 8}), error=True)


@pytest.mark.parametrize("action", ["block", "complete"])
async def test_closure_saves_the_hold_without_borrowing_later_reads(station, mcp_client, monkeypatch, action):
    arm = station.controller
    await arm.engage()
    task = arm.grant()
    station.board.open(task, "Check the final pose")
    hold = AsyncMock(wraps=arm._hold)
    monkeypatch.setattr(arm, "_hold", hold)
    async with mcp_client(station, "manager") as manager:
        ticket = await manager.call("task_board", task_id=task, action=action, version=1, note="Reviewed")
        hold.assert_awaited_once_with()
        assert ticket["hold_verified"]
        revision = ticket["entries"][-1]["state_revision"]
        assert revision == arm.state()["state_revision"]
        await manager.call("get_robot_state")
        replacement = assign_task(station)
        await manager.call("get_robot_state")
    station.events.clear()
    newer = await station.history.read(station.history.events, station.history_team, replacement, None)
    assert newer[0]["action"] == "get_robot_state" and all("hold" not in event["details"] for event in newer)
    events = await station.history.read(station.history.events, station.history_team, task, None)
    assert all(event["action"] != "get_robot_state" for event in events)
    (stopped,) = [event for event in events if event["action"] == "Stopped"]
    assert stopped["details"]["task_id"] == task
    assert stopped["details"]["hold"] == {
        "verified": True,
        "simulated": True,
        "state_revision": revision,
        "readings_stale": False,
        "moving": False,
        "engaged": True,
        "fault": None,
    }


async def test_history_failure_during_closure_never_repeats_the_hold(station, monkeypatch):
    station.history.path.mkdir()
    arm = station.controller
    await arm.engage()
    task = arm.grant()
    station.board.open(task, "Check the final pose")
    hold = AsyncMock(wraps=arm._hold)
    monkeypatch.setattr(arm, "_hold", hold)
    await station.board.close(task, "manager", 1, "Reviewed", "complete")
    assert await station.history.read(station.history.events, station.history_team, task, None) is None
    assert station.history.warning and station.board.read(task)["status"] == "completed"
    assert not arm.active_task_id and not arm.state()["moving"]
    hold.assert_awaited_once_with()


@pytest.mark.parametrize("action,status", [("block", "blocked"), ("complete", "completed")])
async def test_reporting_after_stop_never_touches_new_grant(station, mcp_client, action, status):
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    await arm.stop("Tracking error")
    newer = assign_task(station)
    before = arm.state()
    async with mcp_client(station, "manager") as manager, mcp_client(station, "learning") as learning:
        verdict = dict(task_id=task, action=action, version=3, note="Reviewed measurements")
        assert await manager.call("task_board", **handoff(task, 3, "manipulation"), error=True)
        result = await manager.call("task_board", **verdict)
        assert result["status"] == status and result["summary"] == verdict["note"]
        assert result["grant_end_reason"] == "Tracking error" and not result["grant_match"]
        report = await learning.call(
            "task_board", task_id=task, action="comment", version=4, note="Local finding"
        )
        assert report["entries"][-1]["role"] == "learning" and report["entries"][-1]["state_revision"] is None
        assert report["status"] == status and report["owner"] is None
        assert await manager.call("task_board", **(verdict | {"version": 5}), error=True)
        decision = await manager.call(
            "task_board", task_id=task, action="comment", version=5, note="Hold for a comparable run"
        )
        prior = await learning.call("task_board", task_id=task)
        assert prior == decision
        assert prior["simulated"] and prior["status"] == status and prior["summary"] == verdict["note"]
        assert [entry["role"] for entry in prior["entries"][-2:]] == ["learning", "manager"]
    assert arm.team_task_id == newer and arm.state() == before
    station.board.require_mover(newer)
    with pytest.raises(ValueError):
        station.board.require_mover(task)


async def test_interrupted_ticket_accepts_evidence_after_restart(station):
    arm = station.controller
    await arm.engage()
    task = assign_task(station)
    await arm.stop("Tracking error")
    # An existing interrupted record stores the stop reason in the summary.
    db = sqlite3.connect(settings.CONFIG_FILE.with_name("tasks.sqlite3"))
    try:
        ticket = json.loads(db.execute("SELECT record FROM tasks WHERE id=?", (task,)).fetchone()[0])
        ticket.update(status="revoked", summary=ticket.pop("grant_end_reason"), owner=None)
        db.execute("UPDATE tasks SET record=? WHERE id=?", (json.dumps(ticket), task))
        db.commit()
    finally:
        db.close()
    fresh = Station(station.settings, True, 8768)
    try:
        board = fresh.board
        assert board.read(task)["owner"] == "manager"
        board.comment(task, "manipulation", 3, "Motion interrupted")
        await board.close(task, "manager", 4, "Unverified lift", "block")
        result = board.read(task)
        assert result["grant_end_reason"] == "Tracking error" and result["summary"] == "Unverified lift"
        assert not result["grant_match"] and result["steps"] == 0
        assert result["entries"][-1]["state_revision"] is None
    finally:
        await fresh.close()


@pytest.mark.parametrize("fault", [True, False])
async def test_report_cannot_race_a_pending_hold(station, monkeypatch, fault):
    arm = station.controller
    await arm.engage()
    task = arm.grant()
    station.board.open(task, "Test hold")
    pending, finish = asyncio.Event(), asyncio.Event()

    original_hold = arm._hold

    async def hold():
        pending.set()
        await finish.wait()
        return await original_hold()

    monkeypatch.setattr(arm, "_hold", hold)

    async def end_motion():
        if fault:
            with pytest.raises(RuntimeError, match="Tracking error"):
                async with arm._guard():
                    raise RuntimeError("Tracking error")
        else:
            await station.board.close(task, "manager", 1, "Checked", "complete")

    close = asyncio.create_task(end_motion())
    try:
        await asyncio.wait_for(pending.wait(), 1)
        with pytest.raises(ValueError, match="closure in progress"):
            station.board.comment(task, "manipulation", 1, "Late report")
    finally:
        finish.set()
        await close
    station.board.comment(task, "manipulation", 2, "Late report")
    ticket = station.board.read(task)
    assert ticket["status"] == ("review" if fault else "completed")
    assert ticket["grant_end_reason"] == ("Tracking error" if fault else "")


async def test_board_survives_eviction_and_restart_without_restoring_grant(station, mcp_client):
    station.settings.organization_id = "example"
    await station.controller.engage()
    employee = {"employee_id": "first", "name": "Sam Chen", "title": "General Manager", "role": "Private"}
    station.team = {"manager_id": "first", "employees": [employee]}
    task = assign_task(station)
    employee["name"] = "New manager"
    secret = robot_token(station.settings.robot_key, "manager")
    async with mcp_client(station) as client:
        result = await client.call(
            "task_board", task_id=task, action="comment", version=2, note="Report " + secret
        )
        assert "participants" not in result
        assert (await client.get("/api/tasks")).status_code == 404
    station.events.clear()
    details = station.board.read(task)
    assert secret not in str(details) and "[private]" in details["entries"][-1]["note"]
    assert secret.encode() not in settings.CONFIG_FILE.with_name("tasks.sqlite3").read_bytes()
    fresh = Station(station.settings, True, 8768)
    try:
        origin = "http://127.0.0.1:8767"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=dashboard_app(fresh, 8767)), base_url=origin
        ) as dashboard:
            # Simulate a crash, with an open record but no corresponding controller authority
            historical = (await dashboard.get("/api/tasks")).json()
            assert historical[0]["status"] == "review" and historical[0]["owner"] == "manager"
            assert historical[0]["task_id"] == task and "entries" not in historical[0]
            assert historical[0]["participants"] == {
                "manager": {"name": "Sam Chen", "title": "General Manager"}
            }
            assert not historical[0]["grant_match"]
            await station.close()
            query = {"id": task}
            saved = (await dashboard.get("/api/task", params=query)).json()
            assert saved["grant_end_reason"] == "Server shutdown" and saved["entries"][-1]["role"] == "system"
            assert not fresh.controller.team_task_id
            fresh.organization_disconnected = True
            assert (await dashboard.get("/api/tasks")).json() == []
            assert (await dashboard.get("/api/task", params=query)).status_code == 400
            fresh.organization_disconnected = False
            fresh.settings.organization_id = "different-team"
            assert (await dashboard.get("/api/tasks")).json() == []
            assert (await dashboard.get("/api/task", params=query)).status_code == 400
            with pytest.raises(ValueError, match="Unknown task"):
                fresh.board.read(task)
    finally:
        await fresh.close()


async def test_unconfirmed_hold_never_records_completion(station, monkeypatch):
    arm = station.controller
    await arm.engage()
    task = arm.grant()
    station.board.open(task, "Verify the pose")
    with monkeypatch.context() as m:
        m.setattr(arm, "_hold", AsyncMock(side_effect=RuntimeError("Hold failed")))
        with pytest.raises(RuntimeError, match="Hold failed"):
            await station.board.close(task, "manager", 1, "Verified pose", "complete")
    ticket = station.board.read(task)
    assert ticket["status"] == "review" and not ticket["grant_match"]
    assert "interrupted" in ticket["grant_end_reason"]
    assert "completed" not in arm.last_grant_end["reason"]
    events = await station.history.read(station.history.events, station.history_team, task, None)
    assert events[0]["action"] == "Motor fault" and events[0]["details"]["error"] == "Hold failed"
    assert all(event["action"] != "Stopped" for event in events)
    assert ticket["hold_verified"] is False
    with pytest.raises(ValueError, match="Hold unconfirmed"):
        await station.board.close(task, "manager", ticket["version"], "Second attempt", "complete")

    fresh = Station(station.settings, True, 8768)
    try:
        await fresh.controller.engage()
        newer = assign_task(fresh)
        assert fresh.board.read(task)["hold_verified"] is False
        with pytest.raises(ValueError, match="Hold unconfirmed"):
            await fresh.board.close(task, "manager", ticket["version"], "Later attempt", "complete")
        await fresh.board.close(task, "manager", ticket["version"], "Hold failed", "block")
        assert fresh.board.read(task)["status"] == "blocked"
        assert fresh.controller.team_task_id == newer
    finally:
        await fresh.close()


async def test_poll_fault_while_closure_waits_for_bus_keeps_ticket_in_review(station):
    arm = station.controller
    await arm.engage()
    task = arm.grant()
    station.board.open(task, "Check the final pose")
    # The polling read owns the bus when the manager requests closure
    async with arm._lock:
        with pytest.raises(RuntimeError, match="poll failed"):
            async with arm._guard():
                close = asyncio.create_task(station.board.close(task, "manager", 1, "Measured", "complete"))
                await asyncio.sleep(0)
                assert arm.transitioning and not arm.team_task_id
                raise ConnectionError("poll failed")
    with pytest.raises(RuntimeError, match="Hold unconfirmed"):
        await close
    ticket = station.board.read(task)
    assert ticket["status"] == "review" and ticket["hold_verified"] is False
    assert station.events[0]["details"]["hold"]["verified"] is False


@pytest.mark.parametrize("symlink", [False, True])
async def test_storage_failure_after_motion_preserves_receipt_and_stops(
    station, mcp_client, monkeypatch, symlink
):
    await station.controller.engage()
    task = assign_task(station)
    async with mcp_client(station) as client:
        preview = await client.call(
            "preview_joint_move",
            task_id=task,
            joint="shoulder_pan",
            target=2,
            state_revision=station.controller.state()["state_revision"],
        )
        receipt = dict(task_id=task, move_id=preview["move_id"])
        with monkeypatch.context() as m:
            # A directory in place of the database is unwritable even for privileged test runners
            bad = settings.CONFIG_FILE.parent / "read-only"
            bad.mkdir()
            path = bad / "tasks.sqlite3"
            if symlink:
                try:
                    path.symlink_to(settings.CONFIG_FILE.with_name("tasks.sqlite3"))
                except OSError:
                    pytest.skip("This system cannot create symbolic links")
            else:
                path.mkdir()
            m.setattr(settings, "CONFIG_FILE", bad / ".config")
            moved = await client.call("move_joint", **receipt)
        assert moved["target_reached"] and not station.controller.team_task_id
        assert (await client.call("get_joint_group", **receipt))["status"] == "settled"
        assert (await client.call("task_board", task_id=task))["status"] == "review"
        assert any(e["action"] == "Task record" and e["outcome"] == "error" for e in station.events)
