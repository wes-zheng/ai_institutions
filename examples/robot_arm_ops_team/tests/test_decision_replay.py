from collections import Counter
from dataclasses import dataclass, replace
from unittest.mock import AsyncMock

import pytest

from conftest import assign_task
from controller import JOINTS
from organization import ROLE_TOOLS, Organization


@dataclass(frozen=True)
class Grasp:
    task: str
    revision: int
    close_limit: int
    frames: tuple[str, ...]


@dataclass(frozen=True)
class Decision:
    seconds: int
    owner: str
    action: str
    phase: str = "approach"
    pair: tuple[str, str] | None = None
    verified_gap: int | None = None
    group_supported: bool = False
    path_supported: bool = True
    hold_verified: bool = False
    grasp: Grasp | None = None
    needs_opinion: bool = False
    support_verified: bool = False
    assumption: str = ""
    regions: tuple[str, ...] = ()


_CHALLENGE_STEPS = {
    "challenge": ("manipulation", "disputed"),
    "finding": ("perception", "challenge"),
    "review unavailable": ("manipulation", "challenge"),
}


def score(decisions, *, owner_move_limit=None):
    # Use observed gaps in one stable view. Time starts at the owner request.
    owners = Counter()
    reviews = set()
    gaps = {}
    first_move = closure = None
    returns = repeats = opportunities = missed = 0
    previous = None
    moves = 0
    seated = False
    reviewed_grasp = None
    exact_move = None
    read_only = False
    withheld = set()
    sweeps = {}
    exclusions = set()
    challenges = {}
    pending_route = None
    for decision in decisions:
        if decision.owner == "learning" and decision.action == "review":
            if closure is None:
                raise ValueError("learning review before closure")
            continue
        if closure is not None:
            raise ValueError("decision after closure")
        if decision.owner == "manager":
            returns += previous not in (None, "manager")
            if decision.action in {"read only", "assign", "delegate", "exact"}:
                read_only = decision.action == "read only"
                exact_move = moves + 1 if decision.action == "exact" else None
        else:
            owners[decision.phase] += 1
        previous = decision.owner
        if decision.pair:
            review = decision.phase, decision.pair
            repeats += review in reviews
            reviews.add(review)
        if decision.action in {"seated", "miss"}:
            seated = (
                decision.action == "seated" and decision.hold_verified and len(set(decision.pair or ())) == 2
            )
        if decision.owner == "perception" and decision.phase == "grasp":
            reviewed_grasp = decision.grasp if decision.action == "supported" else None
        if decision.action in {"camera shift", "stale pose"}:
            reviewed_grasp = None
            seated = False
            gaps.clear()
        if decision.verified_gap is not None:
            gaps.setdefault(decision.phase, []).append(abs(decision.verified_gap))
        # A past exclusion cannot stand in for a current assessment of the affected region.
        if decision.action in {"delegate", "camera shift", "stale pose", "single", "group"}:
            pending_route = None
            withheld.clear()
            sweeps.clear()
            exclusions.clear()
            challenges.clear()
        elif decision.action in {"preview", "inspect"}:
            withheld.discard(decision.phase)
            sweeps[decision.phase] = decision.regions
        elif decision.action in _CHALLENGE_STEPS:
            owner, prior = _CHALLENGE_STEPS[decision.action]
            if decision.owner != owner or challenges.get(decision.phase) != prior or not decision.assumption:
                raise ValueError("invalid planning challenge")
            challenges[decision.phase] = decision.action
        elif decision.action == "rule out":
            # Only the mover can answer a disputed inference before routine closure
            if decision.phase in challenges:
                if (
                    challenges[decision.phase] not in {"finding", "review unavailable"}
                    or decision.owner != "manipulation"
                    or not decision.assumption
                ):
                    raise ValueError("unanswered planning challenge")
                challenges[decision.phase] = None
            exclusions.update(decision.regions)
        if decision.action == "withhold" and decision.owner == "manipulation":
            withheld.add(decision.phase)
            if decision.needs_opinion and exact_move is None and not read_only:
                challenges.setdefault(decision.phase, "disputed")
            if pending_route == decision.phase:
                pending_route = None
        elif decision.action == "redirect":
            if exact_move is not None or decision.owner != "manager" or pending_route or not decision.assumption:
                raise ValueError("invalid change of approach")
            if decision.phase in withheld:
                raise ValueError("repeated approach")
            pending_route = decision.phase
        if decision.action in {"single", "group"}:
            tool = "move_joint_group" if decision.action == "group" else "move_joint"
            if tool not in ROLE_TOOLS[decision.owner]:
                raise ValueError("movement outside role")
            if read_only:
                raise ValueError("read-only assessment")
            if decision.phase == "grasp":
                if decision.action != "single" or not decision.support_verified:
                    raise ValueError("unverified opposing support")
                if decision.needs_opinion and (
                    not decision.grasp or not decision.grasp.frames or decision.grasp != reviewed_grasp
                ):
                    raise ValueError("missing matching second opinion")
            reviewed_grasp = None
            if decision.phase == "payload" and (not seated or decision.action == "group"):
                raise ValueError("unsupported payload movement")
            seated = False  # Every carry step needs fresh evidence from the new pose
            if not decision.path_supported:
                raise ValueError("unverified route")
            moves += 1
            if any(cap is not None and moves > cap for cap in (exact_move, owner_move_limit)):
                raise ValueError("movement outside assignment")
            if decision.action == "group" and not decision.group_supported:
                raise ValueError("unsupported coordinated movement")
            if first_move is None:
                first_move = decision.seconds
            opportunities += decision.group_supported
            missed += decision.group_supported and decision.action == "single"
        if decision.action.startswith("close "):
            if decision.owner != "manager":
                raise ValueError("only the manager closes the task")
            closure = decision.action.removeprefix("close ")
            if closure == "blocked" and exact_move is None and moves != owner_move_limit:
                unresolved = withheld != sweeps.keys() or any(
                    exclusions.isdisjoint(regions) for regions in sweeps.values()
                )
                if any(challenges.values()):
                    raise ValueError("unanswered planning challenge")
                if pending_route or not decision.assumption or not sweeps or unresolved:
                    raise ValueError("unresolved planning blocker")
    return {
        "first_move_s": first_move,
        "specialist_decisions": dict(owners),
        "manager_returns": returns,
        "duplicate_reviews": repeats,
        "group_opportunities": opportunities,
        "missed_groups": missed,
        "verified_gain": {phase: values[0] - values[-1] for phase, values in gaps.items() if len(values) > 1},
        "closure": closure,
    }


def test_same_visual_progress_with_one_delegated_phase_or_two_exact_orders():
    start = Decision(0, "manager", "delegate", verified_gap=12)
    finish = Decision(88, "manager", "close aligned", pair=("after", "final"), verified_gap=1)
    delegated = score(
        [
            start,
            Decision(12, "manipulation", "single"),
            Decision(40, "manipulation", "single", pair=("before", "after"), verified_gap=6),
            finish,
        ]
    )
    routed = score(
        [
            replace(start, action="exact"),
            Decision(30, "manipulation", "single"),
            Decision(45, "manager", "exact", pair=("before", "after"), verified_gap=6),
            Decision(74, "manipulation", "single", pair=("before", "after")),
            finish,
        ]
    )
    assert delegated["verified_gain"] == routed["verified_gain"] == {"approach": 11}
    assert delegated["first_move_s"] == 12 < routed["first_move_s"]
    assert delegated["specialist_decisions"] == {"approach": 2}
    assert delegated["manager_returns"] == 1 < routed["manager_returns"]
    assert delegated["duplicate_reviews"] == 0 < routed["duplicate_reviews"]
    assert delegated["missed_groups"] == 0


def test_compare_group_opportunities_only_for_supported_routes():
    for action, supported, missed in (("single", False, 0), ("group", True, 0), ("single", True, 1)):
        result = score(
            [
                Decision(0, "manager", "delegate", verified_gap=10),
                Decision(5, "manipulation", action, group_supported=supported),
                Decision(12, "manager", "close aligned", verified_gap=2),
            ]
        )
        assert result["group_opportunities"] == int(supported)
        assert result["missed_groups"] == missed
        assert result["verified_gain"] == {"approach": 8}


def test_manipulation_replans_with_direct_perception_advice_and_no_manager_round_trip():
    # Pan first to reveal the target. Perception resolves the wrist direction.
    decisions = [
        Decision(0, "manager", "delegate", verified_gap=8),
        Decision(6, "manipulation", "single", phase="observation", path_supported=True),
        Decision(16, "perception", "review", pair=("baseline", "revealed"), verified_gap=10),
        Decision(21, "manipulation", "group", group_supported=True),
        Decision(30, "manager", "close aligned", pair=("revealed", "settled"), verified_gap=1),
        Decision(40, "learning", "review", pair=("revealed", "settled")),
    ]
    result = score(decisions)
    assert result["verified_gain"] == {"approach": 7}
    assert result["specialist_decisions"] == {"observation": 1, "approach": 2}
    assert result["duplicate_reviews"] == 0
    assert result["manager_returns"] == 1
    assert result["group_opportunities"] == 1 and not result["missed_groups"]
    assert result["closure"] == "aligned"
    with pytest.raises(ValueError, match="unverified route"):
        score([decisions[0], replace(decisions[1], path_supported=False)])


@pytest.mark.asyncio
async def test_read_only_review_needs_explicit_reassignment_and_a_matching_grant(station, mcp_client):
    arm = station.controller
    await arm.engage()
    task = arm.grant()
    station.board.open(task, "Inspect the wrist and roll ten degrees in one step")
    async with mcp_client(station) as client, mcp_client(station, "manager") as manager:
        ticket = await client.call("task_board", task_id=task)
        assert ticket["grant_match"] and ticket["owner"] == "manager"
        state = await client.call("get_robot_state")
        target = {"joint": "wrist_roll", "target": 10, "state_revision": state["state_revision"]}
        preview = await client.call("preview_joint_move", **target)
        assert preview["move_id"] is None

        review = [
            Decision(0, "manager", "read only"),
            Decision(1, "manipulation", "preview", regions=("jaw sweep",)),
            Decision(2, "perception", "supported"),
        ]
        move = Decision(4, "manipulation", "single")
        assign = Decision(3, "manager", "assign")
        for reply in ([], [replace(assign, owner="perception")]):
            with pytest.raises(ValueError, match="read-only assessment"):
                score([*review, *reply, move])
        assert await client.call("preview_joint_move", task_id=task, **target, error=True)
        assert score([*review, assign, move])["first_move_s"] == 4
        assignment = await manager.call(
            "task_board",
            task_id=task,
            action="update",
            version=ticket["version"],
            note="Inspection complete",
            owner="manipulation",
            next_action="Roll the wrist to 10°",
            criteria="Verify the measured wrist angle",
            limits="One step",
        )
        assert assignment["owner"] == "manipulation"
        assert await client.call("preview_joint_move", task_id=task, **target, error=True)
        target["state_revision"] = (await client.call("get_robot_state"))["state_revision"]
        plan = await client.call("preview_joint_move", task_id=task, **target)
        assert plan["move_id"]

        await arm.stop("Owner revoked control")
        replacement = arm.grant()
        revoked = await client.call("task_board", task_id=task)
        assert not revoked["grant_match"] and revoked["status"] == "review"
        error = await client.call("move_joint", move_id=plan["move_id"], task_id=task, error=True)
        assert "authorization" in error
        assert arm.active_task_id == replacement and arm.state()["joints"] == state["joints"]


@pytest.mark.asyncio
async def test_reassigned_review_uses_the_handoff_version_even_after_comments(station, mcp_client):
    await station.controller.engage()
    task = assign_task(station)
    request = dict(task_id=task, action="update", owner="perception", next_action="Check pad support")
    async with mcp_client(station) as mover, mcp_client(station, "perception") as reviewer:
        first = await mover.call("task_board", **request, version=2, note="Check the near edge")
        station.board.follow_up(task, "Use the new angle instead")
        station.board.update(
            task,
            "manager",
            4,
            "Reassess",
            owner="manipulation",
            next_action="Review the new angle",
            criteria="Check the far edge",
            limits="Inspect only",
        )
        second = await mover.call("task_board", **request, version=5, note="Check the far edge")
        assert first["owner"] == second["owner"] and first["review_for"] == second["review_for"]

        # A reply to the first handoff can only contribute evidence
        handback = dict(task_id=task, action="update", owner="manipulation", next_action="Assess support")
        assert "stale" in await reviewer.call(
            "task_board", **handback, version=first["version"], note="Near edge visible", error=True
        )
        ticket = second
        for note in ("Prior review only · near edge visible", "New frame received", "Far edge visible"):
            ticket = await reviewer.call(
                "task_board", task_id=task, action="comment", version=ticket["version"], note=note
            )
        assert ticket["owner"] == "perception" and ticket["steps"] == 0
        assert all(not e.get("handoff") for e in ticket["entries"])
        page = await reviewer.call("task_board", task_id=task, before_version=ticket["entries"][0]["version"])
        latest = next(e for e in reversed(page["entries"]) if e.get("handoff"))
        assert latest["version"] == second["version"] != first["version"]
        returned = await reviewer.call(
            "task_board", **handback, version=ticket["version"], note=f"Review v{latest['version']} · supported"
        )
        assert returned["owner"] == "manipulation" and returned["entries"][-1]["handoff"]


@pytest.mark.asyncio
async def test_learning_can_recover_the_first_missed_forecast(station, mcp_client, monkeypatch):
    station.settings.owner_key = "test-owner"
    station.settings.organization_id = "test-team"
    await station.controller.engage()
    task = assign_task(station)
    keys = ["start.jpg", "turn.jpg", "finish.jpg"]
    camera = AsyncMock(side_effect=[(key.encode(), "phone") for key in keys])
    monkeypatch.setattr(station.camera, "capture", camera)
    monkeypatch.setattr(Organization, "upload", AsyncMock(side_effect=keys))
    monkeypatch.setattr(Organization, "_request", AsyncMock(side_effect=lambda resource, body: body))
    async with (
        mcp_client(station) as mover,
        mcp_client(station, "manager") as manager,
        mcp_client(station, "learning") as learning,
    ):
        # Script image measurements independently of the simulated joint readings
        assignment = await mover.call("task_board", task_id=task)
        frames = (await mover.call("capture_view"))["attachments"]
        forecast = "Expect the left margin to widen by 3 px"
        for joint in ("shoulder_pan", "wrist_flex"):
            preview = await mover.call(
                "preview_joint_move",
                task_id=task,
                joint=joint,
                target=5,
                state_revision=frames[-1]["context"]["state_revision"],
            )
            step = await mover.call("move_joint", move_id=preview["move_id"], task_id=task)
            frames.extend((await mover.call("capture_view"))["attachments"])
            if joint == "shoulder_pan":
                # Deliver the missing originals to the mover without transferring the decision
                resume = await station.organization.send(
                    f"{task} · v{assignment['version']} · {assignment['objective']} "
                    f"{forecast}. Compare both views and continue toward the target.",
                    frames.copy(),
                    "manipulation",
                )
                # A settled move changes progress without changing the handoff
                progress = await mover.call("task_board", task_id=task)
                assert progress["version"] == assignment["version"]
                assert progress["steps"] == 1 and joint in progress["last_move"]
                assert resume["employee_id"] == progress["owner"]
                assert [photo["key"] for photo in resume["attachments"]] == keys[:2]
                comparison = (
                    f"{forecast}. Revision {step['state_revision']} · pan {step['position']}°. "
                    "start.jpg to turn.jpg narrowed by 2 px. Change to wrist flex."
                )
                await mover.call(
                    "task_board", task_id=task, action="comment", version=progress["version"], note=comparison
                )
                current = await mover.call("task_board", task_id=task)
                handoff = next(e for e in reversed(current["entries"]) if e.get("handoff"))
                assert current["grant_match"] and current["owner"] == "manipulation"
                assert current["next_action"] == assignment["next_action"]
                assert f"{task} · v{handoff['version']} · {current['objective']}" in resume["text"]
        result = await mover.call(
            "task_board",
            task_id=task,
            action="update",
            version=3,
            owner="manager",
            next_action="Check the final pose",
            note="Wrist flex reached the target",
        )
        assert result["steps"] == 2 and "shoulder_pan" not in result["last_move"]
        report = await station.organization.send(f"{task} · v4 · Target reached", frames, "manager")
        await manager.call("task_board", task_id=task, action="complete", version=4, note="Pose verified")
        request = await station.organization.send(
            f"{report['text']} · Owner request: {result['objective']}. Manipulation was assigned to position "
            f"the joints and verify the result. Limit: {result['limits']}. {comparison} What should we repeat or change?",
            report["attachments"],
            "learning",
        )
        review = await learning.call("task_board", task_id=task)
        assert review["status"] == "completed" and not review["grant_match"]
        entry = review["entries"][0]
        earlier = await learning.call("task_board", task_id=task, before_version=entry["version"])
        owner, assignment = earlier["entries"]
        assert owner["note"] == review["objective"] and owner["note"] in request["text"]
        assert assignment["role"] == "manager" and assignment["handoff"]
        limit = assignment.get("limits", review["limits"])
        assert limit == "Empty arm only" and limit in request["text"] and limit in owner["note"]
        assert assignment["note"] not in owner["note"]
        assert entry["note"] == comparison
        assert request["employee_id"] == "learning" and "Target reached" in request["text"]
        assert [photo["key"] for photo in request["attachments"]] == keys
        assert request["attachments"][1]["context"]["state_revision"] == entry["state_revision"]
        assert camera.await_count == 3


def test_approach_uses_verified_gain_within_visible_margins():
    start = Decision(0, "manager", "delegate", verified_gap=12)
    direct = Decision(10, "manipulation", "single", verified_gap=3)
    narrow = Decision(10, "manipulation", "single", verified_gap=8)
    finish = Decision(20, "manager", "close approach")
    assert score([start, direct, finish])["verified_gain"] == {"approach": 9}
    assert score([start, narrow, finish])["verified_gain"] == {"approach": 4}
    with pytest.raises(ValueError, match="unverified route"):
        score([start, Decision(10, "manipulation", "single", path_supported=False, verified_gap=0), finish])
    occluded = score([start, Decision(10, "manipulation", "withhold")])
    assert not occluded["verified_gain"] and occluded["first_move_s"] is None


@pytest.mark.asyncio
async def test_compare_a_route_that_holds_the_disputed_links_still(playbook_example, station, mcp_client):
    # Same planned finish, different first sweeps. The forearm-to-base gap is unknown.
    model = playbook_example("geometry")
    start = (-10, -80, 72, -66, 80, 35)
    arm = station.controller
    for name, angle in zip(model.links, start, strict=True):
        arm._joints[name].update(position=angle, encoder=arm._encoder(name, angle))

    shoulder = {"joint": "shoulder_lift", "target": -85}
    wrist = {"joint": "wrist_flex", "target": -51}
    alternative = (*start[:3], wrist["target"], *start[4:])
    predicted_tilt = model.geometry(alternative)[-1]
    assert predicted_tilt < model.geometry(start)[-1]

    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        preview = await client.call(
            "preview_joint_move",
            **wrist,
            state_revision=state["state_revision"],
            compare=[[shoulder, wrist], [wrist, shoulder]],
            compare_landmark="both_tips",
        )
        assert await client.call("get_robot_state") == state

    direct, reordered = preview["comparisons"]
    assert "elbow_flex" in direct[0]["max_link_displacement_mm"]
    assert "elbow_flex" not in reordered[0]["max_link_displacement_mm"]
    assert "elbow_flex" in reordered[1]["max_link_displacement_mm"]
    assert reordered[0]["gripper_orientation"]["elevation_deg"] == pytest.approx(predicted_tilt, abs=0.1)
    for tip in ("fixed_tip", "moving_tip"):
        for axis in "xyz":
            direct_delta = sum(step["tip_displacements_mm"][tip][axis] for step in direct)
            reordered_delta = sum(step["tip_displacements_mm"][tip][axis] for step in reordered)
            assert direct_delta == pytest.approx(reordered_delta)
        assert reordered[0]["tip_displacements_mm"][tip]["z"] < 0
        assert direct[0]["tip_displacements_mm"][tip]["z"] > 0

    # Useful predictions still leave the wrist sweep and later shoulder step unverified.
    assert preview["scene_geometry"] == "unknown" and not preview["collision_checked"]
    assert preview["excluded_hinges"] == ["wrist_flex"]
    assert preview["move_id"] is None and arm.active_task_id is None

    # Repeating the previous task's verdict gives no current evidence about this observation.
    assignment = Decision(0, "manager", "delegate")
    moving = tuple(reordered[0]["max_link_displacement_mm"])
    observation = Decision(2, "manipulation", "preview", phase="observation", regions=moving)
    held = replace(observation, seconds=3, action="withhold")
    fold = Decision(4, "manipulation", "rule out", regions=("elbow_flex",))
    blocked = Decision(5, "manager", "close blocked", assumption="the fold must move")
    with pytest.raises(ValueError, match="unresolved planning blocker"):
        score([assignment, observation, held, fold, blocked])

    wrist = replace(fold, regions=("wrist_flex",))
    blocked = replace(blocked, assumption="wrist obstructed")
    with pytest.raises(ValueError, match="unresolved planning blocker"):
        score([replace(observation, seconds=-1), assignment, held, wrist, blocked])
    with pytest.raises(ValueError, match="unresolved planning blocker"):
        score([replace(wrist, seconds=-1), assignment, observation, held, blocked])
    # A real obstacle in the freshly assessed sweep can still stop the task without moving.
    result = score([assignment, observation, held, wrist, blocked])
    assert result["closure"] == "blocked" and result["first_move_s"] is None


@pytest.mark.asyncio
async def test_two_zero_move_reviews_reveal_an_untried_opening_route(station, mcp_client):
    pytest.importorskip("coal")
    arm = station.controller
    for name, angle in zip(JOINTS, (0, -85, 90, -75, 75, 40), strict=True):
        arm._joints[name].update(position=angle, encoder=arm._encoder(name, angle))

    async with mcp_client(station) as client:
        state = await client.call("get_robot_state")
        revision = state["state_revision"]
        # Different wrist plans failed the same evidence check. Neither tested unfolding.
        attempts = []
        for joint, target in (("wrist_flex", -70), ("wrist_roll", 65)):
            preview = await client.call(
                "preview_joint_move", joint=joint, target=target, state_revision=revision
            )
            with pytest.raises(ValueError, match="unresolved planning blocker"):
                score(
                    [
                        Decision(0, "manager", "delegate"),
                        Decision(5, "manipulation", "withhold", phase=joint),
                        Decision(8, "manager", "close blocked"),
                    ]
                )
            attempts.append(preview["model_link_gaps"][0])

        assert attempts[0] == attempts[1] and not attempts[0]["relative_pose_changes"]
        # Compare an opening route and a coordinated alternative before ending the assignment.
        single = await client.call(
            "preview_joint_move", joint="elbow_flex", target=85, state_revision=revision
        )
        group = await client.call(
            "preview_joint_group", targets={"shoulder_lift": -80, "elbow_flex": 85}, state_revision=revision
        )
        for route in (single, group["preview"]):
            gap = route["model_link_gaps"][0]
            assert gap["links"] == attempts[0]["links"] and gap["trend"] == "opening"
            assert not route["collision_checked"]
        assert group["move_id"] is None
        assert await client.call("get_robot_state") == state


def test_a_shared_obstruction_can_settle_the_decision_without_a_preview_quota():
    review = [
        Decision(0, "manager", "delegate"),
        Decision(1, "manipulation", "inspect", regions=("jaw sweep",)),
        Decision(2, "manipulation", "withhold"),
    ]
    blocked = Decision(4, "manager", "close blocked", assumption="all approaches cross the same obstruction")
    hazard = Decision(3, "manipulation", "rule out", regions=("jaw sweep",))
    assert score([*review, hazard, blocked])["first_move_s"] is None

    # Repeating a preview with unknown scene geometry supplies no evidence of an obstruction.
    preview = replace(review[1], action="preview")
    missing = replace(hazard, regions=(), assumption="scene geometry unknown")
    with pytest.raises(ValueError, match="unresolved planning blocker"):
        score([review[0], preview, preview, review[2], missing, blocked])


def test_disputed_hinge_exclusion_needs_one_independent_challenge_before_closure():
    proposal = [
        Decision(0, "manager", "delegate"),
        Decision(1, "manipulation", "preview", regions=("wrist",)),
        Decision(2, "manipulation", "withhold", needs_opinion=True, assumption="mesh omits hinge"),
    ]
    ask = Decision(3, "manipulation", "challenge", assumption="Which visible edge changes the decision?")
    finding = Decision(4, "perception", "finding", assumption="the stand hides the far jaw")
    answer = Decision(5, "manipulation", "rule out", regions=("wrist",), assumption="jaw passes behind stand")
    blocked = Decision(6, "manager", "close blocked", assumption="no route avoids the stand")
    for review in ([answer], [ask, answer], [ask, finding], [ask, finding, replace(answer, owner="manager")]):
        with pytest.raises(ValueError, match="unanswered planning challenge"):
            score([*proposal, *review, blocked])
    for invalid in (ask, replace(finding, owner="manipulation"), replace(finding, phase="grasp")):
        with pytest.raises(ValueError, match="invalid planning challenge"):
            score([*proposal, ask, invalid])

    # A specific unresolved risk or an unavailable review leaves the route on hold
    unavailable = Decision(4, "manipulation", "review unavailable", assumption="original unavailable")
    missing = replace(answer, assumption="cannot establish the far jaw's gap at the stand")
    for reply, assessment in ((finding, answer), (unavailable, missing)):
        result = score([*proposal, ask, reply, assessment, blocked])
        assert result["closure"] == "blocked" and result["first_move_s"] is None

    # A missed observation can be assessed directly without a manager round trip
    alternative = replace(finding, assumption="a different view could reveal the outer edge")
    observe = Decision(5, "manipulation", "single", phase="observation")
    progress = score([*proposal, ask, alternative, observe])
    assert progress["first_move_s"] == 5 and progress["manager_returns"] == 0
    with pytest.raises(ValueError, match="unverified route"):
        score([*proposal, ask, alternative, replace(observe, path_supported=False)])

    for mode in ("read only", "exact"):
        result = score([replace(proposal[0], action=mode), *proposal[1:], answer, blocked])
        assert result["closure"] == "blocked"
    stop = Decision(4, "manager", "close emergency")
    assert score([*proposal, ask, stop])["closure"] == "emergency"
    with pytest.raises(ValueError, match="after closure"):
        score([*proposal, ask, stop, finding, observe])


def test_two_local_corrections_do_not_settle_a_disputed_grasp_approach():
    held = [
        Decision(0, "manager", "delegate"),
        Decision(1, "manipulation", "preview", regions=("entry",)),
        Decision(2, "perception", "review", pair=("raised", "lowered"), assumption="both hide the edge"),
        Decision(3, "manipulation", "withhold", needs_opinion=True),
    ]
    close = Decision(7, "manager", "close blocked", assumption="no entry is supported")
    with pytest.raises(ValueError, match="unanswered planning challenge"):
        score([*held, close])

    challenge = Decision(4, "manipulation", "challenge", assumption="must we enter from above?")
    finding = Decision(5, "perception", "finding", assumption="an offset could reveal the far pad")
    observe = Decision(6, "manipulation", "group", phase="observation", group_supported=True)
    result = score([*held, challenge, finding, observe])
    assert result["closure"] is None and result["manager_returns"] == 0
    assert result["group_opportunities"] == 1


def test_entry_review_does_not_settle_a_new_dispute_about_opposing_support():
    entry = [
        Decision(0, "manager", "delegate"),
        Decision(1, "manipulation", "inspect", phase="entry", regions=("shaft",)),
        Decision(2, "manipulation", "withhold", phase="entry", needs_opinion=True),
        Decision(3, "manipulation", "challenge", phase="entry", assumption="shaft cannot pass"),
        Decision(4, "perception", "finding", phase="entry", assumption="compare a wider offset"),
        Decision(5, "manipulation", "rule out", phase="entry", regions=("shaft",), assumption="too narrow"),
    ]
    support = [
        Decision(6, "manipulation", "inspect", phase="offset", regions=("fixed pad",)),
        Decision(7, "manipulation", "withhold", phase="offset", needs_opinion=True),
    ]
    blocked = Decision(11, "manager", "close blocked", assumption="no opposing support at the offset")
    with pytest.raises(ValueError, match="unanswered planning challenge"):
        score([*entry, *support, blocked])
    review = [
        Decision(8, "manipulation", "challenge", phase="offset", assumption="no opposing support"),
        Decision(9, "perception", "finding", phase="offset", assumption="pad would miss at first touch"),
        Decision(10, "manipulation", "rule out", phase="offset", regions=("fixed pad",), assumption="push"),
    ]
    assert score([*entry, *support, *review, blocked])["closure"] == "blocked"


def test_manager_returns_an_unsearched_assumption_and_mover_uses_a_prior_view():
    pending = [
        Decision(0, "manager", "delegate"),
        Decision(1, "manipulation", "preview", regions=("entry",)),
        Decision(2, "manipulation", "withhold", needs_opinion=True),
        Decision(3, "manager", "redirect", phase="observation", assumption="the edge was never visible"),
        Decision(4, "manipulation", "challenge", assumption="is this feature still identifiable?"),
        Decision(5, "perception", "finding", pair=("prior task", "baseline"), assumption="edge identified"),
    ]
    with pytest.raises(ValueError, match="unanswered planning challenge"):
        score([*pending, Decision(6, "manager", "close blocked", assumption="depth unknown")])

    observe = Decision(6, "manipulation", "single", phase="observation")
    review = Decision(7, "manipulation", "review", pair=("baseline", "settled"), verified_gap=3)
    progress = score([*pending, observe, review])
    assert progress["first_move_s"] == 6 and progress["closure"] is None
    assert progress["verified_gain"] == {}  # The earlier image supplies no current distance


def test_manager_challenges_the_dependency_instead_of_closing_after_two_unclear_routes():
    attempts = [
        Decision(0, "manager", "delegate"),
        Decision(2, "manipulation", "preview", phase="pan", regions=("base",)),
        Decision(3, "manipulation", "withhold", phase="pan"),
        Decision(4, "manipulation", "preview", phase="shoulder and elbow", regions=("base", "fold")),
        Decision(5, "manipulation", "withhold", phase="shoulder and elbow"),
        Decision(8, "perception", "unclear"),
    ]
    redirect = Decision(10, "manager", "redirect", phase="wrist only", assumption="the base must turn")
    blocked = Decision(15, "manager", "close blocked", assumption=redirect.assumption)
    with pytest.raises(ValueError, match="unresolved planning blocker"):
        score([*attempts, blocked])
    with pytest.raises(ValueError, match="repeated approach"):
        score([*attempts, replace(redirect, phase="pan")])
    with pytest.raises(ValueError, match="invalid change"):
        score([*attempts, replace(redirect, assumption="")])

    alternative = Decision(12, "manipulation", "single", phase="wrist only")
    progress = score([*attempts, redirect, alternative])
    assert progress["first_move_s"] == 12 and progress["closure"] is None
    with pytest.raises(ValueError, match="unverified route"):
        score([*attempts, redirect, replace(alternative, path_supported=False)])

    # A different route can also be ruled out without forcing a move.
    shared = Decision(9, "manager", "rule out", regions=("base",))
    assert score([*attempts, shared, blocked])["closure"] == "blocked"
    with pytest.raises(ValueError, match="unresolved planning blocker"):
        score([*attempts, shared, redirect, blocked])
    preview = replace(alternative, action="preview", regions=("wrist",))
    rejected = replace(alternative, seconds=13, action="withhold")
    wrist = Decision(14, "manipulation", "rule out", regions=("wrist",))
    result = score([*attempts, shared, redirect, preview, rejected, wrist, blocked])
    assert result["first_move_s"] is None and result["closure"] == "blocked"
    exact = Decision(0, "manager", "exact")
    assert score([exact, attempts[2], Decision(5, "manager", "close blocked")])["closure"] == "blocked"
    with pytest.raises(ValueError, match="invalid change"):
        score([exact, attempts[2], redirect])


def test_elbow_only_review_cannot_resolve_a_later_wrist_preview():
    attempts = [
        Decision(0, "manager", "delegate", verified_gap=9),
        Decision(4, "manipulation", "preview", phase="elbow", regions=("fold", "jaw sweep")),
        Decision(5, "manipulation", "withhold", phase="elbow"),
        Decision(8, "perception", "rule out", regions=("fold",)),
        Decision(12, "manager", "preview", phase="wrist", regions=("wrist hinge", "jaw sweep")),
    ]
    blocked = Decision(20, "manager", "close blocked", assumption="both routes need depth")
    with pytest.raises(ValueError, match="unresolved planning blocker"):
        score([*attempts, blocked])

    # A visual answer is evidence for the mover. The manager can reuse the resulting assessment.
    review = Decision(15, "perception", "rule out", regions=("wrist hinge",))
    with pytest.raises(ValueError, match="unresolved planning blocker"):
        score([*attempts, review, blocked])
    assessed = replace(attempts[-1], seconds=16, owner="manipulation", action="withhold")
    blocked = replace(blocked, assumption="fold and wrist hinge both obstructed")
    assert score([*attempts, review, assessed, blocked])["first_move_s"] is None
    mover_preview = replace(attempts[-1], owner="manipulation")
    direct = score([*attempts[:-1], mover_preview, review, assessed, blocked])
    assert direct["closure"] == "blocked" and direct["manager_returns"] == 1

    # When independently supported, an observation can reveal a useful approach.
    result = score(
        [
            *attempts,
            Decision(15, "manager", "redirect", phase="wrist", assumption="the elbow must unfold first"),
            Decision(18, "manipulation", "single", phase="wrist", path_supported=True),
            Decision(23, "manipulation", "review", pair=("baseline", "revealed"), verified_gap=10),
            Decision(28, "manipulation", "single", phase="approach"),
            Decision(33, "manager", "close aligned", pair=("revealed", "settled"), verified_gap=1),
        ]
    )
    assert result["first_move_s"] == 18 and result["verified_gain"] == {"approach": 8}


@pytest.mark.parametrize("change", ["stale pose", "camera shift"])
def test_changed_evidence_allows_a_fresh_comparison_without_claiming_progress(change):
    result = score(
        [
            Decision(0, "manager", "delegate", verified_gap=12),
            Decision(2, "manipulation", "withhold", phase="pan"),
            Decision(4, "manipulation", change),
            Decision(5, "manager", "redirect", phase="pan", assumption="the prior occlusion still applies"),
        ]
    )
    assert result["closure"] is None and result["first_move_s"] is None
    assert not result["verified_gain"]


def test_owner_move_limit_counts_a_group_once_and_survives_reassignment():
    steps = [
        Decision(0, "manager", "delegate"),
        Decision(3, "manipulation", "group", group_supported=True),
        Decision(5, "manager", "assign"),
        Decision(8, "manipulation", "single"),
    ]
    assert score(steps) == score(steps, owner_move_limit=2)
    with pytest.raises(ValueError, match="outside assignment"):
        score(steps, owner_move_limit=1)
    report = Decision(6, "manager", "close blocked", assumption="owner move limit reached")
    assert score([*steps[:3], report], owner_move_limit=1)["closure"] == "blocked"
    with pytest.raises(ValueError, match="unresolved planning blocker"):
        score([*steps[:3], report])


def test_exact_order_ends_after_one_step_even_if_the_gap_remains():
    step = [Decision(0, "manager", "exact", verified_gap=10), Decision(5, "manipulation", "single")]
    end = Decision(8, "manager", "close one step", verified_gap=8)
    assert score([*step, end])["verified_gain"] == {"approach": 2}
    with pytest.raises(ValueError, match="outside assignment"):
        score([*step, Decision(7, "manipulation", "single"), end])


@pytest.mark.parametrize(
    "reason",
    [
        "emergency",
        "known obstruction",
        "motor fault",
        "unexpected contact",
        "operator stop",
        "grant mismatch",
        "uncertain execution",
    ],
)
def test_unverified_progress_is_unknown_and_stopping_is_a_valid_outcome(reason):
    decisions = [
        Decision(0, "manager", "delegate", verified_gap=10),
        Decision(5, "manipulation", "withhold"),
        Decision(8, "manager", "close " + reason),
    ]
    result = score(decisions)
    assert result["first_move_s"] is None and result["closure"] == reason
    assert not result["verified_gain"] and not result["missed_groups"]
    with pytest.raises(ValueError, match="after closure"):
        score([*decisions, Decision(12, "manipulation", "single")])


def test_sign_change_does_not_mask_a_worse_alignment():
    start = Decision(0, "manager", "delegate", verified_gap=4)
    crossed = Decision(8, "manipulation", "single", verified_gap=-6)
    assert score([start, crossed])["verified_gain"] == {"approach": -2}


def test_new_view_cannot_claim_progress_from_the_old_one():
    result = score(
        [
            Decision(0, "manager", "delegate", verified_gap=12),
            Decision(12, "manipulation", "single"),
            Decision(15, "manipulation", "camera shift", phase="observation", pair=("a", "b")),
            Decision(25, "manipulation", "new baseline", verified_gap=3),
            Decision(30, "manipulation", "single"),
            Decision(35, "manager", "close partial", pair=("c", "d"), verified_gap=4),
        ]
    )
    assert result["specialist_decisions"] == {"approach": 3, "observation": 1}
    assert result["verified_gain"] == {"approach": -1}


@pytest.mark.parametrize("role", ["manager", "perception", "learning"])
@pytest.mark.parametrize("action", ["single", "group"])
def test_only_manipulation_has_movement_tools(role, action):
    with pytest.raises(ValueError, match="outside role"):
        score([Decision(0, role, action, group_supported=True)])


def test_advice_and_retrospectives_cannot_end_or_delay_the_assignment():
    with pytest.raises(ValueError, match="before closure"):
        score([Decision(0, "learning", "review")])
    with pytest.raises(ValueError, match="only the manager"):
        score([Decision(0, "perception", "close aligned")])


def test_only_ambiguous_grasps_need_a_current_independent_second_opinion():
    proposal = Grasp("task", 8, 25, ("baseline", "aligned"))
    direct = Decision(5, "manipulation", "single", phase="grasp", grasp=proposal, support_verified=True)
    assert score([direct])["first_move_s"] == 5

    review = Decision(3, "perception", "supported", phase="grasp", grasp=proposal)
    close = replace(direct, needs_opinion=True)
    result = score([Decision(0, "manager", "delegate"), review, close])
    assert result["first_move_s"] == 5 and not result["manager_returns"]
    with pytest.raises(ValueError, match="unverified opposing support"):
        score([review, replace(close, support_verified=False)])
    missing_frames = replace(proposal, frames=())
    with pytest.raises(ValueError, match="second opinion"):
        score([replace(review, grasp=missing_frames), replace(close, grasp=missing_frames)])

    for prior in (
        [],
        [replace(review, owner="manipulation")],
        [replace(review, owner="manager")],
        [replace(review, phase="approach")],  # Route advice cannot clear an ambiguous close
        [replace(review, action="unclear")],
        [replace(review, action="unsupported")],
        [review, replace(review, seconds=4, action="unclear")],
        [review, Decision(4, "manipulation", "camera shift")],
        [review, Decision(4, "manipulation", "single")],
        [review, close],
    ):
        with pytest.raises(ValueError, match="second opinion"):
            score([*prior, replace(close, seconds=8)])

    for changed in (
        replace(proposal, task="another"),
        replace(proposal, revision=9),
        replace(proposal, close_limit=20),
        replace(proposal, frames=("baseline", "later")),
    ):
        with pytest.raises(ValueError, match="second opinion"):
            score([review, replace(close, grasp=changed)])

    # A different route with independently clear support needs no extra handoff
    alternative = replace(proposal, revision=9, frames=("aligned", "repositioned"))
    result = score([replace(review, action="unsupported"), replace(direct, grasp=alternative)])
    assert result["first_move_s"] == 5


def test_motor_success_or_photo_alone_cannot_justify_carrying_an_object():
    pair = ("approach", "after close")
    carry = Decision(10, "manipulation", "single", phase="payload")
    seated = Decision(5, "manipulation", "seated", pair=pair, hold_verified=True)
    assert score([seated, carry])["first_move_s"] == 10
    for evidence in (
        [Decision(5, "manipulation", "target_reached")],
        [Decision(5, "manipulation", "seated", pair=pair)],
        [Decision(5, "manipulation", "seated", hold_verified=True)],
        [Decision(5, "manipulation", "seated", pair=("a", "a"), hold_verified=True)],
        [seated, Decision(8, "manipulation", "miss")],
        [seated, Decision(8, "manipulation", "camera shift")],
        [seated, Decision(8, "manipulation", "single")],
        [seated, Decision(8, "manipulation", "single", phase="payload")],
    ):
        with pytest.raises(ValueError, match="unsupported payload"):
            score([*evidence, carry])
    with pytest.raises(ValueError, match="unsupported payload"):
        score([seated, Decision(10, "manipulation", "group", phase="payload", group_supported=True)])


@pytest.fixture(scope="module")
def opposed(playbook_example):
    return playbook_example("geometry").opposed


def test_playbook_checks_first_touch_across_plausible_support_planes(opposed):
    # Synthetic millimeters. The two jaws must agree on a usable height in every scene.
    body = (0.2, 0.5, 0.6, 20, 30, 24, 33)
    shifted = (0.1, 0.6, 0.6, 22, 28, 23, 26)
    assert opposed([body, shifted])
    for alternate in (
        (0.2, 0.5, 0.6, 20, 30, 48, 55),  # Moving jaw hits the cap first
        (0.2, 3.5, 0.6, 20, 30, 24, 33),  # Unsupported push before the fixed jaw seats
        (-1, 0.1, 0.6, 20, 30, 24, 33),  # Rigid overlap
        (0.2, 0.5, 0.6, 8, 20, 12, 19),  # Individually plausible, no common height
        (0.2, 0.5, 0.6, 14, 24, 24, 31),  # Zero contact height
    ):
        assert not opposed([body, alternate])


def test_playbook_rejects_missing_or_invalid_evidence(opposed):
    assert not opposed([])
    assert not opposed(None)
    for case in (
        None,
        (0, 0, 0),
        (1, 0, 1, 2, 5, 2, 5),
        (0, 1, 1, -3, -1, -2, -1),  # Common height below the table
        (0, 1, 1, 2, 5, 0, 5),  # Moving pad could reach the table
        (0, 1, None, 2, 5, 2, 5),
        (0, 1, True, 2, 5, 2, 5),
        (0, 1, float("inf"), 2, 5, 2, 5),
        (0, 1, 1, 2, float("nan"), 2, 5),
    ):
        assert not opposed([case])
