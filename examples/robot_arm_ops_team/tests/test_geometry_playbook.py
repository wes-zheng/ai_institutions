import random
import sys

import pytest

import kinematics
from controller import JOINTS


@pytest.fixture(scope="module")
def example(playbook_example):
    return playbook_example("geometry")


def test_geometry_without_image_dependencies(playbook_example, monkeypatch):
    monkeypatch.setitem(sys.modules, "PIL", None)
    reference = playbook_example("geometry")
    assert reference.rank_previews({"hold": (0, 0)}) == ["hold"]


def test_rank_previews_scores_only_known_options_by_the_current_objective(example):
    options = {"hold": (2, 3), "unfold": (7, 9), "uncertain": None, "wide": (-1, 12)}
    assert example.rank_previews(options) == ["unfold", "hold", "wide"]
    assert example.rank_previews(options, alignment=True) == ["hold", "unfold", "wide"]
    assert example.rank_previews({"hold": (-2, 1), "move": (-1, 2)}, alignment=True) == ["hold", "move"]
    assert example.rank_previews({"unknown": None}) == []
    for invalid in ((2, 1), (0, float("nan")), (False, 1)):
        with pytest.raises(ValueError):
            example.rank_previews({"unknown": invalid})


def test_unknown_approach_distance_still_allows_comparison_of_recovered_travel(example):
    distance_mm = {"hold": (8, 10), "approach": (6, 12), "reposition": None}
    travel_deg = {"hold": (2, 3), "approach": (0, 1), "reposition": (8, 10)}
    assert example.rank_previews(distance_mm, alignment=True) == ["hold", "approach"]
    assert example.rank_previews(travel_deg) == ["reposition", "hold", "approach"]


@pytest.mark.asyncio
async def test_rank_tip_height_differences_from_read_only_previews(example, station, mcp_client):
    await station.controller.engage()
    station.events.clear()
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        roll = {"joint": "wrist_roll", "target": 30}
        preview = await client.call(
            "preview_joint_move",
            **roll,
            state_revision=state["state_revision"],
            compare_landmark="both_tips",
            compare=[[roll], [roll | {"shortfall_counts": 12}]],
        )
        tips = state["arm_landmarks_mm"]
        start = tips["fixed_tip"]["z"] - tips["moving_tip"]["z"]
        differences = []
        for (step,) in preview["comparisons"]:
            delta = step["tip_displacements_mm"]
            differences.append(start + delta["fixed_tip"]["z"] - delta["moving_tip"]["z"])
        end = preview["predicted_arm_landmarks_mm"]
        assert differences[0] == pytest.approx(end["fixed_tip"]["z"] - end["moving_tip"]["z"], abs=0.02)
        assert differences[0] != differences[1]
        ranges = {"hold": (start, start), "roll": sorted(differences)}
        assert example.rank_previews(ranges, alignment=True) == ["roll", "hold"]
        assert preview["move_id"] is None
        assert await client.call("get_robot_state") == state


@pytest.mark.asyncio
async def test_free_elevation_avoids_blocking_useful_wrist_travel(example, station):
    await station.controller.engage()
    state = station.robot_state()
    revision = state["state_revision"]
    held = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_roll")
    start = [state["joints"][name]["position"] for name in JOINTS]
    tilted = [*start[:3], start[3] + 10, *start[4:]]
    old, new = example.geometry(start)[0], example.geometry(tilted)[0]
    delta = tuple(b - a for a, b in zip(old, new, strict=True))
    free_error, free = example.compare(state, revision, delta, hold=held)
    level_error, level = example.compare(state, revision, delta, 0, hold=held)
    assert free_error < level_error
    assert free[3] > start[3] and level[3] == start[3]


def test_reference_matches_dashboard_and_robot_axes(example):
    assert tuple(example.links) == JOINTS
    for name, matrix, _ in kinematics._link_boxes():
        columns = tuple(value for i, value in enumerate(matrix[:12]) if i % 4 < 3)
        assert example.links[name] == pytest.approx((*columns, *(1000 * x for x in matrix[12:15])), abs=1e-12)

    rng = random.Random(0)
    poses = [(0, 0, 0, 0, 0, 0), (0, 0, 0, 90, -180, 100)]
    for _ in range(256):
        angles = [rng.uniform(-limit, limit) for limit in (115, 100, 95, 100, 175)]
        poses.append((*angles, rng.uniform(0, 100)))
    for pose in poses:
        joints = {joint: {"position": x} for joint, x in zip(JOINTS, pose, strict=True)}
        tips = kinematics.estimate_arm_landmarks_mm(joints)
        _, axes = kinematics.estimate_gripper_pose(joints)
        fixed, moving, approach, opening, elevation = example.geometry(pose)
        assert fixed == pytest.approx(tuple(tips["fixed_tip"].values()), abs=0.51)
        assert moving == pytest.approx(tuple(tips["moving_tip"].values()), abs=0.51)
        assert approach == pytest.approx(tuple(axes["approach"].values()), abs=1e-5)
        assert opening == pytest.approx(tuple(axes["jaw_opening"].values()), abs=1e-5)
        assert elevation == pytest.approx(axes["elevation_deg"], abs=0.01)


@pytest.mark.asyncio
async def test_changed_goal_reranks_without_authorizing_or_moving(example, station, mcp_client):
    await station.controller.engage()
    station.events.clear()
    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        revision = state["state_revision"]
        error, level = example.compare(state, revision, (0, 0, -12), 0)
        tilted_error, tilted = example.compare(state, revision, (0, 0, -12), -5)
        assert error < 1 and tilted_error < 4
        assert example.geometry(level)[-1] - example.geometry(tilted)[-1] == pytest.approx(5, abs=0.01)
        targets = {
            name: x for name, x in zip(JOINTS, level, strict=True) if x != state["joints"][name]["position"]
        }
        plan = await client.call("preview_joint_group", targets=targets, state_revision=revision)
        assert await client.call("get_robot_state") == state
    assert not plan["preview"]["collision_checked"]
    assert plan["move_id"] is None and station.controller.active_task_id is None
    assert {e["action"] for e in station.events} == {"get_robot_state", "preview_joint_group"}


@pytest.mark.asyncio
async def test_refine_wrist_without_changing_disputed_links(example, station):
    await station.controller.engage()
    state = station.robot_state()
    args = (state, state["state_revision"], (0, 0, -12))
    start = tuple(state["joints"][j]["position"] for j in JOINTS)
    # All three passes are needed to find 23° from a 20° grid
    held = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_roll")
    _, pose = example.compare(*args, -23, hold=held)
    assert pose == pytest.approx((*start[:3], start[3] + 23, *start[4:]))
    state["joints"]["wrist_flex"]["max"] = start[3] + 22
    assert example.compare(*args, -23, hold=held) is None


@pytest.mark.asyncio
async def test_sample_honors_calibration_and_can_have_no_match(example, station):
    await station.controller.engage()
    state = station.robot_state()
    args = (state, state["state_revision"], (0, 0, -12))
    for joint in state["joints"].values():
        joint["max"] = joint["min"] = joint["position"]
    assert example.compare(*args, -5) is None
    error, baseline = example.compare(*args, 0)
    assert error == pytest.approx(12)
    assert baseline == tuple(state["joints"][j]["position"] for j in JOINTS)
    with pytest.raises(ValueError, match="held"):
        example.compare(*args, 0, hold=("elbow",))
    state["joints"]["wrist_flex"]["max"] -= 1
    with pytest.raises(ValueError, match="calibration"):
        example.compare(*args, 0)


@pytest.mark.asyncio
async def test_discard_stale_incomplete_or_inconsistent_inputs(example, station):
    await station.controller.engage()
    state = station.robot_state()
    revision = state["state_revision"]

    def check(snapshot):
        return example.compare(snapshot, revision, (0, 0, -12), 0)

    for change in ({"state_revision": revision + 1}, {"readings_stale": True}, {"moving": True}):
        with pytest.raises(ValueError, match="fresh"):
            check(state | change)
    state["joints"]["shoulder_pan"]["speed"] = 1
    with pytest.raises(ValueError, match="fresh"):
        check(state)
    state["joints"]["shoulder_pan"]["speed"] = 0
    axes = state["gripper_orientation"]
    with pytest.raises(ValueError, match="disagree"):
        check(state | {"gripper_orientation": axes | {"approach": axes["jaw_opening"]}})
    for position in (None, float("nan"), 45):
        state["joints"]["wrist_roll"]["position"] = position
        with pytest.raises(ValueError):
            check(state)
