# Robot MCP and simulator reference

[← Quickstart](../README.md) · [Simulator](#what-the-simulator-shows) · [3D previews](#read-the-arm-in-3d) · [Move results](#commit-a-reviewed-move) · [Task Board](#task-board-tool) · [Photos](#how-employees-see-a-photo) · [Architecture](#how-the-parts-connect)

## Try the robot MCP locally

Start the [simulator](../README.md#start-in-simulation) and open **Server Inspector → MCP tools**. Select `get_robot_state` and choose **Run tool**. Then try `preview_joint_move` to compare a target with the current position. **Last exchange** shows the JSON-RPC request, response, timing and errors. Expand **Input and output schemas** to see the contract the SDK advertises.

The inspector sends `tools/list` and `tools/call` through the same MCP SDK and controller as employee requests. Tool calls reject unknown argument names so a typo cannot silently change the requested action. It runs in process, so it works without a tunnel or an employee and does not test public authentication or provider connectivity. Open **Server Inspector → All events** to distinguish local Inspector calls from remote MCP calls.

- For one joint, choose `preview_joint_move`, enter an absolute target and select **Run tool**. Review the prediction, then select `move_joint` → **Review move** → **Move once** with motors engaged. The server checks the reviewed pose and issues a separate local grant for this call. It cannot borrow a team grant. On hardware this moves the physical arm.
- **Stop motion** acts immediately and ends any active grant, including a team's task.
- **Review upload** requires a camera and a connected organization. Confirming `capture_view` uploads a real photo even in simulation. The Inspector shows the attachment descriptor and omits the image bytes.

### Try a contact close in simulation

With the gripper at 50%, select `preview_joint_move` → **Gripper**, enter **25**, check **Detect contact** and run the preview. Select `move_joint` and verify the contact setting before confirming. Expect contact at the virtual object near 30%. Inspect **Server Inspector → All events** and **Robot Control → Motor diagnostics**. To open, preview **50** with detection off and commit the new move. A second close stays locked until the gripper opens.

### Try coordinated movement in simulation

Start in **Manual mode** with shoulder pan at 0° or 5° and wrist flex at 0°. If the simulator is offline, choose **Start simulation**. In **Server Inspector → MCP tools** choose `preview_joint_group`. Enter **10** for shoulder pan and **−3** for wrist flex. These are absolute targets. Leave the other joints blank. Choose **Run tool**. Compare the endpoint, both tips and the largest sampled offsets of the moving links. The model has no obstacle map. Even a nearly stationary tip can hide a moving elbow.

Select `move_joint_group`, check the same targets and choose **Review move → Move once**. Watch both joints in **Robot Control** and check each result in **Server Inspector → All events**. If the reply is lost, reconnect in the same tab and choose `get_joint_group` to check the last single or group plan. The Inspector keeps the ID for lookup only. A disconnect clears permission to commit the preview. Restarting ends the live lookup. Use the saved event log to review what was recorded. Never replay a move to find out whether it ran.

The simulation interpolates two to six absolute targets on one clock. The slowest joint sets the duration. Each update checks commanded and held joints. A tracking error, timeout, stale reading or stop interrupts the group. On hardware, [validate the arm under supervision](hardware.md#supervised-hardware-trial) before granting team control. Starting the server grants no motion. Intentional jaw contact always uses a separate single-joint command.

## What the simulator shows

The simulator models joint motion. It has no object physics, collision detection or virtual camera. Scripted gripper contact cannot establish a successful grasp. A webcam shows your real room. Tunnels, uploads and employee messages use real services even in simulation.

Use `--no-browser` to print the URL or `--port` to choose the first of three consecutive ports. The server remembers the port after a successful start. There is no frontend build. Open **Joint tests** to [test one joint or all six](hardware.md#test-individual-joints). Drag a slider to preview its target and release it to commit. For a numeric target press Enter. Leaving the number field cancels the edit.

The **3D arm view** on **Robot Control** stays visible when you turn on the camera. It shows the six joint readings on a local WebGL 2 model. Drag or use the arrow keys to rotate the view. Double-click or press Home to reset it. These gestures only change the viewpoint. Expanding the arm or camera keeps keyboard focus out of hidden controls. Emergency stop and Revoke control remain available. When the arm is idle, hover over a control to highlight its joint. During motion, each moving joint and its control row light up in green. Hover highlights resume when the arm settles. The gripper gap is approximate.

Choose **Preview move** below the arm to compare a joint target with the current pose without commanding a move. The table estimates the gripper frame's position in millimeters relative to the base. Positive Z points up on a level mount. Try wrist flex and wrist roll from the simulator's starting pose. Flex changes where the tips point. Roll turns the jaw opening around that direction. Opening the jaws leaves the reference frame fixed. Expand **Estimated movement by part** after calculating a preview to see which parts move, the space they could sweep, the omitted hinge and any limiting pair.

The full macOS and Linux installation uses LeRobot’s `RobotKinematics` with Placo. Without that dependency, including in the lightweight simulator, the server applies the same five joint transforms directly. The estimate depends on calibration and model geometry. It cannot establish tabletop height, clearance, contact or a collision-free path.

The [diagram](../static/so101.glb) and [reduced kinematic model](../static/so101.urdf) are derived from [The Robot Studio's SO-101 follower meshes and joint transforms](https://github.com/TheRobotStudio/SO-ARM100/tree/141aea7bcac2744d92998e30268c413202a56f96/Simulation/SO101) under the [Apache 2.0 license](../static/so101.LICENSE.txt).

## Read the arm in 3D

The server uses the same joint positions and model transforms as the yellow arm in the dashboard. Employees receive named coordinates, so rotating the viewer has no effect on their calculations. The origin is the robot base. At the zero pose +X points forward and +Y points left when facing forward. +Z points up on a level mount.

| Tool | Spatial information |
| --- | --- |
| `get_robot_state` | `arm_landmarks_mm` gives estimated XYZ for the six joint pivots and the two fingertips, rounded to millimeters. Unavailable geometry is null. |
| `preview_joint_move` | `predicted_arm_landmarks_mm` gives the same points for the primary target at the nearest encoder position. Out-of-range targets return no prediction. |
| `preview_joint_group` | Estimates a simultaneous path, including both tips, the final pose and maximum sampled link offsets. A sequential plan with the same endpoint can sweep a different region. |
| `capture_view` | The photo’s attachment context includes the revision, simulation flag and landmarks when fresh readings agree before and after capture. The image shows the physical scene even in simulation. |

A single-joint preview gives signed base-frame XYZ changes for `fixed_tip` and `moving_tip` in `tip_displacements_mm` when available. Group previews put these changes in `preview.tip_displacements_mm` and each joint’s tracking estimates in `preview.precision`. Tip displacements are endpoint changes. `max_link_displacement_mm` estimates peak travel by link. `compare_landmark` only applies to plans in `compare`.

For example, preview opening the gripper. Only `moving_tip` changes. The `fixed_tip` and the nearby tool reference `gripper_position_mm` stay still. In `gripper_orientation`, `approach` and `jaw_opening` are unit vectors for pointing and opening direction. `elevation_deg` measures pointing above horizontal. The jaw hinge uses nominal travel, so the tip coordinates cannot establish actual gap width, contact or clearance.

### Compare two routes without moving

These are `preview_joint_move` arguments for an MCP client. The **Server Inspector** has a single-target form. Start at the initial simulated pose and replace `state_revision` with the value from `get_robot_state`. Both plans start at the same pose. The second assumes the elbow stops 12 encoder counts short.

```json
{
  "joint": "elbow_flex",
  "target": -6,
  "state_revision": 1,
  "compare_landmark": "both_tips",
  "compare": [
    [{"joint": "elbow_flex", "target": -6}, {"joint": "wrist_flex", "target": 6}],
    [{"joint": "elbow_flex", "target": -6, "shortfall_counts": 12}, {"joint": "wrist_flex", "target": 6}]
  ]
}
```

In the [tested example](../tests/test_mcp.py), the elbow raises both tips and the wrist gives back part of that gain. Compare the net height change after both steps, including the shorter elbow travel. Neither projection moves the arm or grants permission.

Compare up to four plans of six steps each. The returned `comparisons` show intermediate positions, full gripper orientation, moving parts and precision requirements. With `compare_landmark` set to `both_tips`, each valid step gives signed XYZ changes for `fixed_tip` and `moving_tip` in `tip_displacements_mm`. Selecting one tip or joint instead gives `landmark_displacement_mm`. Values are relative to that step’s start in base millimeters, including assumed shortfall. Add steps for the net change. Omit the selector to get the reference point `gripper_position_mm` instead. Read elevation from `gripper_orientation.elevation_deg`. An `issue` ends that projection. These are estimates at each step, with no path or collision check. The team verifies one command at a time and replans from its measured result. The model can compare tilt and displacement from the starting position. It cannot measure center of gravity.

**Compare the moving parts.** Each preview and successful projected step includes `max_link_displacement_mm`. Each key names a moving link by its driving joint. For a single rotation, the server uses the dashboard model’s bounding boxes to estimate the greatest straight-line displacement from the starting pose during the step. The wrist roll link includes the fixed jaw. The gripper link is the moving jaw. Even with zero change in reference position, the jaws can move. Compare the nominal plan as well as any assumed shortfall.

**Compare modeled gaps.** With Coal available through the full LeRobot installation, single, projected and group previews include `model_link_gaps`. The server samples up to 17 poses including the endpoints, using the dashboard surfaces and skipping neighbors joined at a pivot. It reports the closest pair, the closest affected pair and any additional gaps that round to zero. The primary and group previews name the moving pivots whose adjacent surfaces are skipped in `excluded_hinges`. Match `links` across previews and check `relative_pose_changes`. Compare `start_mm`, `sampled_min_mm` and `end_mm` together. Primary previews give the endpoint `trend`. In comparisons, use the two endpoint values directly. A gap can open overall and still narrow along the way. The lightweight install returns `null` without Coal.

These estimates exclude loose cables, carried objects, flex, calibration error and surrounding obstacles. `sampled_zero` distinguishes a new zero during the sweep (`new`) from two cases already present at the start. With `fixed_at_start` the pair stays fixed relative to itself. With `changing_at_start` the move changes that interface. Check it even if the endpoint gap opens. The value `none` means no sampled zero for that pair. A zero can mean touching, modeled overlap or rounding to 0.1 mm. A fixed pair already at zero can coexist with a new zero elsewhere. Check both. A pair missing from the sampled list may still contribute to the [single-joint lower bound](#modeled-link-distances). Sampling can miss contact. Keep `collision_checked=false` in mind even when a gap increases. Validate the model against the physical arm before relying on its dimensions.

### Modeled link distances

A folded arm can hide the inside of a hinge. For the primary `preview_joint_move`, open **Preview move → Estimated movement by part** or inspect `model_sweep` in **Server Inspector → MCP tools**.

- `bounds_mm` encloses the moving links in base-frame X, Y and Z. Each link’s starting box expands by its maximum arc displacement. The box includes space the arm may never occupy.
- With Coal, `model_sweep.covered_pairs` lists each changing nonadjacent pair as `[fixed, moving]`. Subtracting maximum displacement from each starting gap gives a conservative bound. The lowest result, rounded down and floored at zero, applies across the list. `limiting_pair` identifies that pair and its starting gap. A zero `lower_bound_mm` can coexist with a positive `sampled_min_mm`. A `sampled_zero` of `new` means the model actually sampled a new zero. Withhold that step until resolved. `excluded_hinges` identifies adjacent interfaces outside the mesh comparison. Use applicable verified limits for ordinary joint motion. A listing alone requires no view inside the hinge.
- Physical `uncertainty_mm` is unknown. A positive modeled bound cannot rule out hinge contact or account for the scene. The sweep is null without a valid movement. Without Coal the box remains available and both pair fields are null. A group or comparison step has no such bound.

## Commit a reviewed move

| Intent | Preview at the measured revision | Commit after review |
| --- | --- | --- |
| Single joint | `preview_joint_move` with joint, target, task ID and contact mode | `move_joint(move_id, task_id)` |
| Coordinated positioning | `preview_joint_group` with targets and task ID | `move_joint_group(move_id, task_id)` |

Omit the task ID for exploration. Only Manipulation can save an executable team preview while it owns the decision on the active ticket. The local Inspector keeps its own IDs. A saved preview binds the exact targets, measured start, revision and any contact intent. Comparison branches are predictions only. To change anything, request a fresh preview. Neither commit accepts replacement targets or encoder counts.

`motion_warning` is advisory. For example, a 20-count single move needs at least 14 counts of travel. A comparable error of 5 leaves just 1 count of margin against a tolerance of 6. Compare less demanding alternatives. A nonempty `rejection_reason` means the target is already known to fail a check, so the controller saves no move ID. Examples include zero encoder travel, a comparable prior miss and an unavailable contact close. Group previews reject invalid plans directly. Even a saved ID requires fresh checks at commit.

If a reply is lost, halt commands and use `get_joint_group(move_id, task_id)` for either move type. A `settled` record includes per-joint measurements and any contact evidence. Only `rejected` confirms no command. An unresolved or missing result cannot justify another command. Never replay. The server retains up to 128 plans in memory, evicting unused previews and rejections before completed results.

## Coordinate a group move

When an intermediate observation could change the next target, Manipulation keeps moves separate. Otherwise it compares a coordinated move with the separate steps. `get_robot_state.group_mode` is `simulation` for a virtual arm and `team` for hardware. The mode describes capability. Check `grant_match` on the ticket before moving. The [hardware trial](hardware.md#supervised-hardware-trial) runs locally in **Server Inspector → MCP tools**.

```mermaid
flowchart TD
    State{"Could an intermediate observation change the plan?"} -->|Yes| Single["Review one step · observe and replan"]
    State -->|No| Explore["Compare single previews against preview_joint_group · omit task ID"]
    Explore -->|Need separate steps| Single
    Explore -->|Group supported| Grant{"Mover owns a matching live ticket?"}
    Grant -->|No| Wait["Leave the preview read-only"]
    Grant -->|Yes| Preview["Preview chosen group with current task ID and revision"]
    Preview --> Review["Check tips, joint ranges, gap changes, scene and precision"]
    Review -->|Task ID and move ID| Commit["move_joint_group · one commit"]
    Local["Server Inspector · reviewed local preview"] -->|Move once| Commit
    Commit -->|Hardware| Bus["Check pose · send one set per tick"]
    Bus --> Pause["If any axis lags, pause all joints"]
    Pause -->|Caught up| Bus
    Pause -->|Timeout · report last waiting joint and phase| Hold
    Bus -->|Verify goals, still encoders and zero speed| Result["Settled · measured per joint"]
    Bus -->|Fault or interruption| Hold["End control · check hold"]
    Commit -->|Simulation| Result
    Commit -->|Lost reply| Read["Stop · get_joint_group · never replay"]
```

Review each joint’s `travel_counts`, `tolerance_counts` and `motion_warning` in the preview’s `precision` map. Compare both tip paths and the moving links. A single group uses one controller clock. Separate commands can follow different paths.

A group tracking timeout reports total time paused and the last joint holding up the group. Check the phase, measured counts, command, goal and relevant limit in the fault or event. The joint can change during the pause. A wait before the next step differs from a wait for a stationary finish. The controller stops the group in either case.

For stop and hold behavior, see [End control](team.md#end-control).

## Task Board tool

Employees use these calls to check who owns the next decision and whether the current task has permission to move.

| Robot MCP call | What it does |
| --- | --- |
| `task_board(task_id)` | Returns the original goal, latest owner direction, criteria, limits, decision owner, next action, measured progress, outcome and three latest entries. Each entry omits criteria or limits identical to the current ticket. Read a missing field from the ticket. An explicit empty string means unset. The dashboard keeps the full history. Pass the oldest returned version as `before_version` for earlier entries. |
| `action="comment"` | Adds evidence, including after motion ends or the manager records a verdict. It cannot change the assignment or verdict. |
| `action="update"` | Sets one `owner` and one `next_action`. With a matching grant the current decision owner or manager can hand off. Only the manager sets `criteria` and `limits`, both required before delegation. |
| `action="complete"` or `"block"` | The manager records a verified result or decisive blocker. Only a matching live grant is stopped. |
| `get_robot_state()` | Reads the arm and camera. Use `task_board` for `grant_match`. A false match leaves any replacement task alone. |

Use the current ticket `version` for writes. If a write conflicts or its reply is lost, reread the ticket. Match assignment messages to the latest `handoff=true` entry, paging past comments. A checked owner follow-up ends the assignment. A late reply is evidence only, even if the same person owns the next decision.

Check `steps` and `last_move` before resuming. A settled move updates both and the travel totals without advancing the ticket version. The arm’s `state_revision` protects previews. Assignments invalidate prior previews. The local Inspector has separate control and no board access.

See [Managing a motion grant](team.md#managing-a-motion-grant) for the full assignment and review sequence.

## How employees see a photo

`capture_view()` uploads one still and returns its attachment key and capture context. The `sha256` value identifies the original JPEG bytes even if Python sees a different filename. By default, `include_image` is `false`. For an immediate review, pass `{"include_image": true}` to receive the same JPEG in an MCP image block alongside the descriptor. The server keeps image bytes out of the event logs and returns only the descriptor in **Server Inspector → MCP tools**. An Inspector upload requires the camera source and organization you confirmed. If either changes, review the request again.

The connector decides whether the employee sees the inline JPEG. Routine checks can finish in that turn. When a small difference could change a decision, the reviewer can [measure the originals in Python](../playbooks/image_measurements.md#measure-image-features). Seeing a photo inline or reading a key from an inbox does not guarantee that Python has the file.

With an automatic code interpreter, Prompt Functions supplies the JPEGs **attached to the current message** and labels each with a filename. For an independent review, send the originals directly to Spatial Perception. If the employee needs a missing image or file for its own decision, it sends itself the comparison frames once and keeps the assignment.

```mermaid
flowchart TD
    Still["capture_view · one upload"] --> Evidence{"Who needs the image?"}
    Evidence -->|Independent review| Peer["Assign if live · send originals and question"]
    Evidence -->|Current employee| Need{"What can the employee inspect now?"}
    Need -->|Visible details suffice| Assess
    Need -->|Need pixels · files attached| Measure["Measure the originals in Python"]
    Need -->|Missing image or file| Self["Keep assignment · send originals to self once"]
    Peer & Self --> Later["Recheck any ticket in the receiving turn"]
    Later -->|Visible details suffice| Assess
    Later -->|Need pixels| Measure
    Later -->|Still missing| Missing["Identify the missing evidence"]
    Measure --> Assess["Compare views and flag uncertainty"]
    Assess & Missing --> Result["Use the finding for the assigned decision"]
```

When a deciding feature is hidden, the reviewer checks the original recipient’s inbox for its last clear view, including earlier tasks. An old view can identify a feature. A changed camera or scene invalidates distance comparisons. Earlier grants never authorize new work.

Use `message_employee` to forward the original descriptors unchanged. Recover missing keys from the original inbox message. A self-message carries the assigned outcome, forecast and next decision. For live assignments, include the task ID and handoff version. If several batches are needed, send evidence first and keep the deciding images together with the question in the last batch. Never recapture a still just to forward it.

## How the parts connect

Prompt Functions hosts the organization, messages and playbooks. The model chooses what to optimize. Hosted Python can measure attached photos and compare poses. Robot MCP supplies observations, previews and verified movement results.

```mermaid
flowchart TD
    UI["Local dashboard"] -->|Configure employees or send messages| PF["Prompt Functions · manager and three specialists"]
    UI <-->|Diagram source and preview| Renderer["Mermaid · local browser worker"]
    PF <-->|Measure image features and compare approaches| Python["Hosted Python"]
    PF -->|Model provider uses a role credential| Tunnel["HTTPS tunnel"]
    Tunnel --> MCP["Local robot MCP"]
    UI -->|Robot Control · motion and diagnostics| Controller["Motion controller"]
    UI -->|Setup · connection, tuning and gripper feedback| Controller
    UI <-->|Owner request and history| Board["Task Board · local SQLite"]
    MCP <-->|task_board · next owner, limits and outcome| Board
    Board <-->|Check live grant and record settled steps| Controller
    MCP <-->|Joint readings and 3D previews| Controller
    Controller -->|Exact preview and measured results| UI
    Controller -.->|Estimate moving space and pair coverage| Model["Local 3D model · optional Coal"]
    Controller <-->|LeRobot · single or coordinated| Arm["SO-101"]
    MCP -->|Save exact single or group preview| Plan["One-use move ID"]
    Plan -->|Check grant and start · commit once| Controller
    UI -->|Server Inspector · MCP tools| MCP
    Camera -->|Saved stills and pose| Archive["Local history · SQLite"]
    MCP -->|Events| Archive
    UI -->|Task messages read| Archive
    Archive -->|Task Board · Event log and team messages| UI
    Archive -->|Server Inspector · Local data and All events| UI
    Controller <-->|Virtual joints| Sim["Simulator"]
    MCP -->|capture_view| Camera["Computer or phone camera"]
    Camera -->|One stationary JPEG| Upload["Prompt Functions attachment"]
    Upload -->|Key and capture context| MCP
    Upload -->|Originals attached to the current message| Python
    MCP -->|Descriptor and optional inline JPEG| PF
```
