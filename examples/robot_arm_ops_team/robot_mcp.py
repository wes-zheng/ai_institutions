import asyncio
import json
import time
from typing import Annotated, Literal, NotRequired, TypedDict

import httpx
from mcp.server.fastmcp import FastMCP, Image
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import ConfigDict, Field, with_config

from controller import JOINTS, MAX_GROUP_DEGREES, HoldResult, MoveRejected
from kinematics import GripperOrientation, Point
from organization import ROBOT_TOOLS, ROLE_TOOLS
from task_board import Owner, Ticket

Joint = Annotated[
    Literal[*JOINTS], Field(description="SO-101 joint to preview or move within the authorized goal.")
]
Target = Annotated[
    float,
    Field(
        strict=True,
        allow_inf_nan=False,
        description="Absolute target in degrees for arm joints or 0–100 for gripper travel. Check min and max in get_robot_state.",
    ),
]
Revision = Annotated[
    int,
    Field(
        strict=True, description="Copy state_revision from the latest get_robot_state. Read again if stale."
    ),
]


class JointState(TypedDict):
    position: float | None
    target: float | None
    min: float
    max: float
    unit: Literal["deg", "%"]
    encoder: int | None
    speed: int | None
    current: int | None
    load: int | None
    temperature: int | None
    voltage: float | None
    torque: bool
    fault: str | None


class CameraState(TypedDict):
    source: Literal["webcam", "phone"] | None
    connected: bool


class GripperContact(TypedDict):
    ready: bool
    contact_latched: bool
    protection_verified: bool
    reason: str
    reference_count: int
    min_position: float | None
    max_position: float | None


class RobotState(TypedDict):
    connected: bool
    simulated: bool
    engaged: bool
    moving: bool
    mode: Literal["disconnected", "manual", "ai", "fault"]
    group_mode: Literal["simulation", "team"]
    state_revision: int
    fault: str | None
    readings_stale: bool
    camera: CameraState
    gripper_contact: GripperContact
    joints: dict[str, JointState]
    arm_landmarks_mm: dict[str, Point] | None
    gripper_position_mm: Point | None
    gripper_orientation: GripperOrientation | None


class StopResult(RobotState):
    hold: HoldResult


class JointReading(TypedDict):
    joint: str
    target: float
    position: float
    unit: Literal["deg", "%"]


class Contact(TypedDict):
    position: float
    speed: int
    current: int
    load: int
    position_hold_verified: bool


class JointMeasurement(JointReading):
    outcome: Literal["target_reached", "contact_detected"]
    target_reached: bool
    start_position: float
    start_encoder: int
    target_encoder: int
    encoder: int
    error_counts: int
    tolerance_counts: int


class Movement(JointMeasurement):
    state_revision: int
    contact: Contact | None


@with_config(ConfigDict(extra="forbid"))
class PlanStep(TypedDict):
    joint: Joint
    target: Target
    shortfall_counts: NotRequired[
        Annotated[
            int,
            Field(
                strict=True,
                ge=0,
                description="Assumed travel shortfall in encoder counts from a comparable move. Omit for nominal travel.",
            ),
        ]
    ]


LinkPair = Annotated[list[str], Field(min_length=2, max_length=2)]


class ProjectedLinkGap(TypedDict):
    links: LinkPair
    relative_pose_changes: bool
    start_mm: float
    sampled_min_mm: float
    sampled_zero: Literal["fixed_at_start", "changing_at_start", "new", "none"]
    end_mm: float


class ModelLinkGap(ProjectedLinkGap):
    trend: Literal["opening", "closing", "unchanged"]


TipDisplacements = dict[Literal["fixed_tip", "moving_tip"], Point]


class Projection(PlanStep):
    travel_counts: NotRequired[int]
    tolerance_counts: NotRequired[int]
    predicted_position: NotRequired[float]
    landmark_displacement_mm: NotRequired[Point]
    tip_displacements_mm: NotRequired[TipDisplacements]
    gripper_position_mm: NotRequired[Point]
    gripper_orientation: NotRequired[GripperOrientation]
    max_link_displacement_mm: NotRequired[dict[str, float]]
    model_link_gaps: NotRequired[list[ProjectedLinkGap] | None]
    issue: NotRequired[str]


class LimitingPair(TypedDict):
    links: LinkPair
    start_mm: float
    lower_bound_mm: float


class ModelSweep(TypedDict):
    bounds_mm: dict[Literal["x", "y", "z"], list[int]]
    covered_pairs: Annotated[
        list[LinkPair] | None,
        Field(
            description="All changing nonadjacent link pairs [fixed, moving] included in the bound. Null means unknown."
        ),
    ]
    limiting_pair: Annotated[
        LimitingPair | None,
        Field(
            description="Pair with the lowest modeled lower bound across covered_pairs. Zero is inconclusive."
        ),
    ]
    uncertainty_mm: None


class Sweep(TypedDict):
    max_link_displacement_mm: dict[str, float]
    model_link_gaps: list[ModelLinkGap] | None
    excluded_hinges: list[Joint]
    scene_geometry: Literal["unknown"]
    collision_checked: Literal[False]


ContactMode = Literal["avoid", "detect"]


class JointTarget(JointReading):
    state_revision: int
    move_id: str | None
    contact_mode: ContactMode
    within_joint_limits: bool
    rejection_reason: str | None
    motion_warning: str | None
    travel_counts: int | None
    tolerance_counts: int | None
    tip_displacements_mm: TipDisplacements | None


class Preview(JointTarget, Sweep):
    model_sweep: ModelSweep | None
    start_encoders: dict[str, int]
    predicted_position: float | None
    simulated: bool
    gripper_position_mm: Point
    gripper_orientation: GripperOrientation
    predicted_arm_landmarks_mm: dict[str, Point] | None
    predicted_gripper_position_mm: Point | None
    predicted_gripper_displacement_mm: Point | None
    predicted_gripper_orientation: GripperOrientation | None
    predicted_approach_change_deg: float | None
    predicted_jaw_opening_change_deg: float | None
    comparisons: list[list[Projection]]


class JointPrecision(TypedDict):
    travel_counts: int
    tolerance_counts: int
    motion_warning: str | None


class GroupTarget(TypedDict):
    targets: dict[str, float]
    state_revision: int
    precision: dict[str, JointPrecision]
    tip_displacements_mm: TipDisplacements
    max_tip_displacement_mm: dict[str, float]


class GroupPreview(GroupTarget, Sweep):
    simulated: bool
    start_encoders: dict[str, int]
    simultaneous: Literal[True]
    duration_seconds: float
    predicted_arm_landmarks_mm: dict[str, Point]
    predicted_gripper_position_mm: Point
    predicted_gripper_orientation: GripperOrientation


class MoveResult(TypedDict):
    move_id: str | None
    targets: dict[str, float]
    state_revision: int
    status: Literal["previewed", "moving", "settled", "rejected", "unverified"]
    contact_mode: ContactMode | None
    simulated: bool
    results: dict[str, Movement | JointMeasurement] | None


class GroupReview(MoveResult):
    preview: GroupPreview


MoveId = Annotated[
    str,
    Field(
        min_length=1,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_-]+$",
        description="Exact single-use move ID from the reviewed preview. Use for one commit or read-only lookup.",
    ),
]
TaskId = Annotated[
    str,
    Field(
        min_length=1,
        description="Exact task ID from the assignment or owner message. Never substitute another ID.",
    ),
]


PreviewTask = Annotated[
    str | None,
    Field(
        min_length=1,
        description="Manipulation only. Request a single-use move_id with the active task ID. Omit to explore without saving.",
    ),
]


class CaptureContext(TypedDict):
    source: Literal["webcam", "phone"]
    captured_at: str
    sha256: str
    state_revision: int
    simulated: bool
    arm_landmarks_mm: dict[str, Point] | None


class Attachment(TypedDict):
    key: str
    name: str
    context: CaptureContext


class View(TypedDict):
    attachments: list[Attachment]


async def inspect_tool(station, data):
    method, params = data["method"], data["params"]
    if method == "tools/list" and params == {}:
        return await _exchange(station, method, params)
    if method != "tools/call":
        raise ValueError("Only tools/list and tools/call are available in the inspector.")
    name, args = params["name"], params["arguments"]
    if name not in ROBOT_TOOLS or not isinstance(args, dict) or "task_id" in args:
        raise ValueError("Select a local robot tool. Task IDs are assigned by the inspector.")
    if name in ("move_joint", "move_joint_group", "capture_view") and data.get("confirmed") is not True:
        raise ValueError("Review and confirm the request first.")
    params = {"name": name, "arguments": args}
    if name in ("move_joint", "move_joint_group", "get_joint_group"):
        station.require_dashboard()
        params["arguments"] = {**args, "task_id": "inspector"}
    if name == "capture_view":
        async with station.organization_operation():
            if data.get("organization_id") != station.settings.organization_id:
                raise ValueError("The organization changed. Review the upload again.")
            source = data.get("camera_source")
            if source not in ("webcam", "phone") or source != station.camera.state()["source"]:
                raise ValueError("The camera changed. Review the upload again.")
            return await _exchange(station, method, params, camera_source=source)
    return await _exchange(station, method, params)


async def _exchange(station, method, params, *, camera_source=None):
    # Exercise the SDK's JSON-RPC transport without a tunnel, credentials or a loopback socket
    app = mcp_app(station, inspector=True, camera_source=camera_source)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1",
            headers={"Accept": "application/json, text/event-stream"},
        ) as client,
    ):
        request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        start = time.monotonic()
        response = await client.post("/mcp", json=request)
        elapsed = round((time.monotonic() - start) * 1000)
    return {"request": request, "response": response.json(), "elapsed_ms": elapsed}


def _json_result(data):
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(data, separators=(",", ":")))],
        structuredContent=data,
    )


class RobotMCP(FastMCP):
    inspector: bool = False

    @property
    def role(self):
        if self.inspector:
            return "inspector"
        return self.get_context().request_context.request.scope["robot_role"]

    # FastMCP drops unknown arguments. A misspelled contact_mode or task_id
    # would silently change how a movement or stop is executed
    async def list_tools(self):
        allowed = ROBOT_TOOLS if self.inspector else ROLE_TOOLS[self.role]
        tools = [tool for tool in await super().list_tools() if tool.name in allowed]
        for tool in tools:
            tool.inputSchema["additionalProperties"] = False
        return tools

    async def call_tool(self, name, arguments):
        for tool in await self.list_tools():
            if name == tool.name:
                if arguments.keys() - tool.inputSchema["properties"].keys():
                    raise ValueError(
                        "Unknown tool argument. Check the exact field names before trying again."
                    )
                return await super().call_tool(name, arguments)
        raise ValueError("Tool unavailable for this role.")


def mcp_app(station, *, inspector=False, camera_source=None):
    # The outer ASGI boundary checks the host and Origin on every request
    mcp = RobotMCP(
        "SO-101 Robot Arm",
        instructions="Stop immediately on danger or uncertain execution. For an assigned task, read task_board first. For planning, use get_robot_state. With unknown target depth, consider a bounded noncontact observation step. Distinguish missing model coverage from a specific hazard. Withhold a step for an unresolved hazard in its sweep. Omit task_id on read-only previews. Only Manipulation with a matching grant and an explicit movement assignment may move. Review each move before committing it once. Base XYZ uses millimeters, +X forward at zero pose, +Z up on a level mount. Angles use degrees and gripper travel uses percent. Speed, load and current are raw. gripper_position_mm is a fixed-jaw reference. Unit axes approach and jaw_opening indicate pointing and opening directions. Model estimates cannot certify clearance, contact or force. Verify object outcomes with fresh images. For immediate inspection use capture_view(include_image=true). An attachment key is not a Python file path.",
        stateless_http=True,
        json_response=True,
        log_level="WARNING",
        max_request_body_size=65536,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    mcp.inspector = inspector
    controller = station.controller
    source = "inspector" if inspector else "mcp"

    async def run(name, operation, arguments):
        pending = station.log(source, name, "pending", arguments)
        try:
            result = await operation
        except asyncio.CancelledError:
            station.log(source, name, "cancelled", {}, pending=pending)
            raise
        except (ValueError, RuntimeError) as exc:
            station.log(source, name, "error", {"error": str(exc)}, pending=pending)
            raise
        except Exception as exc:
            station.log(source, name, "error", {"error": "Internal error"}, pending=pending)
            raise RuntimeError(
                "Local operation failed. Ask the operator to check Server Inspector → All events."
            ) from exc
        outcome = "contact" if name == "move_joint" and result["outcome"] == "contact_detected" else "success"
        if name == "stop_motion" and result["fault"]:
            outcome = "error"
        # A capture carries the original JPEG alongside the descriptor. Only log the descriptor.
        logged = result[0] if name == "capture_view" else result
        if name == "task_board":
            logged = {key: result[key] for key in ("version", "status", "owner", "grant_match")}
        station.log(source, name, outcome, {"result": logged}, pending=pending)
        return result

    @mcp.tool(
        description="Read the assigned ticket before acting. Check objective, latest_direction, criteria, limits, owner, next_action and grant_match. Use the latest handoff entry’s version to match replies. Omitted entry criteria and limits match the current ticket. Empty strings mean unset. Each settled single or group move counts as one step. Travel sums absolute measured changes per joint in degrees or gripper percentage points. Write decisions here before messaging the next owner. Only the dashboard opens grants. When grant_match is false, motion and assignment changes are disabled. Comments and manager review remain available. Learning can comment only after motion ends.",
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
            openWorldHint=not controller.simulated,
        ),
    )
    async def task_board(
        task_id: TaskId,
        action: Annotated[
            Literal["read", "comment", "update", "complete", "block"],
            Field(
                description="Read the current ticket, comment without routing, or update the next decision. Only the manager may complete a verified goal or block with a reason. Either ends a matching grant when the arm is stationary. If hold_verified is false, review and block instead of completing. A final verdict still accepts comments. For emergencies use stop_motion."
            ),
        ] = "read",
        version: Annotated[
            int | None,
            Field(
                strict=True,
                ge=1,
                description="Every write requires the current ticket version. On conflict reread before deciding. This is separate from state_revision.",
            ),
        ] = None,
        note: Annotated[
            str | None,
            Field(
                max_length=4096,
                description="Required on writes. Give evidence and the decision. For closure summarize the verified outcome or what rules out further progress.",
            ),
        ] = None,
        owner: Annotated[
            Owner | None,
            Field(
                description="Update only. Role owning the next decision. Only manipulation may execute an explicit manager assignment."
            ),
        ] = None,
        next_action: Annotated[
            str | None,
            Field(
                max_length=1024,
                description="Update only. One specific next decision or action for that owner.",
            ),
        ] = None,
        criteria: Annotated[
            str | None,
            Field(
                max_length=1024,
                description="Manager update only. Set observable success criteria before delegating.",
            ),
        ] = None,
        limits: Annotated[
            str | None,
            Field(
                max_length=1024,
                description="Manager only. Before delegating, record only the dashboard owner's restrictions or 'No additional owner restrictions'. Do not invent move or travel limits.",
            ),
        ] = None,
        before_version: Annotated[
            int | None,
            Field(
                strict=True,
                ge=1,
                le=2**53 - 1,
                description="Read up to three earlier entries before this version. Omit for the latest. Ticket fields always describe the current decision.",
            ),
        ] = None,
    ) -> Annotated[CallToolResult, Ticket]:
        role = mcp.role
        board = station.board

        async def handle():
            changes = station.redact(
                dict(owner=owner, next_action=next_action, criteria=criteria, limits=limits),
                show_task_ids=True,
            )
            if action != "update" and any(value is not None for value in changes.values()):
                raise ValueError("Use update to change the assignment, criteria or limits.")
            if action == "read":
                if version is not None or note is not None:
                    raise ValueError("Read takes only task_id and optional before_version.")
            else:
                if before_version is not None:
                    raise ValueError("before_version is for reading history only.")
                args = (task_id, role, version, station.redact(note, show_task_ids=True))
                if action == "update":
                    board.update(*args, **changes)
                elif action == "comment":
                    board.comment(*args)
                else:
                    await board.close(*args, action)
            ticket = board.read(task_id, before_version=before_version, limit=3)
            for entry in ticket["entries"]:
                for field in ("criteria", "limits"):
                    if entry[field] == ticket[field]:
                        del entry[field]
            return ticket

        ticket = await run(
            "task_board", handle(), {"role": role, "action": action, "task_id": task_id, "version": version}
        )
        return _json_result(ticket)

    def observation_scope():
        if not inspector and (task_id := station.board.fault_task_id):
            return {"task_id": task_id}
        return {}

    @mcp.tool(
        description="Read physical state, state_revision, readiness and joint limits. arm_landmarks_mm estimates pivots, fixed_tip and moving_tip. For assignments and grants use task_board.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    def get_robot_state() -> RobotState:
        state = station.robot_state()
        station.log(source, "get_robot_state", "success", {**state, **observation_scope()})
        return state

    @mcp.tool(
        description="Capture and upload a stationary JPEG with arm_landmarks_mm. Use include_image=true for inspection in this turn. If the image is missing or you need this capture in Python, forward the original attachment once via message_employee with any comparison frames. Match the original JPEG by context.sha256 in the receiving message. Never recapture for delivery.",
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
        ),
    )
    async def capture_view(
        include_image: Annotated[
            bool,
            Field(
                strict=True,
                description="Return the same JPEG as an MCP image block for immediate viewing when the connector supports it. This does not attach a file to a message.",
            ),
        ] = False,
    ) -> Annotated[CallToolResult, View]:
        scope = observation_scope()
        view, jpeg = await run(
            "capture_view",
            station.capture(upload=True, expected_source=camera_source, **scope),
            {"include_image": include_image, **scope},
        )
        result = _json_result(view)
        if include_image and not inspector:
            result.content.append(Image(data=jpeg, format="jpeg").to_image_content())
        return result

    async def review(operation, task_id):
        if task_id is not None and (mcp.role != "manipulation" or task_id != controller.team_task_id):
            raise ValueError("Only Manipulation with the active team grant can request a move ID.")
        if task_id is not None:
            station.board.require_mover(task_id)
        preview = await operation()
        return station.move_plans.review(preview, task_id, inspector=inspector)

    sweep_notes = "tip_displacements_mm gives signed base XYZ changes in mm. model_link_gaps samples nonadjacent links only. Null means unavailable. excluded_hinges describes coverage only. Check new and changing_at_start zeros. fixed_at_start has no relative motion. Scene geometry remains unknown."

    @mcp.tool(
        description=f"Predict one joint without moving. Only the primary target can get a move_id. motion_warning is advisory. rejection_reason prevents saving. compare_landmark requires compare. A zero bound for model_sweep.limiting_pair across covered_pairs can coexist with positive samples. {sweep_notes}",
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
        ),
    )
    async def preview_joint_move(
        joint: Joint,
        target: Target,
        state_revision: Revision,
        compare: Annotated[
            list[Annotated[list[PlanStep], Field(min_length=1, max_length=6)]] | None,
            Field(
                min_length=1,
                max_length=4,
                description="Predict up to four plans of one to six absolute steps each. Each starts at the measured pose before the primary target.",
            ),
        ] = None,
        compare_landmark: Annotated[
            Literal[*JOINTS, "fixed_tip", "moving_tip", "both_tips"] | None,
            Field(
                description="Requires compare. Use both_tips for per-step tip_displacements_mm or one tip or pivot for landmark_displacement_mm. Signed base XYZ changes in mm include assumed shortfall.",
            ),
        ] = None,
        task_id: PreviewTask = None,
        contact_mode: Annotated[
            ContactMode,
            Field(
                description="Use detect only for authorized gripper closure after verifying opposing support and gripper_contact limits. Otherwise use avoid. Never tighten after contact."
            ),
        ] = "avoid",
    ) -> Annotated[CallToolResult, Preview]:
        args = {
            "joint": joint,
            "target": target,
            "state_revision": state_revision,
            "contact_mode": contact_mode,
        }
        if compare:
            args["compare"] = compare
        if compare_landmark is not None:
            args["compare_landmark"] = compare_landmark
        preview = await run(
            "preview_joint_move",
            review(lambda: controller.preview_joint_move(**args), task_id),
            {**args, "task_id": task_id},
        )
        return _json_result(preview)

    async def commit(name, move_id, task_id):
        scope = None if inspector else task_id
        args = {"move_id": move_id, "task_id": task_id}
        try:
            plan = station.move_plans.get(scope, move_id)
        except ValueError as exc:
            station.log(source, name, "error", {**args, "error": str(exc)})
            raise
        group = name == "move_joint_group"
        args["state_revision"] = plan["state_revision"]
        if plan["contact_mode"] is not None:
            ((args["joint"], args["target"]),) = plan["targets"].items()
            args["contact_mode"] = plan["contact_mode"]
        else:
            args["targets"] = plan["targets"]
        if scope and plan["status"] == "previewed":
            station.board.require_mover(scope)
        result = await run(name, station.move_plans.move(plan, scope, group=group), args)
        if scope:
            # Never lose the measured receipt or imply a retry if saving the ticket fails
            try:
                station.board.measured(scope, result)
            except RuntimeError as exc:
                station.log(source, "Task record", "error", {"task_id": scope, "error": str(exc)})
                await controller.stop("Task record unavailable after movement")
        return result

    @mcp.tool(
        description="Commit a saved single-joint preview once. Check measured travel. For a grasp, verify seating visually. Contact alone cannot confirm retention. Recover a lost reply with get_joint_group. Never replay motion.",
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
            openWorldHint=not controller.simulated,
        ),
    )
    async def move_joint(move_id: MoveId, task_id: TaskId) -> Movement:
        try:
            return await commit("move_joint", move_id, task_id)
        except MoveRejected as exc:
            if controller.active_task_id != task_id:
                raise
            raise ValueError(
                f"{exc} Read get_robot_state. Replan with preview_joint_move only within the same active assignment."
            ) from exc
        except RuntimeError as exc:
            if not controller.state()["fault"]:
                raise
            raise RuntimeError(
                f"{exc}. Motion locked. Do not retry. Read get_robot_state and report to the operator."
            ) from exc

    group_joints = JOINTS if controller.simulated else tuple(j for j in JOINTS if j != "gripper")
    GroupJoint = Literal[*group_joints]
    Targets = Annotated[
        dict[GroupJoint, Target],
        Field(
            min_length=2,
            max_length=len(group_joints),
            description="Absolute targets in degrees, or percent for the simulated gripper. No contact or payload.",
        ),
    ]

    @mcp.tool(
        description=f"Predict simultaneous travel and per-joint precision. Simulation allows 2–6 joints. Hardware allows 2–5 rotary joints up to {MAX_GROUP_DEGREES}° each with empty, fixed jaws. Groups have samples only, without a sweep lower bound. {sweep_notes}",
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
        ),
    )
    async def preview_joint_group(
        targets: Targets,
        state_revision: Revision,
        task_id: PreviewTask = None,
    ) -> GroupReview:
        args = {"targets": targets, "state_revision": state_revision}
        return await run(
            "preview_joint_group",
            review(lambda: controller.preview_joint_group(**args), task_id),
            {**args, "task_id": task_id},
        )

    @mcp.tool(
        description="Commit one saved group on one controller clock. Keep the gripper empty and clear of contact. Check measured travel for every joint. Recover a lost reply with get_joint_group. Never replay motion.",
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
            openWorldHint=not controller.simulated,
        ),
    )
    async def move_joint_group(move_id: MoveId, task_id: TaskId) -> MoveResult:
        return await commit("move_joint_group", move_id, task_id)

    @mcp.tool(
        description="Recover a single or group move receipt. Unsaved exploration has no receipt. Settled includes measurements. Rejected means no motion commanded. For unknown or unverified results, check get_robot_state. Never replay motion.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    def get_joint_group(move_id: MoveId, task_id: TaskId) -> MoveResult:
        args = {"task_id": task_id, "move_id": move_id}
        try:
            result = station.move_plans.get(None if inspector else task_id, move_id).copy()
            result.pop("start_encoders", None)
        except ValueError as exc:
            station.log(source, "get_joint_group", "error", {**args, "error": str(exc)})
            raise
        station.log(source, "get_joint_group", "success", {**args, "result": result})
        return result

    stop_annotations = ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=not controller.simulated,
    )

    @mcp.tool(
        description="Emergency only. Immediately interrupt motion, request a hold and revoke any active grant. Alert the operator if hold.verified is false or the stop fails. Revocation alone does not confirm a hold.",
        annotations=stop_annotations,
    )
    async def stop_motion() -> StopResult:
        details = {"role": mcp.role, "stop_type": "emergency"}
        hold = await run("stop_motion", controller.stop("Inspector stop" if inspector else "MCP stop"), details)
        return {**station.robot_state(), "hold": hold}

    return mcp.streamable_http_app()
