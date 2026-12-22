import asyncio
import math
import sys
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio

import controller
import gripper
import settings
from controller import JOINTS, Controller
from move_plans import MovePlans

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def robot():
    instance = Controller(True, Mock())
    yield instance
    await instance.close()


def revision(arm):
    return arm.state()["state_revision"]


async def move(arm, joint="elbow_flex", target=2.0, task_id=None, contact_mode="avoid"):
    return await arm.move(
        joint, target, revision(arm), task_id, contact_mode, start_encoders=arm.group_pose()
    )


async def test_simulated_six_joint_lifecycle(robot):
    assert robot.state()["mode"] == "disconnected"
    assert not robot.state()["connected"]
    with pytest.raises(RuntimeError, match="engage"):
        await move(robot)
    await robot.engage()
    for joint in JOINTS:
        before = robot.state()["joints"]
        target = 52 if joint == "gripper" else 2
        result = await move(robot, joint, target)
        assert result["position"] == pytest.approx(target, abs=0.1)
        after = robot.state()["joints"]
        assert after[joint]["encoder"] != before[joint]["encoder"]
        robot.log.assert_called_with(
            "manual",
            "Move joint",
            "success",
            {
                **result,
                "simulated": True,
                "commanded": True,
                "start_encoder": before[joint]["encoder"],
                "target_encoder": after[joint]["encoder"],
                "encoder": after[joint]["encoder"],
            },
        )
        assert all(after[name] == before[name] for name in JOINTS if name != joint)
    with pytest.raises(RuntimeError, match="release"):
        await robot.disconnect()
    await robot.release()
    await robot.disconnect()
    assert not robot.state()["connected"]
    await robot.connect("", "so101")
    assert robot.state()["mode"] == "disconnected"


async def test_reject_invalid_inputs_without_consuming_revision(robot):
    await robot.engage()
    initial = revision(robot)
    for joint, target in [
        ("shoulder", 0),
        ("shoulder_pan", 999),
        ("gripper", -1),
        ("gripper", 101),
        ("gripper", True),
        ("wrist_flex", float("nan")),
        ("wrist_roll", float("inf")),
    ]:
        with pytest.raises(ValueError):
            await move(robot, joint, target)
    assert revision(robot) == initial
    assert robot.state()["mode"] == "manual"


async def test_authorization_is_exclusive_and_single_revision(robot):
    with pytest.raises(RuntimeError):
        robot.grant()
    await robot.engage()
    task = robot.grant()
    assert task.startswith("task_") and task not in str(robot.state())
    assert robot.state()["mode"] == "ai" and robot.motion_active
    with pytest.raises(RuntimeError):
        robot.grant()
    for wrong in (None, "wrong"):
        with pytest.raises(RuntimeError, match="authorization"):
            await move(robot, task_id=wrong)
    start = revision(robot)
    await move(robot, task_id=task)
    with pytest.raises(RuntimeError, match="stale"):
        await robot.move("elbow_flex", 3, start, task)
    await robot.stop("manual takeover")
    assert robot.state()["mode"] == "manual"
    with pytest.raises(RuntimeError):
        await move(robot, task_id=task)
    await move(robot, target=3)


async def test_inspector_grant_checks_revision_and_ends_on_exit(robot, motion_clock):
    await robot.engage()
    with pytest.raises(RuntimeError, match="stale"), robot.inspector_grant(revision(robot) - 1):
        pytest.fail("stale request received an inspector grant")
    assert not robot.motion_active
    with robot.inspector_grant(revision(robot)) as (task, current):
        assert robot.inspector_task_id == task
        await robot.move("elbow_flex", 2, current, task)
    assert robot.inspector_task_id is None
    assert not robot.motion_active and robot.state()["mode"] == "manual"
    assert robot.last_grant_end == {"task_id": task, "reason": "Inspector move ended"}
    with (
        pytest.raises(ValueError, match="No movement commanded"),
        robot.inspector_grant(revision(robot)) as (task, current),
    ):
        await robot.move("elbow_flex", 2, current, task)
    assert robot.inspector_task_id is None
    assert not robot.motion_active
    with robot.inspector_grant(revision(robot)) as (task, _):
        await robot.stop("operator stop")
        new_task = robot.grant()
    assert robot.active_task_id == new_task != task


async def test_team_grant_survives_long_handoffs_until_revoked(robot, motion_clock, monkeypatch):
    await robot.engage()
    task = robot.grant()
    await move(robot, task_id=task)
    now = motion_clock.monotonic
    monkeypatch.setattr(motion_clock, "monotonic", lambda: now() + 3600)
    await move(robot, "shoulder_pan", 5, task)
    assert robot.team_task_id == task and robot.last_grant_end is None
    assert "remaining_seconds" not in robot.state()
    await robot.stop("operator revoked")
    assert robot.team_task_id is None
    assert robot.last_grant_end == {"task_id": task, "reason": "operator revoked"}
    new_task = robot.grant()
    with pytest.raises(RuntimeError, match="authorization"):
        await move(robot, "shoulder_pan", 10, task)
    assert robot.team_task_id == new_task and robot.last_grant_end is None


async def test_revoke_while_moving_stops_and_preserves_hold(robot):
    await robot.engage()
    task = robot.grant()
    moving = asyncio.create_task(move(robot, target=40, task_id=task))
    await asyncio.sleep(0.09)
    with pytest.raises(RuntimeError, match="in progress"):
        await move(robot, task_id=task)
    with pytest.raises(RuntimeError, match="in progress"):
        await robot.preview_joint_move("wrist_flex", 0, revision(robot))
    await robot.stop("control revoked")
    with pytest.raises(RuntimeError, match="interrupted"):
        await asyncio.wait_for(moving, 0.5)
    current = robot.state()
    partial = current["joints"]["elbow_flex"]
    assert 0 < partial["position"] < 40
    assert partial["position"] == partial["target"]
    assert current["mode"] == "manual" and robot.active_task_id is None
    assert robot.last_grant_end == {"task_id": task, "reason": "control revoked"}


@pytest.mark.parametrize("stale", [False, True, None])
async def test_stop_evidence_uses_existing_readback_and_marks_missing_readings(hardware, monkeypatch, stale):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    task = arm.grant()
    hold = arm._hold

    async def finish_hold():
        settled = await hold()
        if stale is None:
            arm.last_read = None
        elif stale:
            arm.last_read -= controller.MAX_READING_AGE + 1
        return settled

    monkeypatch.setattr(arm, "_hold", finish_hold)
    before = bus.calls.copy()
    await arm.stop("control revoked")
    assert bus.calls == before + [bus.raw]
    details = arm.log.call_args.args[3]
    assert details["task_id"] == task and not details["hold"]["simulated"]
    assert details["hold"]["readings_stale"] is stale
    assert details["hold"]["verified"] is (stale is False)


@pytest.mark.parametrize("feedback", ["settles", "speed", "drift", "gap"])
async def test_stop_waits_for_all_six_joints_and_preserves_the_observed_hold(
    hardware, monkeypatch, motion_clock, feedback
):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    task = arm.grant()
    read, clock = bus.sync_read, motion_clock.monotonic
    samples = []
    bus.calls.clear()

    def monitor(register, **kwargs):
        values = read(register, **kwargs)
        if register == "Present_Speed":
            assert not arm.active_task_id and bus.calls == [bus.raw]
            samples.append(clock())
            if feedback == "speed" or len(samples) == 1:
                values["wrist_roll"] = 100
            if feedback == "gap":
                motion_clock.monotonic = lambda: clock() + 0.3
        if register == "Present_Position" and bus.calls:
            if feedback == "drift":
                values["gripper"] += len(samples) % 2
            elif feedback == "settles" and len(samples) >= 4:
                values["shoulder_lift"] += 1
        return values

    with monkeypatch.context() as scoped:
        scoped.setattr(bus, "sync_read", monitor)
        result = await arm.stop("Operator stop")
    details = arm.log.call_args.args[3]
    assert details["task_id"] == task and details["hold"] == result
    assert bus.calls == [bus.raw] and not arm.active_task_id
    assert clock() <= controller.TRACKING_TIMEOUT + controller.STEP_SECONDS
    if feedback == "settles":
        assert samples[-1] - samples[3] >= controller.SETTLE_SECONDS
        assert result["verified"] and not result["moving"] and result["fault"] is None
    else:
        assert not result["verified"] and result["moving"] and result["fault"]
        with pytest.raises(RuntimeError, match="fault"):
            arm.grant()
    await arm.release()
    await arm._sample(diagnostics=True)
    assert result["engaged"] and result["verified"] is (feedback == "settles")


async def test_failed_revoke_hold_locks_motion_and_reports_the_task(hardware):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    task = arm.grant()
    bus.status = 4
    with pytest.raises(RuntimeError, match="servo status"):
        await arm.stop("control revoked")
    state = arm.state()
    assert state["mode"] == "fault" and not arm.active_task_id
    assert arm.last_grant_end == {"task_id": task, "reason": "control revoked"}
    arm.log.assert_any_call("robot", "Motor fault", "error", {"task_id": task, "error": state["fault"]})
    await arm.release()


async def test_cancelled_request_revokes_task(robot):
    await robot.engage()
    task = robot.grant()
    moving = asyncio.create_task(move(robot, target=40, task_id=task))
    await asyncio.sleep(0.06)
    moving.cancel()
    with pytest.raises(asyncio.CancelledError):
        await moving
    assert robot.state()["mode"] == "manual"
    assert not robot.state()["moving"]


@pytest.mark.parametrize(("wrong_way", "error"), [(True, "window"), (False, "timed out")])
async def test_bad_encoder_response_latches_fault(robot, monkeypatch, wrong_way, error):
    # Exercise the overall deadline independently of the shorter no-progress timer
    monkeypatch.setattr(controller, "TRACKING_TIMEOUT", 5)
    await robot.engage()
    task = robot.grant()
    normal = robot._write

    async def bad_reading(values):
        if wrong_way:
            await normal({"elbow_flex": 1970})

    monkeypatch.setattr(robot, "_write", bad_reading)
    with pytest.raises(RuntimeError, match=error):
        await move(robot, target=1, task_id=task)
    assert robot.state()["mode"] == "fault"
    assert robot.active_task_id is None
    with pytest.raises(RuntimeError, match="fault"):
        robot.grant()
    await robot.release()


@pytest_asyncio.fixture
async def hardware(bus):
    arm = Controller(False, Mock())
    yield arm, bus
    await arm.close()


async def test_landmark_comparison_retains_orientation_and_all_sampled_gaps(robot):
    target = {"joint": "elbow_flex", "target": -6}
    baseline = await robot.preview_joint_move(**target, state_revision=revision(robot))
    projection = await robot.preview_joint_move(
        **target, state_revision=revision(robot), compare=[[target]], compare_landmark="both_tips"
    )
    (step,) = projection["comparisons"][0]
    assert projection | {"comparisons": []} == baseline
    assert step["gripper_orientation"] == baseline["predicted_gripper_orientation"]
    assert "elevation_deg" not in step and "gripper_position_mm" not in step
    assert set(step["tip_displacements_mm"]) == {"fixed_tip", "moving_tip"}
    assert step["tip_displacements_mm"] == baseline["tip_displacements_mm"]
    assert step["max_link_displacement_mm"] == baseline["max_link_displacement_mm"]
    if baseline["model_link_gaps"] is None:
        assert step["model_link_gaps"] is None
    else:
        assert step["model_link_gaps"] == [
            {key: value for key, value in gap.items() if key != "trend"}
            for gap in baseline["model_link_gaps"]
        ]


async def test_preview_requires_current_readings_but_never_issues_hardware_commands(hardware):
    arm, bus = hardware
    assert arm.gripper_pose is None
    with pytest.raises(RuntimeError, match="connect"):
        await arm.preview_joint_move("gripper", 0, revision(arm))
    await arm.connect("mock", "so101")
    before = arm.state()
    for joint, info in before["joints"].items():
        for bound in ("min", "max"):
            result = await arm.preview_joint_move(joint, info[bound], revision(arm))
            assert result["within_joint_limits"] and not result["collision_checked"]
            assert (result["gripper_position_mm"], result["gripper_orientation"]) == arm.gripper_pose
            assert result["predicted_gripper_position_mm"]
            assert result["predicted_gripper_orientation"]
            assert 0 <= result["predicted_approach_change_deg"] <= 180
            assert 0 <= result["predicted_jaw_opening_change_deg"] <= 180
            assert not result["simulated"]
            if joint == "gripper":
                tips = result["tip_displacements_mm"]
                assert not any(tips["fixed_tip"].values())
                assert any(tips["moving_tip"].values())
    denied = await arm.preview_joint_move("gripper", 25, revision(arm), contact_mode="detect")
    assert denied["rejection_reason"] == arm.state()["gripper_contact"]["reason"]
    assert not denied["motion_warning"]
    assert MovePlans(arm).review(denied, None, inspector=True)["move_id"] is None
    outside = await arm.preview_joint_move("elbow_flex", 200, revision(arm))
    assert outside["tip_displacements_mm"] is None and outside["rejection_reason"]
    arm.last_read -= 2
    assert arm.readings_stale and arm.gripper_pose is None
    with pytest.raises(RuntimeError, match="fresh"):
        await arm.preview_joint_move("shoulder_pan", 2, revision(arm))
    assert arm.state() == before
    assert bus.calls == ["connect"]


@pytest.mark.parametrize(
    "issue", ["reversed", "neighbor", "speed", "crossed", "missing", "partial", "invalid", "slow"]
)
async def test_single_move_requires_reviewed_stationary_pose_before_write(hardware, motion_clock, issue):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    task = arm.grant()
    joint = "elbow_flex"
    target = arm._position(joint, 2001 if issue == "crossed" else 2012)
    preview = await arm.preview_joint_move(joint, target, revision(arm))
    start = preview["start_encoders"]
    assert start == bus.raw
    read = bus.sync_read
    if issue in ("speed", "slow"):
        clock = motion_clock.monotonic

        def busy(register, **kwargs):
            values = read(register, **kwargs)
            if register == "Present_Speed" and issue == "speed":
                values["wrist_roll"] = 7
            if register == "Present_Position" and issue == "slow":
                motion_clock.monotonic = lambda: clock() + 0.3
            return values

        bus.sync_read = busy
    elif issue == "neighbor":
        bus.raw["shoulder_pan"] += 3
    elif issue in ("reversed", "crossed"):
        bus.raw[joint] = 2020 if issue == "reversed" else 2002
    elif issue == "partial":
        del start["wrist_roll"]
    elif issue == "invalid":
        start[joint] = 2000.5
    else:
        start = None
    before = bus.calls.copy()
    with pytest.raises(ValueError, match="No movement commanded"):
        await arm.move(joint, target, preview["state_revision"], task, start_encoders=start)
    assert bus.calls == before and arm.active_task_id == task and not arm.state()["fault"]
    if issue in ("missing", "partial", "invalid"):
        assert revision(arm) == preview["state_revision"]
    else:
        with pytest.raises(RuntimeError, match="stale"):
            await arm.move(joint, target, preview["state_revision"], task, start_encoders=start)
    bus.sync_read = read
    await arm._sample(diagnostics=True)
    fresh = await arm.preview_joint_move(joint, 4, revision(arm))
    bus.raw[joint] += 2
    result = await arm.move(joint, 4, revision(arm), task, start_encoders=fresh["start_encoders"])
    assert result["start_encoder"] == fresh["start_encoders"][joint] + 2


async def test_incomplete_servo_profile_cannot_tune(hardware, monkeypatch):
    arm, bus = hardware
    read = bus.sync_read

    def incomplete(register, **kwargs):
        values = read(register, **kwargs)
        if register == "CW_Dead_Zone":
            del values["elbow_flex"]
        return values

    monkeypatch.setattr(bus, "sync_read", incomplete)
    await arm.connect("mock", "so101")
    assert not arm.motor_tuning
    await arm.disconnect()
    with pytest.raises(ValueError, match="incomplete"):
        await arm.motor_settings("mock", "so101", revision(arm))
    assert bus.calls == ["connect", "disconnect"] * 2


@pytest.mark.parametrize("supported", [True, False])
async def test_connect_reports_existing_servo_settings_without_writes(hardware, monkeypatch, supported):
    arm, bus = hardware
    read = bus.sync_read

    def settings(register, **kwargs):
        if register == "CW_Dead_Zone" and not supported:
            raise RuntimeError("register unavailable")
        values = read(register, **kwargs)
        if register == "P_Coefficient":
            values["elbow_flex"] = 17
        return values

    monkeypatch.setattr(bus, "sync_read", settings)
    await arm.connect("mock", "so101")
    assert arm.state()["mode"] == "disconnected" and bus.calls == ["connect"]
    details = arm.log.call_args.args[3]
    if supported:
        assert details["servo_settings"]["P_Coefficient"]["elbow_flex"] == 17
        assert details["servo_settings"]["CCW_Dead_Zone"]["gripper"] == 0
    else:
        assert details["servo_settings_error"] == "register unavailable"
        with pytest.raises(RuntimeError):
            await arm.motor_settings("mock", "so101", revision(arm))
        assert bus.calls == ["connect"]


async def tune(arm, joint, p, previous=16, port="mock"):
    return await arm.motor_settings(
        port, "so101", revision(arm), {"joint": joint, "previous_p": previous, "p": p}
    )


async def test_tune_one_motor_and_restore_original_after_restart(hardware):
    arm, bus = hardware
    joint = "elbow_flex"
    bus.p[joint] = 37
    initial = revision(arm)
    assert (await arm.motor_settings("mock", "so101", initial))[joint]["original_p"] == 37
    await tune(arm, joint, 37, previous=37)
    assert bus.calls == ["connect", "disconnect"] * 2
    values = await tune(arm, joint, 32, previous=37)
    assert revision(arm) > initial
    assert bus.calls[-4:] == ["connect", ("unlock", joint), ("P_Coefficient", joint, 32), "disconnect"]
    assert values[joint] == {"p": 32, "i": 0, "d": 32, "original_p": 37}
    await tune(arm, joint, 24, previous=32)
    bus.calibration[joint].homing_offset = 10
    assert (await arm.motor_settings("mock", "so101", revision(arm)))[joint]["original_p"] == 24
    del bus.calibration[joint].homing_offset
    restarted = Controller(False, Mock())
    try:
        row = (await restarted.motor_settings("another-port", "so101", revision(restarted)))[joint]
        assert row["p"] == 24 and row["original_p"] == 37
        restored = await tune(restarted, joint, row["original_p"], previous=24, port="another-port")
        assert restored[joint]["p"] == 37
        assert bus.p == {**dict.fromkeys(JOINTS, 16), joint: 37}
        assert not bus.torque and restarted.state()["mode"] == "disconnected"
    finally:
        await restarted.close()


async def test_motor_tuning_rejects_invalid_stale_or_powered_edits(hardware):
    arm, bus = hardware
    for value in [0, 33, True, 16.5, "24", None]:
        with pytest.raises(ValueError):
            await tune(arm, "elbow_flex", value)
    with pytest.raises(ValueError):
        await tune(arm, "unknown", 24)
    with pytest.raises(RuntimeError, match="stale"):
        await arm.motor_settings("mock", "so101", revision(arm) - 1)
    assert bus.calls == ["connect", "disconnect"] * 7
    await arm.connect("mock", "so101")
    with pytest.raises(RuntimeError, match="Disconnect"):
        await tune(arm, "elbow_flex", 24)
    await arm.engage()
    before = bus.calls.copy()
    with pytest.raises(RuntimeError, match="Disconnect"):
        await tune(arm, "elbow_flex", 24)
    assert bus.calls == before and bus.torque


async def test_motor_tuning_blocks_concurrent_engagement_and_finishes_on_cancellation(hardware, monkeypatch):
    arm, bus = hardware
    written, resume = asyncio.Event(), asyncio.Event()
    read = arm._read_raw

    async def pause_readback(register):
        if register == "P_Coefficient" and bus.p["wrist_roll"] == 20:
            written.set()
            await resume.wait()
        return await read(register)

    monkeypatch.setattr(arm, "_read_raw", pause_readback)
    edit = asyncio.create_task(tune(arm, "wrist_roll", 20))
    try:
        await asyncio.wait_for(written.wait(), 1)
        with pytest.raises(RuntimeError):
            await arm.engage()
        with pytest.raises(RuntimeError):
            await tune(arm, "wrist_roll", 24)
        edit.cancel()
    finally:
        resume.set()
    with pytest.raises(asyncio.CancelledError):
        await edit
    assert bus.p["wrist_roll"] == 20 and bus.calls[-1] == "disconnect"
    assert not bus.torque and not arm.transitioning


async def test_motor_tuning_cannot_write_without_saving_original(hardware, monkeypatch):
    arm, bus = hardware
    monkeypatch.setattr(settings, "_update_file", Mock(side_effect=OSError("disk full")))
    with pytest.raises(RuntimeError, match="save"):
        await tune(arm, "elbow_flex", 24)
    assert bus.calls == ["connect", "disconnect"]


async def test_motor_tuning_rechecks_p_before_saving_or_writing(hardware):
    arm, bus = hardware
    bus.p["elbow_flex"] = 18
    with pytest.raises(ValueError, match="P changed"):
        await tune(arm, "elbow_flex", 24)
    assert bus.calls == ["connect", "disconnect"]
    assert (await arm.motor_settings("mock", "so101", revision(arm)))["elbow_flex"]["original_p"] == 18


@pytest.mark.parametrize("failure", ["torque", "write", "readback"])
async def test_motor_tuning_checks_torque_and_verifies_once_without_retry(hardware, monkeypatch, failure):
    arm, bus = hardware
    write = Mock(side_effect=ConnectionError("lost reply") if failure == "write" else None)
    monkeypatch.setattr(bus, "write", write)
    bus.torque = failure == "torque"
    with pytest.raises((RuntimeError, ConnectionError)):
        await tune(arm, "elbow_flex", 24)
    assert arm.state()["mode"] == "disconnected" and bus.calls[-1] == "disconnect"
    with pytest.raises(RuntimeError):
        await arm.engage()
    assert write.call_count == (0 if failure == "torque" else 1)
    assert bus.torque == (failure == "torque")
    if failure != "torque":
        assert "elbow_flex" not in arm.motor_tuning


async def test_observe_then_seed_before_engaging_and_shutdown_releases(hardware):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    assert bus.calls == ["connect"]
    gripper = arm.state()["joints"]["gripper"]
    assert gripper["voltage"] == 12.1
    assert all(gripper[key] == 0 for key in ("speed", "current", "load", "temperature"))
    await arm.engage()
    assert bus.calls[1:3] == [dict.fromkeys(JOINTS, 2000), "engage"]
    await move(arm, "gripper", 52)
    assert bus.raw["gripper"] == 2040
    await arm.close()
    assert bus.calls[-3:] == [bus.raw, "release", "disconnect"]
    assert not bus.torque and not arm.state()["connected"]
    with pytest.raises(RuntimeError, match="shutting down"):
        await arm.connect("mock", "so101")
    await arm.close()
    assert bus.calls.count("connect") == bus.calls.count("release") == bus.calls.count("disconnect") == 1


async def test_simulation_needs_no_lerobot_and_real_connection_explains_hardware_setup(monkeypatch):
    monkeypatch.setitem(sys.modules, "lerobot.robots.so_follower", None)
    simulated = Controller(True, Mock())
    await simulated.engage()
    await simulated.close()
    arm = Controller(False, Mock())
    with pytest.raises(RuntimeError, match="pip install -r examples/robot_arm_ops_team/requirements.txt"):
        await arm.connect("mock", "so101")
    await arm.close()


async def test_existing_torque_requires_explicit_release_before_reconnect(hardware):
    arm, bus = hardware
    bus.torque = True
    with pytest.raises(RuntimeError, match="already powered"):
        await arm.connect("mock", "so101")
    assert arm.state()["mode"] == "fault" and arm.state()["joints"]["gripper"]["torque"]
    with pytest.raises(RuntimeError, match="fault"):
        await arm.engage()
    with pytest.raises(RuntimeError, match="release"):
        await arm.disconnect()
    assert bus.calls == ["connect"]
    await arm.release()
    await arm.disconnect()
    await arm.connect("mock", "so101")
    await arm.close()
    assert bus.calls == ["connect", "release", "disconnect", "connect", "disconnect"]


async def test_shutdown_leaves_observed_torque_untouched(hardware, caplog):
    arm, bus = hardware
    bus.torque = True
    with pytest.raises(RuntimeError, match="already powered"):
        await arm.connect("mock", "so101")
    await arm.close()
    assert "may still be powered" in caplog.text
    assert bus.calls == ["connect", "disconnect"]


@pytest.mark.parametrize("failure", ["hold", "release", "readback", "incomplete"])
async def test_shutdown_disconnects_after_motor_faults(hardware, monkeypatch, caplog, failure):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    if failure == "hold":
        bus.status = 4
    elif failure == "release":
        monkeypatch.setattr(bus, "disable_torque", Mock(side_effect=ConnectionError("lost serial link")))
    elif failure == "readback":
        monkeypatch.setattr(bus, "disable_torque", Mock())
    else:
        read = bus.sync_read

        def incomplete(register, **kwargs):
            if register == "Torque_Enable" and not bus.torque:
                return {}
            return read(register, **kwargs)

        monkeypatch.setattr(bus, "sync_read", incomplete)
    await arm.close()
    assert bus.calls[-1] == "disconnect"
    if failure == "hold":
        assert "Hold unconfirmed" in caplog.text and not bus.torque
    else:
        assert "Motor release unconfirmed" in caplog.text
        assert bus.torque == (failure != "incomplete")


async def test_shutdown_interrupts_authorized_travel_before_release(hardware):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    task = arm.grant()
    moving = asyncio.create_task(move(arm, target=40, task_id=task))
    async with asyncio.timeout(1):
        while not arm.moving_joints:
            await asyncio.sleep(0.002)
    await arm.close()
    with pytest.raises(RuntimeError, match="interrupted"):
        await moving
    assert arm.active_task_id is None
    assert bus.calls[-3:] == [bus.raw, "release", "disconnect"]
    assert not bus.torque
    (stop,) = [call.args[3] for call in arm.log.call_args_list if call.args[1] == "Stopped"]
    assert stop["task_id"] == task and stop["hold"]["verified"] and stop["hold"]["engaged"]


async def test_shutdown_does_not_attribute_a_new_hold_to_an_ended_grant(robot):
    await robot.engage()
    task = robot.grant()
    hold = await robot.stop("operator")
    await robot.close()
    stops = [call.args[3] for call in robot.log.call_args_list if call.args[1] == "Stopped"]
    assert [item for item in stops if item.get("task_id") == task] == [
        {"task_id": task, "reason": "operator", "hold": hold}
    ]


async def test_engage_and_hold_allow_one_goal_read_retry_without_repeating_commands(hardware, monkeypatch):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    read = Mock(wraps=bus.sync_read)
    monkeypatch.setattr(bus, "sync_read", read)
    await arm.engage()
    await arm.stop("operator")
    goals = [call.kwargs for call in read.call_args_list if call.args == ("Goal_Position",)]
    assert goals == [{"normalize": False, "num_retry": 1}] * 2
    assert bus.calls == ["connect", bus.raw, "engage", bus.raw]
    assert arm.state()["mode"] == "manual"
    await arm.release()


@pytest.mark.parametrize("failure", ["checksum", "mismatch"])
async def test_unverified_goal_prevents_engagement(hardware, monkeypatch, failure):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    read = bus.sync_read

    def unverified(register, **kwargs):
        values = read(register, **kwargs)
        if register == "Goal_Position":
            if failure == "checksum":
                raise ConnectionError("motor 3: Checksum error")
            values["elbow_flex"] += 1
        return values

    monkeypatch.setattr(bus, "sync_read", unverified)
    reason = "Checksum error" if failure == "checksum" else "could not verify starting positions"
    with pytest.raises(RuntimeError, match=reason):
        await arm.engage()
    assert arm.state()["mode"] == "fault"
    assert bus.calls == ["connect", bus.raw]
    assert not bus.torque
    await arm.release()


async def test_gripper_raw_below_calibration_is_rejected_before_engage(hardware):
    arm, bus = hardware
    bus.raw["gripper"] = 940
    with pytest.raises(RuntimeError, match="gripper: encoder"):
        await arm.connect("mock", "so101")
    assert arm.state()["joints"]["gripper"]["encoder"] == 940
    assert arm.state()["mode"] == "fault"
    assert bus.calls == ["connect"]


async def test_mismatched_calibration_releases_port(hardware):
    arm, bus = hardware
    bus.is_calibrated = False
    with pytest.raises(RuntimeError, match="calibration"):
        await arm.connect("mock", "so101")
    assert bus.calls == ["connect", "disconnect"]
    assert not arm.state()["connected"]


async def test_fault_rejects_motion_and_release_is_explicit(hardware):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    task = arm.grant()
    bus.status = 4
    with pytest.raises(RuntimeError, match="servo status"):
        await move(arm, task_id=task)
    assert arm.state()["mode"] == "fault"
    assert arm.active_task_id is None
    assert arm.gripper_pose is None
    assert arm.last_grant_end == {"task_id": task, "reason": arm.state()["fault"]}
    with pytest.raises(RuntimeError, match="fault"):
        await arm.preview_joint_move("gripper", 50, revision(arm))
    assert bus.torque
    await arm.release()
    assert not bus.torque
    assert arm.last_grant_end["task_id"] == task and "servo status" in arm.last_grant_end["reason"]


async def test_fault_keeps_reading_without_retrying_or_rearming(hardware):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    bus.status = 4
    with pytest.raises(RuntimeError, match="servo status"):
        await move(arm, "shoulder_lift")
    fault = arm.state()["fault"]
    calls = bus.calls.copy()
    bus.raw["shoulder_lift"] += 3
    async with asyncio.timeout(2):
        while arm.state()["joints"]["shoulder_lift"]["encoder"] != 2003:
            await asyncio.sleep(0.01)
    assert bus.calls == calls
    assert arm.state()["fault"] == fault
    await arm.release()
    await arm.disconnect()
    with pytest.raises(RuntimeError, match="servo status"):
        await arm.connect("mock", "so101")
    assert arm.state()["mode"] == "fault"
    assert not bus.torque
    bus.status = 0
    await arm.disconnect()
    await arm.connect("mock", "so101")
    assert arm.state()["mode"] == "disconnected"
    assert arm.state()["joints"]["shoulder_lift"]["encoder"] == 2003
    assert bus.calls[len(calls) :] == ["release", "disconnect", "connect", "disconnect", "connect"]
    with pytest.raises(RuntimeError, match="engage"):
        await move(arm)


async def test_reconnect_checks_calibration_and_leaves_failed_open_disconnected(hardware):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    bus.raw["gripper"] = 999
    with pytest.raises(RuntimeError, match="gripper"):
        await move(arm)
    await arm.release()
    bus.is_calibrated = False
    await arm.disconnect()
    with pytest.raises(RuntimeError, match="calibration"):
        await arm.connect("mock", "so101")
    assert not arm.state()["connected"]
    assert not bus.torque


async def test_passive_joint_drift_during_task_aborts_before_next_move(hardware):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    task = arm.grant()
    bus.raw["shoulder_lift"] += 100
    with pytest.raises(RuntimeError, match="unexpected movement"):
        await move(arm, task_id=task)
    assert bus.raw["elbow_flex"] == 2000
    assert arm.state()["mode"] == "fault"
    assert arm.active_task_id is None


@pytest.mark.parametrize("checking,cancel", [(False, False), (True, False), (False, True)])
async def test_stop_interrupts_a_pending_serial_read_before_goal_write(
    hardware, monkeypatch, motion_clock, checking, cancel
):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    original = arm._sample
    reading = asyncio.Event()
    finish = asyncio.Event()

    async def paused_read(*args, **kwargs):
        reading.set()
        await finish.wait()
        await original(*args, **kwargs)

    monkeypatch.setattr(arm, "_sample", paused_read)
    start = dict(bus.raw)
    action = arm.test_joints("all", revision(arm)) if checking else move(arm, target=22, task_id=arm.grant())
    pending = asyncio.create_task(action)
    await asyncio.wait_for(reading.wait(), 1)
    stop = asyncio.create_task(arm.stop("operator"))
    await asyncio.sleep(0)
    assert arm.active_task_id is None
    if cancel:
        pending.cancel()
    clock = motion_clock.monotonic
    motion_clock.monotonic = lambda: clock() + 0.3
    finish.set()
    await stop
    with pytest.raises(
        asyncio.CancelledError if cancel else RuntimeError, match=None if cancel else "interrupted"
    ):
        await pending
    assert bus.raw == start
    assert bus.calls[3:] == [start]
    if checking:
        assert arm.joint_test["status"] == "stopped"
        assert arm.joint_test["results"] == []


async def test_follower_lifetime_preserves_serial_connection(hardware, monkeypatch):
    arm, bus = hardware

    class Follower:
        def __init__(self, config):
            assert not config.disable_torque_on_disconnect
            self.bus = bus
            self.calibration = {
                name: SimpleNamespace(id=motor.id, range_min=1000, range_max=3000, drive_mode=1)
                for name, motor in bus.motors.items()
            }

        def __del__(self):
            bus.calls.append("destructor")

    monkeypatch.setattr(sys.modules["lerobot.robots.so_follower"], "SO101Follower", Follower)
    await arm.connect("mock", "so101")
    await arm.engage()
    await move(arm, "gripper", 52)
    assert bus.raw["gripper"] == 1960
    assert "destructor" not in bus.calls
    await arm.release()
    await arm.disconnect()
    assert bus.calls[-2:] == ["disconnect", "destructor"]


async def test_state_observed_mid_movement_is_stale_when_settled(robot):
    await robot.engage()
    moving = asyncio.create_task(move(robot))
    await asyncio.sleep(0)
    during = robot.state()
    assert during["moving"] and robot.motion_active
    result = await moving
    assert not robot.motion_active
    assert result["state_revision"] == revision(robot) > during["state_revision"]
    with pytest.raises(RuntimeError, match="stale"):
        await robot.move("gripper", 45, during["state_revision"])


@pytest.mark.parametrize("transition", ["engage", "stop"])
async def test_cancelled_request_finishes_verifying_torque_transition(hardware, monkeypatch, transition):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    if transition == "stop":
        await arm.engage()
        arm.grant()
    written, finish = asyncio.Event(), asyncio.Event()
    original = arm._write

    async def delayed_write(values):
        await original(values)
        written.set()
        await finish.wait()

    monkeypatch.setattr(arm, "_write", delayed_write)
    change = arm.engage() if transition == "engage" else arm.stop("operator")
    pending = asyncio.create_task(change)
    await asyncio.wait_for(written.wait(), 1)
    assert arm.transitioning and not arm.motion_active
    pending.cancel()
    await asyncio.sleep(0)
    with pytest.raises(RuntimeError, match="changing"):
        arm.grant()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert arm.state()["mode"] == "manual"
    assert bus.torque
    assert all(
        joint["torque"] and joint["target"] == joint["position"] for joint in arm.state()["joints"].values()
    )


@pytest.mark.parametrize("alarm", ["torque", "status"])
async def test_servo_trips_between_steps_prevent_next_goal(hardware, monkeypatch, alarm):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    original = bus.sync_write

    def trip(register, values, **kwargs):
        original(register, values, **kwargs)
        if alarm == "torque":
            bus.torque = False
        else:
            bus.status = 4

    monkeypatch.setattr(bus, "sync_write", trip)
    with pytest.raises(RuntimeError, match="torque lost|servo status"):
        await move(arm, target=20, task_id=arm.grant())
    assert arm.state()["mode"] == "fault"
    assert arm.active_task_id is None
    assert len([v for v in bus.calls if isinstance(v, dict) and len(v) == 1]) == 1
    await arm.release()


async def test_hold_verifies_fresh_position_after_goal_is_acknowledged(hardware, monkeypatch):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    arm.grant()
    original = bus.sync_read

    def drift(register, **kwargs):
        result = original(register, **kwargs)
        if register == "Goal_Position":
            bus.raw["shoulder_lift"] += 42
        return result

    monkeypatch.setattr(bus, "sync_read", drift)
    with pytest.raises(RuntimeError, match="unexpected movement"):
        await arm.stop("operator")
    state = arm.state()
    assert state["joints"]["shoulder_lift"]["encoder"] == 2042
    assert state["mode"] == "fault" and arm.active_task_id is None
    await arm.release()


@pytest.fixture
def motion_clock(monkeypatch):
    # Accelerate the controller's steps while preserving scheduling and cancellation
    now = 0
    sleep = asyncio.sleep

    async def advance(seconds):
        nonlocal now
        if seconds == 0.04:
            now += seconds
            await sleep(0)
        else:
            await sleep(seconds)

    monkeypatch.setattr(controller, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(asyncio, "sleep", advance)
    return controller.time


async def test_simultaneous_preview_measures_intermediate_sweep_without_claiming_clearance(
    robot, motion_clock, monkeypatch
):
    await robot.engage()
    task = robot.grant()
    targets = {"shoulder_lift": 15, "elbow_flex": 13, "wrist_flex": -55}
    before = robot.state()
    steps = [{"joint": name, "target": value} for name, value in targets.items()]
    sequential = await robot.preview_joint_move("wrist_flex", -55, revision(robot), compare=[steps])
    group = await robot.preview_joint_group(targets, revision(robot))
    assert robot.state() == before
    assert group["simultaneous"] and group["simulated"]
    assert group["scene_geometry"] == "unknown" and not group["collision_checked"]
    assert group["predicted_gripper_position_mm"] == sequential["comparisons"][0][-1]["gripper_position_mm"]
    assert group["predicted_gripper_orientation"] == sequential["comparisons"][0][-1]["gripper_orientation"]
    # Counter-rotation brings one tip back near its start while the elbow sweeps much farther
    assert group["max_link_displacement_mm"]["elbow_flex"] > 80
    assert "shoulder_pan" not in group["max_link_displacement_mm"]
    assert 9 < group["max_tip_displacement_mm"]["fixed_tip"] < 10
    assert group["max_tip_displacement_mm"]["moving_tip"] > 35
    frames = [controller.estimate_arm_landmarks_mm(before["joints"])]
    write = robot._write

    async def sample(command):
        await write(command)
        frames.append(controller.estimate_arm_landmarks_mm(robot.state()["joints"]))

    monkeypatch.setattr(robot, "_write", sample)
    await robot.move_joint_group(targets, revision(robot), task)
    assert frames[-1] == group["predicted_arm_landmarks_mm"]
    for tip in ("fixed_tip", "moving_tip"):
        assert group["tip_displacements_mm"][tip] == {
            axis: frames[-1][tip][axis] - frames[0][tip][axis] for axis in "xyz"
        }
    tips = [tuple(frame["fixed_tip"].values()) for frame in frames]
    assert math.dist(tips[0], tips[-1]) <= 2
    # A 2 mm virtual obstacle intersects the sampled path even though both endpoints miss it
    distances = [math.dist((407, 0, 228), tip) for tip in tips]
    assert min(distances) <= 2 < min(distances[0], distances[-1])


async def test_group_uses_one_clock_for_unequal_axes_and_a_common_finish(robot, motion_clock, monkeypatch):
    await robot.engage()
    task = robot.grant()
    targets = {"shoulder_pan": -9, "elbow_flex": 4, "gripper": 58}
    start = robot.state()
    frames = []
    write = robot._write

    async def sample(command):
        assert set(robot.moving_joints) == set(command) == set(targets)
        frames.append((motion_clock.monotonic(), command))
        await write(command)

    monkeypatch.setattr(robot, "_write", sample)
    preview = await robot.preview_joint_group(targets, revision(robot))
    movement = await robot.move_joint_group(targets, revision(robot), task)
    assert movement["state_revision"] == revision(robot) == start["state_revision"] + 2
    assert movement["simulated"] and robot.team_task_id == task
    assert not robot.moving_joints and not robot.state()["moving"]
    assert len(frames) * 0.04 == pytest.approx(preview["duration_seconds"])
    assert [at for at, _ in frames] == pytest.approx([i * 0.04 for i in range(len(frames))])
    for name, target in targets.items():
        row = movement["results"][name]
        assert row["target_reached"] and row["position"] == pytest.approx(target, abs=0.1)
        assert row["start_encoder"] == start["joints"][name]["encoder"]
        assert row["encoder"] == row["target_encoder"] == frames[-1][1][name]
        assert row["error_counts"] == row["tolerance_counts"] == 0
        assert preview["precision"][name] == {
            "travel_counts": abs(row["target_encoder"] - row["start_encoder"]),
            "tolerance_counts": 0,
            "motion_warning": None,
        }
        counts = [row["start_encoder"], *(frame[name] for _, frame in frames)]
        assert counts[0] != counts[1] and counts[-2] != counts[-1]
        assert all(abs(a - b) <= (12 if name == "gripper" else 6) for a, b in pairwise(counts))
    assert robot.state()["joints"]["shoulder_lift"] == start["joints"]["shoulder_lift"]


async def test_group_rejects_invalid_parameters_before_any_axis_moves(robot, monkeypatch):
    await robot.engage()
    task = robot.grant()
    current = revision(robot)
    write = AsyncMock()
    monkeypatch.setattr(robot, "_write", write)
    targets = {"elbow_flex": 8, "wrist_roll": 12}
    for invalid in (
        {"elbow_flex": 8},
        {**targets, "wrist_roll": True},
        {**targets, "gripper": float("nan")},
        {**targets, "gripper": 101},
        {**targets, "gripper": 50},
        {**targets, "unknown": 2},
    ):
        with pytest.raises(ValueError):
            await robot.preview_joint_group(invalid, current)
        with pytest.raises(ValueError):
            await robot.move_joint_group(invalid, current, task)
    with pytest.raises(RuntimeError, match="stale"):
        await robot.move_joint_group(targets, current - 1, task)
    for invalid in (None, "wrong"):
        with pytest.raises(RuntimeError, match="authorization"):
            await robot.move_joint_group(targets, current, invalid)
    write.assert_not_awaited()
    assert revision(robot) == current and robot.team_task_id == task


async def test_stop_during_mesh_query_invalidates_the_single_preview(robot, monkeypatch):
    await robot.engage()
    robot.grant()
    loop = asyncio.get_running_loop()

    def interrupt(*args):
        asyncio.run_coroutine_threadsafe(robot.stop("operator revoked"), loop).result(timeout=2)

    monkeypatch.setattr(controller, "add_plan_gaps", interrupt)
    with pytest.raises(RuntimeError, match="stale"):
        await robot.preview_joint_move("elbow_flex", 5, revision(robot))
    assert not robot.motion_active and not robot.state()["fault"]


async def test_group_projection_leaves_the_bus_free_to_stop(hardware, monkeypatch):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    arm.grant()
    loop = asyncio.get_running_loop()
    project = controller.group_displacements_mm
    bus.calls.clear()

    def stop_before_return(*args):
        hold = asyncio.run_coroutine_threadsafe(arm.stop("operator revoked"), loop).result(timeout=2)
        assert hold["verified"] and bus.calls == [bus.raw]
        return project(*args)

    monkeypatch.setattr(controller, "group_displacements_mm", stop_before_return)
    with pytest.raises(RuntimeError, match="stale"):
        await arm.preview_joint_group({"elbow_flex": -4, "wrist_roll": 8}, revision(arm))
    assert not arm.motion_active and not arm.state()["fault"]


async def test_hardware_groups_available_by_default_without_authorizing_movement(hardware):
    arm, bus = hardware
    assert arm.group_mode == "team" and not arm.motion_active and not bus.calls
    await arm.connect("mock", "so101")
    targets = {"elbow_flex": 2, "wrist_roll": 8}
    preview = await arm.preview_joint_group(targets, revision(arm))
    for joint, target in targets.items():
        single = await arm.preview_joint_move(joint, target, revision(arm))
        assert preview["precision"][joint] == {
            key: single[key] for key in ("travel_counts", "tolerance_counts", "motion_warning")
        }
    assert "16 counts of travel" in preview["precision"]["elbow_flex"]["motion_warning"]
    assert preview["precision"]["wrist_roll"]["motion_warning"] is None
    assert bus.calls == ["connect"]
    await arm.engage()
    before = bus.calls.copy()
    with pytest.raises(RuntimeError, match="authorization"):
        await arm.move_joint_group(targets, revision(arm), "other", start_encoders=preview["start_encoders"])
    assert bus.calls == before and not arm.motion_active


@pytest_asyncio.fixture
async def group_hardware(hardware, motion_clock):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    task = arm.grant()
    targets = {"shoulder_pan": 8, "elbow_flex": -6}
    preview = await arm.preview_joint_group(targets, revision(arm))
    bus.calls.clear()
    return (
        arm,
        bus,
        {
            "targets": targets,
            "state_revision": revision(arm),
            "task_id": task,
            "start_encoders": preview["start_encoders"],
        },
    )


@pytest.mark.parametrize("direction", [-1, 1])
async def test_group_comparison_at_ten_degree_boundary(hardware, motion_clock, direction):
    arm, bus = hardware
    bus.raw["elbow_flex"] += direction * 73
    await arm.connect("mock", "so101")
    await arm.engage()
    task = arm.grant()
    assert arm.state()["joints"]["elbow_flex"]["position"] == direction * 6.42
    targets = {"elbow_flex": direction * 16.42, "wrist_roll": 1}
    before = bus.calls.copy()
    for target, error in [(16.43, "10°"), (95, "calibrated limits")]:
        with pytest.raises(ValueError, match=error):
            await arm.preview_joint_group({**targets, "elbow_flex": direction * target}, revision(arm))
    await arm.preview_joint_group({**targets, "elbow_flex": direction * 16.41}, revision(arm))
    preview = await arm.preview_joint_group(targets, revision(arm))
    bus.raw["elbow_flex"] -= direction
    with pytest.raises(ValueError, match="10°"):
        await arm.move_joint_group(targets, revision(arm), task, start_encoders=preview["start_encoders"])
    assert bus.calls == before
    bus.raw["elbow_flex"] += direction
    await arm.move_joint_group(targets, revision(arm), task, start_encoders=preview["start_encoders"])
    assert bus.raw["elbow_flex"] == arm._encoder("elbow_flex", direction * 16.42)


async def test_group_at_hardware_limit_uses_all_five_rotations_and_holds_the_gripper(group_hardware):
    arm, bus, args = group_hardware
    targets = dict(zip(JOINTS[:-1], (10, -10, 4, 6, -3), strict=True))
    preview = await arm.preview_joint_group(targets, revision(arm))
    before = bus.raw.copy()
    result = await arm.move_joint_group(
        **{**args, "targets": targets, "start_encoders": preview["start_encoders"]}
    )
    assert set(result["results"]) == set(targets)
    assert all(set(command) == set(targets) for command in bus.calls)
    assert bus.raw["gripper"] == before["gripper"]
    assert all(abs(result["results"][name]["position"] - target) <= 0.05 for name, target in targets.items())


@pytest.mark.parametrize("joint", ["elbow_flex", "gripper"])
async def test_group_settling_restarts_if_an_encoder_changes_at_zero_speed(
    group_hardware, motion_clock, monkeypatch, joint
):
    arm, bus, args = group_hardware
    read = bus.sync_read
    goals = {j: arm._encoder(j, t) for j, t in args["targets"].items()}
    samples = []

    def feedback(register, **kwargs):
        values = read(register, **kwargs)
        if register == "Present_Position" and all(bus.goals[j] == goal for j, goal in goals.items()):
            samples.append(motion_clock.monotonic())
            if len(samples) == 3:
                values[joint] += 1
        return values

    monkeypatch.setattr(bus, "sync_read", feedback)
    result = await arm.move_joint_group(**args)
    assert result["results"]["elbow_flex"]["target_reached"]
    assert samples[-1] - samples[3] >= controller.SETTLE_SECONDS


async def test_hardware_group_tracks_shared_clock_readback_and_measured_shortfall(
    group_hardware, monkeypatch
):
    arm, bus, args = group_hardware
    start = bus.raw.copy()
    writes = []
    read, write = bus.sync_read, bus.sync_write
    targets = args["targets"]
    goals = {j: arm._encoder(j, t) for j, t in targets.items()}

    def follow(register, values, **kwargs):
        assert set(values) == set(targets)
        assert not writes or writes[-1] == "checked"
        assert all(abs(values[j] - bus.goals[j]) <= 3 for j in values)
        writes.append("sent")
        write(register, values, **kwargs)
        if values == goals:
            bus.raw["elbow_flex"] += 4

    def verify(register, **kwargs):
        if register == "Goal_Position":
            assert writes[-1] == "sent"
            writes.append("checked")
        return read(register, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(bus, "sync_write", follow)
        scoped.setattr(bus, "sync_read", verify)
        result = await arm.move_joint_group(**args)
    assert writes == ["sent", "checked"] * len(bus.calls) and len(bus.calls) > 1
    assert not result["simulated"] and result["state_revision"] == revision(arm)
    assert arm.team_task_id == args["task_id"]
    assert bus.goals == start | goals
    for name, row in result["results"].items():
        assert row["target_reached"] and row["encoder"] == bus.raw[name]
        assert row["target_encoder"] == goals[name]
        assert row["tolerance_counts"] == controller._goal_tolerance(abs(goals[name] - start[name]))
    assert result["results"]["elbow_flex"]["error_counts"] == 4


@pytest.mark.parametrize(
    "scenario", ["stale", "held", "busy", "gripper", "limit", "missing", "precision", "tiny"]
)
async def test_hardware_group_rejects_changed_or_unsupported_plan_before_writing(group_hardware, scenario):
    arm, bus, args = group_hardware
    if scenario == "stale":
        bus.raw["elbow_flex"] -= 3
    elif scenario == "held":
        bus.raw["gripper"] += 3
    elif scenario == "busy":
        read = bus.sync_read

        def moving(register, **kwargs):
            values = read(register, **kwargs)
            if register == "Present_Speed":
                values["wrist_roll"] = 1
            return values

        bus.sync_read = moving
    elif scenario == "gripper":
        args["targets"]["gripper"] = 10
    elif scenario == "limit":
        args["targets"]["elbow_flex"] = -10.1
    elif scenario == "tiny":
        args["targets"]["wrist_flex"] = 0.1
    elif scenario == "missing":
        args.pop("start_encoders")
    else:
        arm._shortfalls["elbow_flex", False] = (2000, 23)
    with pytest.raises(ValueError, match="preview|planning|gripper|10°|previously stopped"):
        await arm.move_joint_group(**args)
    assert bus.calls == [] and arm.team_task_id == args["task_id"]
    assert not arm.motion_error and not arm.moving_joints


@pytest.mark.parametrize(
    "failure,expected",
    [
        ("partial", "elbow_flex goal read back"),
        ("loss", "torque lost.*hold unconfirmed"),
        ("alarm", "servo status"),
        ("stale", "Stale joint group"),
        ("current", "shoulder_pan effort"),
        ("load", "elbow_flex effort"),
        ("held", "gripper effort"),
        ("wrong direction", "tracking error"),
        ("drift", "unexpected movement"),
        ("missing", "feedback lost.*hold unconfirmed"),
        ("write", "serial error"),
    ],
)
async def test_hardware_group_fault_stops_every_axis_without_retry(
    group_hardware, monkeypatch, motion_clock, failure, expected
):
    arm, bus, args = group_hardware
    read, write = bus.sync_read, bus.sync_write
    clock = motion_clock.monotonic

    def fault(register, values, **kwargs):
        write(register, values, **kwargs)
        if set(values) != set(args["targets"]):
            return
        if failure == "partial":
            bus.goals["elbow_flex"] = bus.raw["elbow_flex"] = 2000
        if failure == "drift":
            bus.raw["wrist_flex"] += 30
        if failure == "wrong direction":
            bus.raw["shoulder_pan"] -= 40
        if failure == "write":
            raise ConnectionError("serial error")

    def monitor(register, **kwargs):
        values = read(register, **kwargs)
        if not bus.calls:
            return values
        if register == "Present_Position":
            if failure == "missing":
                raise ConnectionError("feedback lost")
            if failure == "stale":
                monkeypatch.setattr(motion_clock, "monotonic", lambda: clock() + 0.3)
        if register == "Torque_Enable" and failure == "loss":
            values["shoulder_pan"] = 0
        if register == "Status" and failure == "alarm":
            values["elbow_flex"] = 4
        if register == "Present_Current" and failure == "current":
            values["shoulder_pan"] = 500
        if register == "Present_Load":
            if failure == "load":
                values["elbow_flex"] = -800
            if failure == "held":
                values["gripper"] = 800
        return values

    with monkeypatch.context() as scoped:
        scoped.setattr(bus, "sync_write", fault)
        scoped.setattr(bus, "sync_read", monitor)
        with pytest.raises(RuntimeError, match=expected):
            await arm.move_joint_group(**args)
    assert arm.state()["mode"] == "fault" and not arm.motion_active and not arm.moving_joints
    assert arm.last_grant_end["task_id"] == args["task_id"]
    assert len(bus.calls) == (1 if failure == "missing" else 2)
    assert set(bus.calls[0]) == set(args["targets"])
    if failure == "loss":
        assert set(bus.calls[1]) == set(JOINTS) - {"shoulder_pan"}
    elif failure != "missing":
        assert bus.calls[1] == bus.raw


@pytest.mark.parametrize("recovers", [True, False])
async def test_lag_pauses_the_entire_trajectory_without_resending(group_hardware, monkeypatch, recovers):
    arm, bus, args = group_hardware
    read, write = bus.sync_read, bus.sync_write
    paused_at = None
    pending = 0

    def lag(register, values, **kwargs):
        write(register, values, **kwargs)
        if len(values) == 2 and pending < 3:
            bus.raw["shoulder_pan"] = 2000

    def feedback(register, **kwargs):
        nonlocal paused_at, pending
        if register == "Present_Position" and 2024 < bus.goals["shoulder_pan"] <= 2027:
            if paused_at is None:
                paused_at = len(bus.calls)
            assert len(bus.calls) == paused_at
            pending += 1
            if recovers and pending == 3:
                bus.raw.update(bus.goals)
        return read(register, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(bus, "sync_write", lag)
        scoped.setattr(bus, "sync_read", feedback)
        if recovers:
            await arm.move_joint_group(**args)
            assert arm.team_task_id and pending == 3 and bus.goals["shoulder_pan"] > 2027
        else:
            with pytest.raises(RuntimeError, match="Last wait on shoulder_pan during next step") as error:
                await arm.move_joint_group(**args)
            assert "gap " in str(error.value) and "exceeds" in str(error.value)
            last = bus.calls[paused_at - 1]["shoulder_pan"]
            assert f"start 2000, measured 2000, command {last}, goal 2091 counts" in str(error.value)
            assert arm.state()["fault"] == arm.last_grant_end["reason"] == str(error.value)
            assert not arm.team_task_id and len(bus.calls) == paused_at + 1


@pytest.mark.parametrize("direction", [-1, 1])
@pytest.mark.parametrize("outcome", ["recover", "stall", "stop", "loss"])
async def test_stalled_short_axis_pauses_long_axis(group_hardware, monkeypatch, direction, outcome):
    arm, bus, args = group_hardware
    args["targets"] = {"elbow_flex": direction * 2, "wrist_roll": -direction * 10}
    write, sample = bus.sync_write, arm._sample_group
    pending = 0
    last_goal = None
    paused, resume = asyncio.Event(), asyncio.Event()

    def lag(register, values, **kwargs):
        write(register, values, **kwargs)
        if len(values) == 2 and pending < 3:
            bus.raw["elbow_flex"] = 2000

    async def monitor(*params):
        nonlocal pending, last_goal
        await sample(*params)
        # A repeated read of the same goal marks the first actual pause
        if bus.goals["wrist_roll"] != last_goal:
            last_goal = bus.goals["wrist_roll"]
            return
        pending += 1
        if pending == 1:
            paused.set()
            await resume.wait()
        if pending == 2 and outcome == "loss":
            raise ConnectionError("lost feedback")
        if pending == 3 and outcome == "recover":
            bus.raw.update(bus.goals)

    monkeypatch.setattr(bus, "sync_write", lag)
    monkeypatch.setattr(arm, "_sample_group", monitor)
    action = asyncio.create_task(arm.move_joint_group(**args))
    await asyncio.wait_for(paused.wait(), 2)
    before = bus.calls.copy()
    assert abs(bus.raw["wrist_roll"] - 2000) < 57
    assert 0 < abs(bus.goals["elbow_flex"] - 2000) <= 23 // 3
    if outcome == "stop":
        stop = asyncio.create_task(arm.stop("operator"))
        await asyncio.sleep(0)
    resume.set()
    if outcome == "recover":
        result = await action
        assert pending >= 3 and arm.active_task_id
        assert result["results"]["elbow_flex"]["encoder"] == 2000 + direction * 23
        assert len(bus.calls) == len({v["wrist_roll"] for v in bus.calls}) == 38
    else:
        if outcome == "stop":
            await stop
        errors = {
            "stall": "Last wait on elbow_flex during next step",
            "stop": "interrupted",
            "loss": "lost feedback",
        }
        with pytest.raises(RuntimeError, match=errors[outcome]):
            await action
        assert not arm.active_task_id
        assert bus.calls == [*before, bus.raw]
        assert bool(arm.state()["fault"]) == (outcome != "stop")


@pytest.mark.parametrize("gate", ["final position", "settling", "changed axis"])
async def test_group_timeout_names_the_last_gate_without_restarting_the_wait(
    group_hardware, motion_clock, monkeypatch, gate
):
    arm, bus, args = group_hardware
    goals = {joint: arm._encoder(joint, target) for joint, target in args["targets"].items()}
    sample = arm._sample_group
    waits = []

    async def unsettled(*params):
        await sample(*params)
        if all(bus.goals[joint] == goal for joint, goal in goals.items()):
            waits.append(motion_clock.monotonic())
            if gate == "final position":
                arm._joints["elbow_flex"]["encoder"] = goals["elbow_flex"] + 24
            elif gate == "changed axis" and waits[-1] - waits[0] < 0.4:
                arm._joints["shoulder_pan"]["speed"] = 3
            else:
                arm._joints["elbow_flex"]["speed"] = 2

    monkeypatch.setattr(arm, "_sample_group", unsettled)
    reason = "final position" if gate == "final position" else "settling"
    with pytest.raises(RuntimeError, match="Last wait on elbow_flex during " + reason) as caught:
        await arm.move_joint_group(**args)
    assert ("error 24 exceeds" if gate == "final position" else "speed 2 raw") in str(caught.value)
    assert controller.TRACKING_TIMEOUT <= waits[-1] - waits[0] < controller.TRACKING_TIMEOUT + 0.1
    assert not arm.active_task_id and bus.calls[-1] == bus.raw
    assert str(caught.value) == arm.state()["fault"] == arm.last_grant_end["reason"]


@pytest.mark.parametrize("when", ["preflight", "travel", "settling"])
async def test_stop_during_hardware_group_feedback_prevents_next_write_or_false_success(
    group_hardware, monkeypatch, when
):
    arm, bus, args = group_hardware
    sample = arm._sample_group
    paused, resume = asyncio.Event(), asyncio.Event()
    goals = {j: arm._encoder(j, t) for j, t in args["targets"].items()}

    async def pause(*params):
        await sample(*params)
        reached = all(bus.raw[name] == value for name, value in goals.items())
        if (when == "preflight" or bus.calls) and (when != "settling" or reached):
            paused.set()
            await resume.wait()

    monkeypatch.setattr(arm, "_sample_group", pause)
    moving = asyncio.create_task(arm.move_joint_group(**args))
    await asyncio.wait_for(paused.wait(), 2)
    before = bus.calls.copy()
    stop = asyncio.create_task(arm.stop("Emergency stop"))
    await asyncio.sleep(0)
    resume.set()
    await stop
    with pytest.raises(RuntimeError, match="interrupt|stale"):
        await moving
    assert bus.calls == [*before, bus.raw]
    assert not arm.motion_active and arm.last_grant_end["reason"] == "Emergency stop"


@pytest.mark.parametrize(
    "register,value", [("Protection_Current", 0), ("Max_Torque_Limit", 1001), ("Overload_Torque", 0)]
)
async def test_group_requires_verified_effort_limits(group_hardware, monkeypatch, register, value):
    arm, bus, args = group_hardware
    read = bus.sync_read

    def invalid(name, **kwargs):
        values = read(name, **kwargs)
        if name == register:
            values["elbow_flex"] = value
        return values

    monkeypatch.setattr(bus, "sync_read", invalid)
    with pytest.raises(RuntimeError, match="protection limits"):
        await arm.move_joint_group(**args)
    assert bus.calls == [bus.raw] and not arm.team_task_id


async def test_cancel_hardware_group_mid_write_holds_measured_pose(group_hardware, monkeypatch):
    arm, bus, args = group_hardware
    write = arm._write
    started = asyncio.Event()

    async def pause(values):
        await write(values)
        if len(values) == 2:
            started.set()
            await asyncio.Event().wait()

    monkeypatch.setattr(arm, "_write", pause)
    moving = asyncio.create_task(arm.move_joint_group(**args))
    await asyncio.wait_for(started.wait(), 2)
    moving.cancel()
    with pytest.raises(asyncio.CancelledError):
        await moving
    assert len(bus.calls) == 2 and bus.calls[-1] == bus.raw
    assert not arm.motion_active and arm.last_grant_end["reason"] == "movement request cancelled"


@pytest.mark.parametrize(
    "failure,expected",
    [
        ("stall", "wrist_roll tracking"),
        ("drift", "gripper unexpected"),
        ("timeout", "timed out"),
        ("stale", "Stale"),
    ],
)
async def test_group_failure_holds_every_joint(robot, motion_clock, monkeypatch, failure, expected):
    await robot.engage()
    task = robot.grant()
    write = robot._write
    calls = []

    async def fail(command):
        calls.append(command)
        if failure == "stall":
            command = {"elbow_flex": command["elbow_flex"]}
        elif failure == "drift":
            command = {**command, "gripper": 2010}
        elif failure == "timeout":
            monkeypatch.setattr(motion_clock, "monotonic", lambda: 5000)
        else:
            monkeypatch.setattr(motion_clock, "monotonic", lambda: 1.6)
        await write(command)

    monkeypatch.setattr(robot, "_write", fail)
    with pytest.raises(RuntimeError, match=expected):
        await robot.move_joint_group({"elbow_flex": 6, "wrist_roll": -5}, revision(robot), task)
    assert len(calls) == 1
    state = robot.state()
    assert state["mode"] == "fault" and not robot.motion_active and not robot.moving_joints
    assert robot.last_grant_end == {"task_id": task, "reason": state["fault"]}
    assert all(info["target"] == info["position"] for info in state["joints"].values())


@pytest.mark.parametrize("reason", ["Revoke control", "Emergency stop", "cancel"])
async def test_group_stops_as_one_and_rejects_concurrent_motion(robot, motion_clock, reason):
    await robot.engage()
    task = robot.grant()
    targets = {"wrist_flex": 25, "elbow_flex": -20}
    moving = asyncio.create_task(robot.move_joint_group(targets, revision(robot), task))
    await asyncio.sleep(0)
    assert set(robot.moving_joints) == set(targets)
    with pytest.raises(RuntimeError, match="progress"):
        await move(robot, task_id=task)
    with pytest.raises(RuntimeError, match="progress"):
        await robot.move_joint_group(targets, revision(robot), task)
    if reason == "cancel":
        moving.cancel()
        with pytest.raises(asyncio.CancelledError):
            await moving
    else:
        await robot.stop(reason)
        with pytest.raises(RuntimeError, match="interrupted"):
            await moving
    assert not robot.motion_active and not robot.moving_joints
    assert robot.last_grant_end["task_id"] == task and robot.state()["mode"] == "manual"
    for name, target in targets.items():
        info = robot.state()["joints"][name]
        assert info["target"] == info["position"] != target


@pytest.mark.parametrize("direction", [-1, 1])
@pytest.mark.parametrize("residual", [3, 4, 11])
async def test_small_shoulder_step_requires_measured_progress(
    robot, motion_clock, monkeypatch, direction, residual
):
    joint = "shoulder_lift"
    start = 1680
    robot._limits[joint] = (1626, 4014)
    write = robot._write
    await write({joint: start})
    await robot.engage()
    task = robot.grant()
    assert robot.state()["joints"][joint]["position"] == -100.22
    target = -100.22 + direction
    goal = start + direction * 11
    commands = []

    async def follow(values):
        commands.append(values[joint])
        if values[joint] == goal:
            await write({joint: goal - direction * residual})

    monkeypatch.setattr(robot, "_write", follow)
    if residual == 3:
        result = await move(robot, joint, target, task)
        assert result["position"] == robot._position(joint, goal - direction * residual)
        assert robot.active_task_id == task
    else:
        with pytest.raises(RuntimeError, match="no progress") as failure:
            await move(robot, joint, target, task)
        assert f"start {start}" in str(failure.value)
        assert f"error {residual}" in str(failure.value)
        assert "tolerance 3" in str(failure.value)
        assert controller.TRACKING_TIMEOUT <= motion_clock.monotonic() < 1
        assert robot.active_task_id is None and robot.state()["mode"] == "fault"
        assert robot.state()["joints"][joint]["target"] == robot._position(joint, goal - direction * residual)
    assert commands == [start + direction * 6, goal]


@pytest.mark.parametrize("counts", [1, -2])
async def test_unchanged_encoder_cannot_confirm_a_nonzero_request(robot, motion_clock, monkeypatch, counts):
    await robot.engage()
    joint = "shoulder_lift"
    start = robot.state()["joints"][joint]["encoder"]

    monkeypatch.setattr(robot, "_write", AsyncMock())
    with pytest.raises(RuntimeError, match="no progress"):
        await move(robot, joint, robot._position(joint, start + counts))


@pytest.mark.parametrize("target", [9, -9])
async def test_lagging_shoulder_catches_up_without_runaway_targets(robot, motion_clock, monkeypatch, target):
    await robot.engage()
    joint = "shoulder_lift"
    direction = 1 if target > 0 else -1
    commanded = robot.state()["joints"][joint]["encoder"]
    write = robot._write
    gaps = []

    async def record_goal(values):
        nonlocal commanded
        assert (values[joint] - commanded) * direction > 0
        commanded = values[joint]
        gaps.append(abs(commanded - robot.state()["joints"][joint]["encoder"]))

    async def follow_slowly(*args, **kwargs):
        measured = robot.state()["joints"][joint]["encoder"]
        await write({joint: measured + direction * min(3, abs(commanded - measured))})

    monkeypatch.setattr(robot, "_write", record_goal)
    monkeypatch.setattr(robot, "_sample", follow_slowly)
    result = await move(robot, joint, target)
    assert max(gaps) == 30
    assert commanded == robot._encoder(joint, target)
    measured = robot._encoder(joint, result["position"])
    assert 0 <= (commanded - measured) * direction <= controller.POSITION_TOLERANCE
    assert robot.state()["mode"] == "manual"


@pytest.mark.parametrize("goal", [1126, 2992])
async def test_elbow_can_follow_with_a_24_count_offset(robot, motion_clock, monkeypatch, goal):
    joint = "elbow_flex"
    start = 2059
    direction = 1 if goal > start else -1
    write = robot._write
    await write({joint: start})
    await robot.engage()
    commands = []

    async def follow_under_load(values):
        command = values[joint]
        measured = robot.state()["joints"][joint]["encoder"]
        lead = (command - measured) * direction
        assert 0 < lead <= 30
        assert 0 < (command - (commands[-1] if commands else start)) * direction <= 6
        commands.append(command)
        if lead > 24:
            await write({joint: command - 24 * direction})

    monkeypatch.setattr(robot, "_write", follow_under_load)
    await move(robot, joint, robot._position(joint, goal))
    assert commands[:5] == [start + direction * n for n in (6, 12, 18, 24, 30)]
    assert commands[-1] == goal
    assert robot.state()["joints"][joint]["encoder"] == goal - 24 * direction
    assert robot.state()["mode"] == "manual"


@pytest.mark.parametrize("response", ["delayed", "stationary", "dropped"])
async def test_elbow_waits_for_verified_intermediate_goal_without_resending(
    hardware, motion_clock, monkeypatch, response
):
    arm, bus = hardware
    joint = "elbow_flex"
    bus.raw[joint] = 2324
    bus.calibration[joint].range_min, bus.calibration[joint].range_max = 494, 2719
    await arm.connect("test", "test")
    await arm.engage()
    write, read = bus.sync_write, bus.sync_read
    capped_at = None
    goal_reads = []

    def ramp(register, values, **kwargs):
        nonlocal capped_at
        previous = bus.goals[joint]
        write(register, values, **kwargs)
        if len(values) == 1 and values[joint] >= 2294:
            bus.raw[joint] = 2324
            if values[joint] == 2294:
                capped_at = motion_clock.monotonic()
                if response == "dropped":
                    bus.goals[joint] = previous

    def feedback(register, **kwargs):
        if register == "Goal_Position":
            goal_reads.append(bus.goals[joint])
        # Respond within the capped goal's window, but after 0.6 s from the first command
        if (
            register == "Present_Position"
            and response == "delayed"
            and capped_at is not None
            and motion_clock.monotonic() - capped_at >= 0.52
        ):
            bus.raw[joint] = bus.goals[joint]
        return read(register, **kwargs)

    monkeypatch.setattr(bus, "sync_write", ramp)
    monkeypatch.setattr(bus, "sync_read", feedback)
    task = arm.grant() if response == "dropped" else None
    movement = move(arm, joint, 2.8, task)
    if response == "delayed":
        result = await movement
        assert result["encoder"] == result["target_encoder"] == 1638
        assert goal_reads == [2294, 1638]
        assert arm.state()["mode"] == "manual"
    else:
        with pytest.raises(RuntimeError) as error:
            await movement
        if response == "dropped":
            assert "goal read back as 2300 counts, expected 2294" in str(error.value)
            assert motion_clock.monotonic() - capped_at < controller.TRACKING_TIMEOUT
            assert goal_reads == [2300, 2324]
        else:
            assert "no progress" in str(error.value) and "travel 0 of 686" in str(error.value)
            assert "intermediate goal confirmed" in str(error.value)
            assert controller.TRACKING_TIMEOUT <= motion_clock.monotonic() - capped_at < 0.75
            assert goal_reads == [2294, 2324]
        assert arm.state()["mode"] == "fault" and not arm.active_task_id
        assert bus.calls[-1] == bus.raw and bus.raw[joint] == 2324
    commands = [v[joint] for v in bus.calls if isinstance(v, dict) and len(v) == 1]
    assert commands[:5] == [2318, 2312, 2306, 2300, 2294]
    assert commands.count(2294) == 1
    if response != "delayed":
        assert len(commands) == 5


async def test_elbow_stall_just_outside_final_tolerance_faults_without_retry(
    robot, motion_clock, monkeypatch
):
    joint = "elbow_flex"
    await robot.engage()
    start = robot.state()["joints"][joint]["encoder"]
    goal = start - 25
    commands = []

    async def blocked(values):
        commands.append(values[joint])

    monkeypatch.setattr(robot, "_write", blocked)
    with pytest.raises(RuntimeError, match="no progress.*error 25"):
        await move(robot, joint, robot._position(joint, goal))
    assert commands == [start - n for n in (6, 12, 18, 24, 25)]
    assert controller.TRACKING_TIMEOUT <= motion_clock.monotonic() < 1
    assert robot.state()["mode"] == "fault"
    assert robot.state()["joints"][joint]["encoder"] == start
    fault = next(call.args[3] for call in robot.log.call_args_list if call.args[1] == "Motor fault")
    assert fault["joint"] == joint
    assert fault["last_reading"]["encoder"] == start
    assert fault["last_reading"]["target"] == robot._position(joint, goal)
    assert fault["last_reading"]["torque"] is True


async def test_blocked_gripper_retains_24_count_command_cap(robot, motion_clock, monkeypatch):
    await robot.engage()
    start = robot.state()["joints"]["gripper"]["encoder"]
    commands = []

    async def blocked(values):
        commands.append(values["gripper"])

    monkeypatch.setattr(robot, "_write", blocked)
    with pytest.raises(RuntimeError, match="no progress.*error 24"):
        await move(robot, "gripper", 75)
    assert commands == [start + 12, start + 24]
    assert motion_clock.monotonic() < 1


async def test_large_tracking_error_faults_immediately_inside_travel_window(robot, motion_clock, monkeypatch):
    await robot.engage()
    write = robot._write

    async def jump_ahead(values):
        await write({"shoulder_lift": values["shoulder_lift"] + 35})

    monkeypatch.setattr(robot, "_write", jump_ahead)
    with pytest.raises(RuntimeError, match="tracking limit exceeded.*error 35"):
        await move(robot, "shoulder_lift", 9, robot.grant())
    assert motion_clock.monotonic() == 0.04
    assert robot.active_task_id is None
    assert robot.state()["mode"] == "fault"


@pytest.mark.parametrize("interrupt", [False, True])
async def test_stalled_shoulder_stops_advancing_and_can_be_interrupted(
    robot, motion_clock, monkeypatch, interrupt
):
    await robot.engage()
    joint = "shoulder_lift"
    start = robot.state()["joints"][joint]["encoder"]
    commands = []

    async def stall(values):
        commands.append(values[joint])

    monkeypatch.setattr(robot, "_write", stall)
    task = asyncio.create_task(robot.test_joints(joint, revision(robot)))
    while not task.done() and motion_clock.monotonic() < 0.4:
        await asyncio.sleep(0)
    if interrupt:
        await robot.stop("operator")
    with pytest.raises(RuntimeError, match="interrupted" if interrupt else "not tracking") as error:
        await task
    assert commands == sorted(set(commands))
    assert commands[-1] - start == 30
    assert robot.moving_joints == []
    assert motion_clock.monotonic() < 1.5
    assert not robot.state()["moving"]
    if interrupt:
        assert robot.joint_test["status"] == "stopped"
        assert robot.state()["mode"] == "manual"
    else:
        assert "no progress" in str(error.value)
        assert f"measured {start}" in str(error.value)
        assert f"commanded {commands[-1]}" in str(error.value)
        assert robot.joint_test["status"] == "failed"
        assert robot.state()["mode"] == "fault"
        assert robot.state()["engaged"]


async def test_joint_check_requires_manual_control_and_current_revision(robot):
    assert robot.joint_test is None
    with pytest.raises(RuntimeError, match="engage"):
        await robot.test_joints("all", revision(robot))
    await robot.engage()
    current = revision(robot)
    with pytest.raises(ValueError, match="select"):
        await robot.test_joints("both", current)
    with pytest.raises(RuntimeError, match="stale"):
        await robot.test_joints("gripper", current - 1)
    assert revision(robot) == current
    robot.grant()
    with pytest.raises(RuntimeError, match="manual"):
        await robot.test_joints("all", revision(robot))
    assert robot.joint_test is None
    assert robot.state()["mode"] == "ai"


async def test_all_joint_checks_are_exclusive_and_return_to_start(robot, motion_clock):
    await robot.engage()
    initial = robot.state()["joints"]
    task = asyncio.create_task(robot.test_joints("all", revision(robot)))
    await asyncio.sleep(0)
    during = revision(robot)
    with pytest.raises(RuntimeError, match="in progress"):
        await move(robot)
    with pytest.raises(RuntimeError, match="in progress"):
        await robot.test_joints("gripper", during)
    with pytest.raises(RuntimeError, match="in progress"):
        robot.grant()
    holds = {}
    while not task.done():
        assert robot.state()["moving"]
        progress = robot.joint_test
        assert progress["status"] == "running"
        assert progress["selection"] == "all"
        start = initial[progress["joint"]]["encoder"]
        assert progress["start"] == start and progress["target"] == start + 112
        assert progress["moved"] == (None if progress["phase"] == "outbound" else start + 112)
        assert robot.moving_joints == ([] if progress["phase"] == "hold" else [progress["joint"]])
        if progress["phase"] == "hold":
            holds.setdefault(progress["joint"], motion_clock.monotonic())
        if progress["phase"] == "return":
            assert motion_clock.monotonic() - holds[progress["joint"]] >= 1
        await asyncio.sleep(0)
    check = await task
    assert robot.moving_joints == []
    assert list(holds) == list(JOINTS)
    assert check == robot.joint_test
    assert check["status"] == "passed" and check["error"] is None
    assert len(check["results"]) == 6
    for joint, result in zip(JOINTS, check["results"], strict=True):
        start = initial[joint]["encoder"]
        assert result == {
            "joint": joint,
            "start": start,
            "target": start + 112,
            "moved": start + 112,
            "returned": start,
        }
        robot.log.assert_any_call("manual", "Joint check", "success", {**result, "simulated": True})
    assert robot.state()["joints"] == initial
    assert robot.state()["mode"] == "manual" and not robot.state()["moving"]
    with pytest.raises(RuntimeError, match="stale"):
        await robot.test_joints("all", during)
    await robot.release()
    assert robot.joint_test == check
    await robot.disconnect()
    assert robot.joint_test is None


async def test_joint_check_uses_fresh_raw_counts_and_available_travel(hardware, motion_clock):
    arm, bus = hardware
    bus.raw["gripper"] = 2990
    await arm.connect("mock", "so101")
    arm._arm.calibration["gripper"].drive_mode = 1
    await arm.engage()
    bus.raw["gripper"] = 3000
    check = await arm.test_joints("gripper", revision(arm))
    assert check["selection"] == check["joint"] == "gripper"
    assert check["results"] == [
        {"joint": "gripper", "start": 3000, "target": 2888, "moved": 2888, "returned": 3000}
    ]
    assert all(list(command) == ["gripper"] for command in bus.calls[3:])
    assert bus.torque and arm.state()["joints"]["gripper"]["position"] == 0


async def test_joint_check_rejects_insufficient_travel_without_writing(robot, monkeypatch):
    await robot.engage()
    monkeypatch.setitem(robot._limits, "gripper", (1900, 2100))
    with pytest.raises(RuntimeError, match="calibrated range"):
        await robot.test_joints("gripper", revision(robot))
    assert robot.joint_test["status"] == "failed"
    assert robot.state()["joints"]["gripper"]["encoder"] == 2000
    assert robot.state()["mode"] == "manual"


async def test_unavailable_encoder_during_joint_check_aborts_without_reporting_old_values(
    hardware, motion_clock, monkeypatch
):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    read = bus.sync_read

    def fail_next_joint(register, **kwargs):
        progress = arm.joint_test
        if progress and progress["joint"] == "shoulder_lift" and register == "Present_Position":
            raise OSError("encoder unavailable")
        return read(register, **kwargs)

    monkeypatch.setattr(bus, "sync_read", fail_next_joint)
    with pytest.raises(RuntimeError, match="encoder unavailable"):
        await arm.test_joints("all", revision(arm))
    progress = arm.joint_test
    assert progress["status"] == "failed"
    assert progress["start"] is progress["target"] is progress["moved"] is None
    assert "encoder unavailable" in progress["error"]
    assert [result["joint"] for result in progress["results"]] == ["shoulder_pan"]
    assert not arm.state()["moving"]
    await arm.release()


@pytest.mark.parametrize("cancel", [True, False])
async def test_stop_or_cancel_during_hold_does_not_return_or_advance(robot, motion_clock, cancel):
    await robot.engage()
    task = asyncio.create_task(robot.test_joints("all", revision(robot)))
    async with asyncio.timeout(1):
        while not robot.joint_test or robot.joint_test["phase"] != "hold":
            await asyncio.sleep(0)
    held = robot.state()["joints"]
    if cancel:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await robot.stop("operator")
        with pytest.raises(RuntimeError, match="interrupted"):
            await task
    assert robot.joint_test["status"] == "stopped"
    assert robot.joint_test["results"] == []
    assert robot.state()["joints"] == held
    assert not robot.state()["moving"] and robot.state()["engaged"]


async def test_encoder_drift_during_hold_aborts_remaining_checks(hardware, motion_clock, monkeypatch):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    original = bus.sync_read

    def drift(register, **kwargs):
        check = arm.joint_test
        if check and check["joint"] == "shoulder_lift" and check["phase"] == "hold":
            bus.raw["shoulder_lift"] = 2112 - 25
        return original(register, **kwargs)

    monkeypatch.setattr(bus, "sync_read", drift)
    with pytest.raises(RuntimeError, match="unexpected movement"):
        await arm.test_joints("all", revision(arm))
    assert arm.joint_test["status"] == "failed"
    assert "unexpected movement" in arm.joint_test["error"]
    arm.log.assert_called_with(
        "manual",
        "Joint check",
        "error",
        {
            "joint": "shoulder_lift",
            "start": 2000,
            "target": 2112,
            "moved": 2112,
            "phase": "hold",
            "simulated": False,
            "error": arm.joint_test["error"],
        },
    )
    assert [result["joint"] for result in arm.joint_test["results"]] == ["shoulder_pan"]
    assert arm.state()["mode"] == "fault" and bus.torque
    assert bus.calls[-1] == bus.raw and bus.raw["shoulder_lift"] == 2087
    assert all(set(command) <= {"shoulder_pan", "shoulder_lift"} for command in bus.calls[3:-1])


@pytest.mark.parametrize("check_first,authorized", [(False, False), (False, True), (True, True)])
async def test_elbow_21_count_shortfall(hardware, motion_clock, monkeypatch, check_first, authorized):
    arm, bus = hardware
    joint = "elbow_flex"
    bus.raw[joint] = 2553
    bus.calibration[joint].range_min, bus.calibration[joint].range_max = 494, 2719
    await arm.connect("test", "test")
    await arm.engage()
    write = bus.sync_write

    def lag(register, values, **kwargs):
        previous = bus.raw[joint]
        write(register, values, **kwargs)
        if len(values) == 1 and values[joint] < previous:
            bus.raw[joint] = min(previous, values[joint] + 21)

    read = bus.sync_read

    def rebound(register, **kwargs):
        result = read(register, **kwargs)
        if register == "Goal_Position" and result[joint] == 2546:
            bus.raw[joint] = 2553
        return result

    monkeypatch.setattr(bus, "sync_write", lag)
    monkeypatch.setattr(bus, "sync_read", rebound)
    if check_first:
        check = await arm.test_joints(joint, revision(arm))
        assert check["status"] == "passed"
        assert check["results"] == [
            {"joint": joint, "start": 2553, "target": 2441, "moved": 2462, "returned": 2553}
        ]
    task = arm.grant() if authorized else None
    before = len(bus.calls)
    preview = await arm.preview_joint_move(joint, 80.71, revision(arm))
    assert "9 counts" in preview["motion_warning"]
    assert len(bus.calls) == before
    with pytest.raises(RuntimeError) as raised:
        await move(arm, joint, 80.71, task)
    assert not arm.active_task_id and arm.state()["engaged"]
    if authorized:
        assert arm.last_grant_end == {"task_id": task, "reason": str(raised.value)}
        assert not any(event.args[1] == "Move joint" for event in arm.log.call_args_list)
    else:
        assert arm.last_grant_end is None
        arm.log.assert_called_with(
            "manual",
            "Move joint",
            "error",
            {
                "joint": joint,
                "target": 80.71,
                "unit": "deg",
                "position": arm._position(joint, 2546),
                "start_position": arm._position(joint, 2553),
                "state_revision": revision(arm),
                "start_encoder": 2553,
                "target_encoder": 2525,
                "encoder": 2546,
                "error_counts": 21,
                "tolerance_counts": 9,
                "error": str(raised.value),
                "commanded": True,
                "simulated": False,
            },
        )
    assert preview["travel_counts"] == 28 and preview["tolerance_counts"] == 9
    assert "19 counts" in preview["motion_warning"]
    assert "travel 7 of 28 counts" in str(raised.value)
    assert "commanded 2525, error 21" in str(raised.value)
    assert [v[joint] for v in bus.calls[before:-1]] == [2547, 2541, 2535, 2529, 2525]
    assert arm.state()["mode"] == "fault"
    event = next(call.args[3] for call in arm.log.call_args_list if call.args[1] == "Motor fault")
    assert event["last_reading"]["encoder"] == bus.calls[-1][joint] == 2546
    assert event["encoder_after_hold"] == 2553
    await arm.release()


async def test_final_goal_mismatch_is_a_fault_even_when_position_is_close(
    hardware, motion_clock, monkeypatch
):
    arm, bus = hardware
    await arm.connect("test", "test")
    await arm.engage()
    joint = "elbow_flex"
    write = bus.sync_write

    def lose_final_command(register, values, **kwargs):
        if values == {joint: 2046}:
            bus.calls.append(values.copy())
        else:
            write(register, values, **kwargs)

    monkeypatch.setattr(bus, "sync_write", lose_final_command)
    target = arm._position(joint, 2046)
    with pytest.raises(RuntimeError, match="goal read back as 2042 counts, expected 2046"):
        await move(arm, joint, target, arm.grant())
    assert arm.state()["mode"] == "fault" and not arm.active_task_id
    assert bus.calls.count({joint: 2046}) == 1
    assert bus.calls[-1] == bus.raw and bus.raw[joint] == 2042
    await arm.release()


async def test_repeated_precision_miss_can_be_replanned_before_motion(hardware, motion_clock, monkeypatch):
    arm, bus = hardware
    joint = "elbow_flex"
    bus.raw[joint] = 2552
    bus.calibration[joint].range_min, bus.calibration[joint].range_max = 494, 2719
    await arm.connect("test", "test")
    await arm.engage()
    write = bus.sync_write

    def stop_short(register, values, **kwargs):
        write(register, values, **kwargs)
        if list(values) == [joint]:
            bus.raw[joint] = max(values[joint], 2528)

    monkeypatch.setattr(bus, "sync_write", stop_short)
    with pytest.raises(RuntimeError, match="24 of 46 counts.*2506 ±15, error 22 counts"):
        await move(arm, joint, 79.12, arm.grant())
    assert not arm.active_task_id and arm.state()["mode"] == "manual"
    assert bus.calls.count({joint: 2506}) == 1 and bus.calls[-1][joint] == 2528

    # A later owner grant is separate. The earlier miss informs planning without another elbow write
    bus.raw[joint] = 2532
    await arm._sample(diagnostics=True)
    before = bus.calls.copy()
    target = arm._position(joint, 2532 - 46)
    with pytest.raises(ValueError, match="No movement commanded.*22 counts short.*only 15 counts"):
        await move(arm, joint, target)
    assert bus.calls == before and not arm.log.call_args.args[3]["commanded"]
    assert arm.log.call_args.args[3]["start_encoder"] == 2532
    task = arm.grant()
    with pytest.raises(ValueError, match="No movement commanded.*22 counts short.*only 15 counts"):
        await move(arm, joint, target, task)
    preview = await arm.preview_joint_move(joint, target, revision(arm))
    assert "22 counts short" in preview["rejection_reason"] and preview["motion_warning"] is None
    assert MovePlans(arm).review(preview, task)["move_id"] is None
    opposite = await arm.preview_joint_move(joint, arm._position(joint, 2532 + 46), revision(arm))
    assert opposite["rejection_reason"] is None and opposite["motion_warning"]
    assert arm.active_task_id == task and bus.calls == before
    assert arm.state()["mode"] == "ai" and not arm.state()["moving"]
    assert (await move(arm, "shoulder_lift", 4, task))["error_counts"] == 0
    assert arm.active_task_id == task
    await arm.stop("done")
    await arm.release()
    await arm.disconnect()
    await arm.connect("test", "test")
    preview = await arm.preview_joint_move(joint, target, revision(arm))
    assert preview["rejection_reason"] is None and preview["motion_warning"]


@pytest.mark.parametrize("fails", [False, True])
async def test_only_a_settled_group_clears_the_matching_single_joint_miss(
    hardware, motion_clock, monkeypatch, fails
):
    arm, bus = hardware
    joint = "elbow_flex"
    await arm.connect("mock", "so101")
    await arm.engage()
    write = bus.sync_write

    def follow(register, values, **kwargs):
        write(register, values, **kwargs)
        if len(values) == 1:
            bus.raw[joint] = min(2016, values[joint])
        elif fails and len(values) == 2:
            bus.goals["wrist_roll"] = 2000

    monkeypatch.setattr(bus, "sync_write", follow)
    with pytest.raises(RuntimeError, match="stopped short"):
        await move(arm, joint, 3, arm.grant())
    task = arm.grant()
    await move(arm, joint, 0, task)
    preview = await arm.preview_joint_move(joint, 3, revision(arm))
    assert "18 counts short" in preview["rejection_reason"]
    arm._shortfalls[joint, False] = (2000, 18)

    async def group(angle):
        return await arm.move_joint_group(
            {joint: angle, "wrist_roll": angle}, revision(arm), task, start_encoders=arm.group_pose()
        )

    if fails:
        with pytest.raises(RuntimeError, match="goal read back"):
            await group(6)
        assert arm._shortfalls[joint, True] == (2000, 18)
    else:
        await group(6)
        assert (joint, True) not in arm._shortfalls
        assert arm._shortfalls[joint, False] == (2000, 18)
        await group(0)
        preview = await arm.preview_joint_move(joint, 3, revision(arm))
        assert preview["rejection_reason"] is None


@pytest.mark.parametrize("hold_fails", [False, True])
async def test_authorized_elbow_stops_at_measured_pose_without_retry(
    hardware, motion_clock, monkeypatch, hold_fails
):
    arm, bus = hardware
    joint = "elbow_flex"
    bus.raw[joint] = 2577
    bus.calibration[joint].range_min, bus.calibration[joint].range_max = 494, 2719
    await arm.connect("test", "test")
    await arm.engage()
    assert arm.state()["joints"][joint]["position"] == 85.32
    task = arm.grant()
    write = bus.sync_write

    def stop_short(register, values, **kwargs):
        write(register, values, **kwargs)
        if len(values) == 1:
            bus.raw[joint] = max(values[joint], 2563)
        elif hold_fails:
            raise OSError("hold failed")

    monkeypatch.setattr(bus, "sync_write", stop_short)
    movement = move(arm, target=82.32, task_id=task)
    with pytest.raises(RuntimeError, match="hold failed" if hold_fails else "stopped short") as error:
        await movement
    state = arm.state()
    assert not arm.active_task_id and not state["moving"]
    assert state["engaged"] and state["joints"][joint]["encoder"] == 2563
    assert state["mode"] == ("fault" if hold_fails else "manual")
    commands = [value for value in bus.calls if isinstance(value, dict)]
    assert [value[joint] for value in commands[1:-1]] == [2571, 2565, 2559, 2553, 2547, 2543]
    assert commands[-1] == bus.raw
    if not hold_fails:
        assert "14 of 34" in str(error.value) and "2543" in str(error.value)
        assert state["fault"] is None
        assert state["joints"][joint]["target"] == arm._position(joint, 2563)
        assert arm.gripper_pose is not None
    await arm.release()


@pytest.mark.parametrize(
    "joint,distance,travel,authorized,expected",
    [
        ("elbow_flex", 34, 23, True, "reached"),
        ("elbow_flex", 34, 22, True, "short"),
        ("elbow_flex", 46, 24, True, "short"),
        ("elbow_flex", 46, 31, True, "reached"),
        ("shoulder_lift", 45, 21, True, "short"),
        ("elbow_flex", 45, 20, True, "fault"),
        ("elbow_flex", 34, 11, True, "fault"),
        ("elbow_flex", 25, 1, True, "fault"),
        ("elbow_flex", 24, 14, True, "fault"),
        ("elbow_flex", 34, 0, True, "fault"),
        ("elbow_flex", 34, 14, False, "fault"),
        ("gripper", 34, 14, True, "fault"),
    ],
)
async def test_authorized_shortfall_boundaries(
    robot, motion_clock, monkeypatch, joint, distance, travel, authorized, expected
):
    await robot.engage()
    start = robot.state()["joints"][joint]["encoder"]
    task = robot.grant() if authorized else None
    write = robot._write

    async def follow(values):
        await write({joint: min(values[joint], start + travel)})

    monkeypatch.setattr(robot, "_write", follow)
    movement = move(robot, joint, robot._position(joint, start + distance), task)
    if expected == "reached":
        assert (await movement)["position"] == robot._position(joint, start + travel)
        assert robot.active_task_id == task
    else:
        with pytest.raises(RuntimeError, match="stopped short" if expected == "short" else "no progress"):
            await movement
        assert robot.active_task_id is None
        assert robot.state()["mode"] == ("fault" if expected == "fault" else "manual")
        assert motion_clock.monotonic() >= controller.TRACKING_TIMEOUT


@pytest.mark.parametrize("unstable", ["speed", "backslide", "oscillation"])
async def test_unstable_shortfall_remains_a_fault(robot, motion_clock, monkeypatch, unstable):
    await robot.engage()
    joint = "elbow_flex"
    start = robot.state()["joints"][joint]["encoder"]
    write = robot._write
    samples = 0

    async def sample(*args, **kwargs):
        nonlocal samples
        if joint in kwargs.get("moving_joints", ()):
            samples += 1
            if unstable == "speed":
                robot._joints[joint]["speed"] = 5
            retreat = samples > 5 and (unstable == "backslide" or (unstable == "oscillation" and samples % 2))
            await write({joint: start + min(6 * samples, 16) - int(retreat)})

    monkeypatch.setattr(robot, "_sample", sample)
    monkeypatch.setattr(robot, "_write", AsyncMock())
    with pytest.raises(RuntimeError, match="no progress"):
        await move(robot, joint, robot._position(joint, start + 34), robot.grant())
    assert samples > 6
    assert robot.state()["mode"] == "fault" and not robot.active_task_id


async def test_feedback_gap_during_single_move_stops_before_another_command(hardware, motion_clock):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    bus.calls.clear()
    read, now = bus.sync_read, motion_clock.monotonic

    def delayed(register, **kwargs):
        if bus.calls and register == "Present_Position":
            motion_clock.monotonic = lambda: now() + 0.3
        return read(register, **kwargs)

    bus.sync_read = delayed
    with pytest.raises(RuntimeError, match="feedback interrupted"):
        await move(arm, task_id=arm.grant())
    assert arm.state()["mode"] == "fault" and not arm.active_task_id
    assert len(bus.calls) == 2 and bus.calls[-1] == bus.raw
    assert set(bus.calls[0]) == {"elbow_flex"}


@pytest.mark.parametrize("motion", ["rest", "speed", "oscillating", "cancel"])
async def test_single_move_needs_stationary_window(hardware, motion_clock, monkeypatch, motion):
    arm, bus = hardware
    await arm.connect("mock", "so101")
    await arm.engage()
    read = bus.sync_read
    joint = "elbow_flex"
    samples = []
    goal = arm._encoder(joint, 2)

    def feedback(register, **kwargs):
        values = read(register, **kwargs)
        if bus.goals[joint] != goal:
            return values
        if register == "Present_Speed":
            samples.append(motion_clock.monotonic())
            if motion == "speed" or (motion == "rest" and len(samples) == 3):
                values[joint] = 7
        if register == "Present_Position" and motion == "oscillating":
            values[joint] -= len(samples) % 2
        return values

    monkeypatch.setattr(bus, "sync_read", feedback)
    moving = asyncio.create_task(move(arm, task_id=arm.grant()))
    if motion == "rest":
        result = await moving
        assert result["target_reached"] and samples[-1] - samples[3] >= controller.SETTLE_SECONDS
    elif motion == "cancel":
        async with asyncio.timeout(2):
            while len(samples) < 2:
                await asyncio.sleep(0)
        moving.cancel()
        with pytest.raises(asyncio.CancelledError):
            await moving
        assert not arm.active_task_id and bus.calls[-1] == bus.raw
    else:
        with pytest.raises(RuntimeError, match="timed out"):
            await moving
        assert len(samples) > 3 and arm.state()["mode"] == "fault"


@pytest.mark.parametrize("interrupt", ["stop", "cancel"])
async def test_task_can_start_directly_and_stop_mid_move(hardware, interrupt):
    arm, bus = hardware
    await arm.connect("test", "test")
    await arm.engage()
    task = arm.grant()
    movement = asyncio.create_task(move(arm, target=10, task_id=task))
    async with asyncio.timeout(2):
        while bus.raw["elbow_flex"] == 2000:
            await asyncio.sleep(0.01)
    if interrupt == "stop":
        await arm.stop("operator")
    else:
        movement.cancel()
    with pytest.raises(asyncio.CancelledError if interrupt == "cancel" else RuntimeError):
        await movement
    assert bus.calls[-1] == bus.raw and 2000 < bus.raw["elbow_flex"] < 2100
    assert not arm.active_task_id and arm.state()["mode"] == "manual"


@pytest.mark.parametrize(
    ("counts", "required", "tolerance"),
    [(1, "1 count", 2), (-20, "14 counts", 6), (24, "16 counts", 8), (-25, "17 counts", 8)],
)
async def test_precision_warning_explains_required_travel_and_margin(hardware, counts, required, tolerance):
    arm, bus = hardware
    await arm.connect("test", "test")
    joint = "shoulder_pan"
    target = arm._position(joint, bus.raw[joint] + counts)
    preview = await arm.preview_joint_move(joint, target, revision(arm))
    warning = preview["motion_warning"]
    assert f"at least {required} of travel" in warning
    assert f"within {tolerance} counts" in warning
    assert f"Margin = {tolerance} minus the largest of recent comparable errors" in warning
    assert ("too small to verify" in warning) == (abs(counts) <= controller.POSITION_TOLERANCE)
    assert preview["rejection_reason"] is None and bus.calls == ["connect"]


async def test_precision_advice_allows_preview_but_commit_rechecks_shortfalls(hardware):
    arm, bus = hardware
    await arm.connect("test", "test")
    await arm.engage()
    task = arm.grant()
    plans = MovePlans(arm)
    joint = "elbow_flex"
    before = bus.calls.copy()
    preview = plans.review(await arm.preview_joint_move(joint, -3, revision(arm)), task)
    assert preview["motion_warning"] and preview["rejection_reason"] is None
    plan = plans.get(task, preview["move_id"])
    arm._shortfalls[joint, False] = (preview["start_encoders"][joint], 23)
    with pytest.raises(controller.MoveRejected, match="23 counts short"):
        await plans.move(plan, task, group=False)
    assert plan["status"] == "rejected" and arm.active_task_id == task and bus.calls == before


@pytest.mark.parametrize("authorized", [True, False])
async def test_target_that_rounds_to_current_position_cannot_claim_travel(hardware, authorized):
    arm, bus = hardware
    await arm.connect("test", "test")
    await arm.engage()
    task = arm.grant() if authorized else None
    before = bus.calls.copy()
    preview = await arm.preview_joint_move("elbow_flex", 0.01, revision(arm))
    assert "rounds to the current position" in preview["rejection_reason"]
    assert preview["motion_warning"] is None
    assert MovePlans(arm).review(preview, task, inspector=not authorized)["move_id"] is None
    with pytest.raises(ValueError, match="No movement commanded.*current position"):
        await move(arm, target=0.01, task_id=task)
    if not authorized:
        assert arm.log.call_args.args[:3] == ("manual", "Move joint", "error")
        assert not arm.log.call_args.args[3]["commanded"]
    assert bus.calls == before
    assert arm.active_task_id == task
    assert not arm.state()["fault"] and not arm.state()["moving"]
    assert arm.motion_error is arm.last_grant_end is None


@pytest.fixture
def gripper_bus(hardware, motion_clock, monkeypatch):
    arm, bus = hardware
    bus.registers = {**controller.PROTECTIONS, "Present_Current": 6, "Present_Load": -18}
    read = bus.sync_read

    def telemetry(register, **kwargs):
        values = read(register, **kwargs)
        if register in bus.registers:
            if bus.registers[register] is None:
                del values["gripper"]
            else:
                values["gripper"] = bus.registers[register]
        return values

    monkeypatch.setattr(bus, "sync_read", telemetry)
    return arm, bus


async def _connect_and_calibrate_gripper(arm):
    await arm.connect("mock", "so101")
    await arm.engage()
    await arm.calibrate_gripper(revision(arm))


@pytest.mark.parametrize("reverse", [False, True])
async def test_calibration_records_two_empty_closes_and_reopens(gripper_bus, monkeypatch, reverse):
    arm, bus = gripper_bus
    bus.calibration["gripper"].drive_mode = int(reverse)
    await arm.connect("mock", "so101")
    await arm.engage()
    start = len(bus.calls)
    save = Mock(wraps=gripper.save_arm_reference)
    monkeypatch.setattr(gripper, "save_arm_reference", save)
    await arm.calibrate_gripper(revision(arm))
    opened, closed, final = (1200, 2800, 1300) if reverse else (2800, 1200, 2700)
    assert all(list(command) == ["gripper"] for command in bus.calls[start:])
    positions = [command["gripper"] for command in bus.calls[start:]]
    assert [p for p in positions if p in (opened, closed)] == [opened, closed, opened, closed]
    assert positions[-1] == final and not arm.motion_active
    expected = {"low": 10, "high": 90, "count": 2, "current": 6, "load": 18}
    save.assert_called_once_with("GRIPPER_REFERENCE", arm.gripper.identity, expected)
    assert arm.gripper.reference == expected and arm.state()["gripper_contact"]["ready"]


@pytest.mark.parametrize("failure", ["second close", "final reopen"])
async def test_failed_calibration_preserves_previous_reference(gripper_bus, monkeypatch, failure):
    arm, bus = gripper_bus
    await _connect_and_calibrate_gripper(arm)
    previous = arm.gripper.reference.copy()
    bus.calls.clear()
    bus.registers["Present_Current"] = 9
    travel = arm._travel

    async def interrupt(joint, target, *args, **kwargs):
        if failure == "second close" and target == 10 and bus.calls.count({"gripper": 1200}) == 1:
            bus.registers["Present_Load"] = 0
        if failure == "final reopen" and target == 85:
            await arm.stop("operator")
        await travel(joint, target, *args, **kwargs)

    monkeypatch.setattr(arm, "_travel", interrupt)
    error = "interrupted" if failure == "final reopen" else "Insufficient empty-close readings"
    with pytest.raises((ValueError, RuntimeError), match=error):
        await arm.calibrate_gripper(revision(arm))
    assert (
        arm.gripper.reference
        == gripper.load_arm_reference("GRIPPER_REFERENCE", arm.gripper.identity)
        == previous
    )
    assert bus.calls.count({"gripper": 1200}) == 2
    assert bus.raw["gripper"] == 1200 and not arm.motion_active
    assert arm.gripper.calibration is None


async def test_calibration_starts_near_open_and_uses_the_common_range(gripper_bus):
    arm, bus = gripper_bus
    bus.raw["gripper"] = 2790
    await arm.connect("mock", "so101")
    await arm.engage()
    start = len(bus.calls)
    await arm.calibrate_gripper(revision(arm))
    assert bus.calls[start]["gripper"] < 2790
    assert arm.gripper.reference["high"] == 89.5
    assert arm.gripper.close_issue(arm.state()["joints"]["gripper"]["position"], 15) is None


async def test_calibration_checks_effort_even_on_opening(gripper_bus):
    arm, bus = gripper_bus
    await arm.connect("mock", "so101")
    await arm.engage()
    bus.registers["Present_Current"] = bus.registers["Protection_Current"]
    with pytest.raises(RuntimeError, match="effort outside limits"):
        await arm.calibrate_gripper(revision(arm))
    assert bus.raw["gripper"] == 2000 and arm.state()["fault"]
    assert not arm.gripper.reference and arm.gripper.calibration is None


async def test_calibration_requires_current_manual_control(gripper_bus):
    arm, bus = gripper_bus
    await arm.connect("mock", "so101")
    await arm.engage()
    before = bus.calls.copy()
    with pytest.raises(RuntimeError, match="stale"):
        await arm.calibrate_gripper(revision(arm) - 1)
    task = arm.grant()
    with pytest.raises(RuntimeError, match="manual"):
        await arm.calibrate_gripper(revision(arm))
    assert arm.active_task_id == task and bus.calls == before


async def test_gripper_reference_requires_matching_tuning(gripper_bus):
    arm, _ = gripper_bus
    await _connect_and_calibrate_gripper(arm)
    await arm.release()
    for joint, p, previous, ready in (
        ("elbow_flex", 20, 16, True),
        ("gripper", 20, 16, False),
        ("gripper", 16, 20, True),
    ):
        await arm.disconnect()
        await tune(arm, joint, p, previous)
        await arm.connect("mock", "so101")
        assert arm.state()["gripper_contact"]["ready"] is ready


async def test_gripper_reference_reload_and_limits(gripper_bus):
    arm, bus = gripper_bus
    await _connect_and_calibrate_gripper(arm)
    await arm.release()
    await arm.disconnect()
    await arm.connect("mock", "so101")
    await arm.engage()
    status = arm.state()["gripper_contact"]
    assert status["ready"] and status["reference_count"] == 2
    assert (status["min_position"], status["max_position"]) == (10, 90)
    before = bus.calls.copy()
    for target in (9, 85, 95):
        with pytest.raises(ValueError, match="reference range"):
            await move(arm, "gripper", target, contact_mode="detect")
    assert bus.calls == before
    result = await move(arm, "gripper", 10, contact_mode="detect")
    assert result["target_reached"] and result["contact"] is None
    await arm.release()
    await arm.disconnect()
    bus.calibration["gripper"].drive_mode = 1
    await arm.connect("mock", "so101")
    assert arm.state()["gripper_contact"]["reference_count"] == 0


@pytest.mark.parametrize("invalid", [{"count": 1}, {"load": 250}, {"current": 250}])
async def test_invalid_gripper_reference_never_enables_contact(gripper_bus, invalid):
    arm, _ = gripper_bus
    await arm.connect("mock", "so101")
    gripper.save_arm_reference(
        "GRIPPER_REFERENCE",
        arm.gripper.identity,
        {"low": 10, "high": 90, "count": 2, "current": 6, "load": 18, **invalid},
    )
    await arm.disconnect()
    await arm.connect("mock", "so101")
    contact = arm.state()["gripper_contact"]
    assert not contact["ready"] and contact["reference_count"] == 0


@pytest.mark.parametrize("load", [-600, -250, 250, 600])
async def test_gripper_overload_cannot_become_empty_reference(gripper_bus, load):
    arm, bus = gripper_bus
    await arm.connect("mock", "so101")
    await arm.engage()
    bus.registers["Present_Load"] = load
    with pytest.raises(RuntimeError, match="effort outside limits"):
        await arm.calibrate_gripper(revision(arm))
    assert arm.state()["fault"] and not arm.gripper.reference
    assert not gripper.load_arm_reference("GRIPPER_REFERENCE", arm.gripper.identity)


@pytest.mark.parametrize("limit", [None, 0, 251])
async def test_gripper_reference_needs_verified_protection(gripper_bus, limit):
    arm, bus = gripper_bus
    bus.registers["Protection_Current"] = limit
    await arm.connect("mock", "so101")
    await arm.engage()
    before = bus.calls.copy()
    with pytest.raises(ValueError, match="protection"):
        await arm.calibrate_gripper(revision(arm))
    with pytest.raises(ValueError, match="protection"):
        await move(arm, "gripper", 35, contact_mode="detect")
    assert bus.calls == before and not arm.state()["gripper_contact"]["ready"]


@pytest.mark.parametrize("calibrate", [True, False])
@pytest.mark.parametrize("register", ["Overload_Torque", "P_Coefficient", "CW_Dead_Zone"])
async def test_gripper_reference_rechecks_servo_settings_before_closing(gripper_bus, calibrate, register):
    arm, bus = gripper_bus
    await _connect_and_calibrate_gripper(arm)
    bus.registers[register] = 20
    before = bus.calls.copy()
    with pytest.raises(ValueError, match="settings changed"):
        if calibrate:
            await arm.calibrate_gripper(revision(arm))
        else:
            await move(arm, "gripper", 35, contact_mode="detect")
    assert bus.calls == before and not arm.state()["gripper_contact"]["ready"]
    assert "gripper" not in arm.motor_tuning
    await arm.release()
    await arm.disconnect()
    await arm.connect("mock", "so101")
    assert "gripper" in arm.motor_tuning and not arm.state()["gripper_contact"]["ready"]


@pytest.mark.parametrize(
    "scenario,error",
    [
        ("contact", None),
        ("reversed", None),
        ("transient", "ambiguous"),
        ("stale", "feedback interrupted"),
        ("avoid", "no progress"),
        ("load only", "no progress"),
        ("current only", "no progress"),
        ("overcurrent", "effort outside limits"),
        ("overload", "effort outside limits"),
        ("hold overload", "effort outside limits"),
        ("drift", "hold unconfirmed"),
        ("unacknowledged", "hold targets unconfirmed"),
    ],
)
async def test_gripper_contact_requires_repeat_evidence_and_verified_hold(
    gripper_bus, monkeypatch, scenario, error
):
    arm, bus = gripper_bus
    reverse = scenario == "reversed"
    bus.calibration["gripper"].drive_mode = int(reverse)
    await _connect_and_calibrate_gripper(arm)
    await move(arm, "gripper", 50)
    direction = 1 if reverse else -1
    boundary = 2000 + direction * 100  # Obstruction at 45% opening
    write, read = bus.sync_write, bus.sync_read
    effort_samples = []

    def resist(register, values, **kwargs):
        write(register, values, **kwargs)
        if len(values) != 1:
            return
        goal = values["gripper"]
        if goal == boundary:
            bus.registers.update(Present_Current=6, Present_Load=-18)
            if scenario == "hold overload":
                bus.registers["Present_Load"] = 250
            if scenario == "drift":
                bus.raw["gripper"] += 4
            if scenario == "unacknowledged":
                bus.goals["gripper"] += 4
        elif (goal - boundary) * direction > 0:
            bus.raw["gripper"] = boundary
            if scenario != "load only":
                bus.registers["Present_Current"] = 250 if scenario == "overcurrent" else 12
            if scenario != "current only":
                bus.registers["Present_Load"] = -600 if scenario == "overload" else -46

    def observe(register, **kwargs):
        values = read(register, **kwargs)
        if register == "Present_Current" and bus.raw["gripper"] != bus.goals["gripper"]:
            effort_samples.append(bus.goals["gripper"])
            if scenario == "transient":
                bus.registers["Present_Current"] = 6
        return values

    monkeypatch.setattr(bus, "sync_write", resist)
    monkeypatch.setattr(bus, "sync_read", observe)
    if scenario == "stale":
        now = controller.time.monotonic
        monkeypatch.setattr(controller.time, "monotonic", lambda: now() + (0.3 if effort_samples else 0))
    task = arm.grant()
    mode = "avoid" if scenario == "avoid" else "detect"
    close = move(arm, "gripper", 35, task, mode)
    if error:
        with pytest.raises(RuntimeError, match=error):
            await close
        assert arm.state()["mode"] == "fault" and not arm.active_task_id
        assert arm.gripper.history[0]["outcome"] == "interrupted"
    else:
        result = await close
        assert not result["target_reached"] and result["outcome"] == "contact_detected"
        assert result["contact"]["position_hold_verified"] and result["position"] == 45
        assert (result["contact"]["current"], result["contact"]["load"]) == (12, -46)
        assert effort_samples == [bus.calls[-2]["gripper"]] * 2
        assert bus.calls[-1] == {"gripper": boundary} and arm.active_task_id == task
        targets = {"wrist_roll": 5, "shoulder_pan": -3}
        # A rejected close cannot clear the previous contact
        before = bus.calls.copy()
        for mode in ("avoid", "detect"):
            with pytest.raises(ValueError, match="No movement commanded.*Contact detected"):
                await move(arm, "gripper", 40, task, mode)
            assert bus.calls == before and arm.active_task_id == task
            assert arm.state()["gripper_contact"]["contact_latched"]
        with pytest.raises(ValueError, match="current position"):
            await move(arm, "gripper", 45, task)
        with pytest.raises(ValueError, match="Release the object"):
            await arm.preview_joint_group(targets, revision(arm))
        await move(arm, "gripper", 50, task)
        assert not arm.state()["gripper_contact"]["contact_latched"]
        assert (await arm.preview_joint_group(targets, revision(arm)))["targets"] == targets


async def test_simulated_contact_latch_requires_verified_opening(robot, motion_clock):
    await robot.engage()
    task = robot.grant()
    await move(robot, "gripper", 25, task, "detect")
    for mode in ("avoid", "detect"):
        denied = await robot.preview_joint_move("gripper", 25, revision(robot), contact_mode=mode)
        assert "Contact detected" in denied["rejection_reason"]
        assert MovePlans(robot).review(denied, task)["move_id"] is None
        with pytest.raises(ValueError, match="No movement commanded"):
            await move(robot, "gripper", 25, task, mode)
        assert robot.state()["joints"]["gripper"]["position"] == 30
        assert robot.state()["gripper_contact"]["contact_latched"]
    with pytest.raises(ValueError, match="Release the object"):
        await robot.preview_joint_group({"gripper": 25, "wrist_flex": 5}, revision(robot))
    await move(robot, "gripper", 33, task)
    assert not robot.state()["gripper_contact"]["contact_latched"]


async def test_stop_during_contact_hold_never_completes_the_action(robot, motion_clock, monkeypatch):
    await robot.engage()
    task = robot.grant()
    started = asyncio.Event()
    check = robot._verify_contact_hold

    async def verify(*args):
        started.set()
        await check(*args)

    monkeypatch.setattr(robot, "_verify_contact_hold", verify)
    moving = asyncio.create_task(robot.move("gripper", 20, revision(robot), task, "detect"))
    await asyncio.wait_for(started.wait(), timeout=2)
    await robot.stop("Operator stop")
    with pytest.raises(RuntimeError, match="interrupted"):
        await moving
    assert robot.gripper.history[0]["outcome"] == "interrupted"
    assert robot.last_grant_end["reason"] == "Operator stop"
    assert not robot.state()["fault"] and not robot.active_task_id


async def test_manual_gripper_moves_only_update_recent_history(gripper_bus):
    arm, _ = gripper_bus
    await arm.connect("mock", "so101")
    await arm.engage()
    for target in (35, 50) * 4:
        await move(arm, "gripper", target)
    assert [row["target"] for row in arm.gripper.history] == [50, 35] * 3
    assert not arm.state()["gripper_contact"]["ready"]
    assert not gripper.load_arm_reference("GRIPPER_REFERENCE", arm.gripper.identity)


async def test_contact_cannot_be_confirmed_if_the_motor_catches_up():
    run = controller.GripperRun(10, controller.GripperFeedback(True), "detect")
    info = {"encoder": 100, "current": 5, "load": -8, "speed": 0}
    assert not run.contact(info, lag=2, travel=5)
    with pytest.raises(RuntimeError, match="ambiguous"):
        run.contact({**info, "encoder": 98}, lag=0, travel=7)
