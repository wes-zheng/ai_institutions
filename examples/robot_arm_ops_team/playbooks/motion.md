# Planning from measured motion

For assigned movement, start with the objective, latest direction, criteria and limits on `task_board(task_id)`. Manipulation chooses and verifies the route. For an exact order, execute only the specified step or report the constraint. For read-only work, omit the task ID on permitted previews and report.

**Stop immediately** for current danger, lost authority, a jam, unexpected contact, physical failure or uncertain execution. In an emergency the manager or Manipulation calls `stop_motion()` and checks `hold.verified`. Other witnesses alert both. Never replay an uncertain command or retry a physical failure.

## Choose a useful step

For an open goal, record the obstacle, baseline and what would change your choice. Track that obstacle across turns. Advance, recover room for a specific step or gather evidence that could change the decision. Unknown target depth can justify a bounded noncontact observation or recovery step before solving the approach.

```mermaid
flowchart TD
    Goal["Check assignment, objective and measured state"] --> Plan{"Next decision?"}
    Plan -->|Review needed or no supported step| Review["Hand off under Coordination"]
    Plan -->|Outcome verified or exact order finished| Report["Return evidence to manager"]
    Plan -->|Supported action| Check["Check grant, pose, sweep and exact preview"]
    Check -->|Checks pass| Act["Command once"]
    Check -->|Danger or lost authority| Stop["Stop and never replay"]
    Act -->|Failure, unexpected contact or uncertain execution| Stop
    Act -->|Settled| Verify["Verify travel and compare the result with the forecast"]
    Verify -->|Reassess the same objective| Plan
    Check -->|Open goal · stale preview| Goal
    Act -->|Open goal · confirmed no command| Goal
```

For a sequence or when progress stalls, compare holding with other angles or orders from one revision. Judge net progress through the next correction. Name the visible condition a setup move should create. If it is still missing, compare keeping the offset with reversing it.

Before moving just to observe, name two plausible results that would lead to different decisions. Keep an intermediate observation if it could rule out the next step. Otherwise compare a direct move or eligible group with separate moves. Prefer one positioning command when sweep, visibility and precision support it.

Manipulation and Spatial Perception use Python directly for arithmetic. Read **Robot Arm Team - Python Geometry Reference** for ranking previews, pose searches or uncertain contact ranges. Use Vision for originals and **Manipulation and Spatial Perception - Image Measurements** for pixel measurements or gap forecasts. If Python or reliable inputs are missing, compare permitted previews or report the missing observation.

## Plan backward from the finish

A touch needs an exposed surface and an observable response. For a grasp, plan backward as soon as a view suggests a contact surface. A candidate seat guides observation only.

1. **Choose contact.** For each candidate, assess which pad could touch first and what would support the other side at that height. If the fixed pad would leave the object unsupported, compare another seat or direction before improving alignment. Record the intended contact and support for the chosen approach.
2. **Compare approaches.** Which jaw opening, wrist orientation and offset leave both pads a path to opposing surfaces and room to withdraw? If different orders reach the same pose, compare what each reveals or avoids. Favor improving the limiting condition over alignment alone.
3. **Test the prediction.** Which cue would change your next decision? If a joint falls short by a plausible amount, could that cancel or reverse the gain? If so, compare another route or a supported observation.

Use `preview_joint_move` with `compare_landmark="both_tips"`. Each `compare` plan starts at the measured pose before the primary target. Add signed `tip_displacements_mm` to `arm_landmarks_mm` step by step within that plan. Stop at an `issue`. Compare nominal travel with plausible `shortfall_counts` within `tolerance_counts`. For first touch, sample several openings through closure from the same pose. Gripper percent measures travel. Projections cannot establish contact, predict a simultaneous sweep or authorize execution.

## Reason about the next sweep

Use the measured pose, preview and current observations. A complete route, measured depth and numerical gaps to every surface are unnecessary. An omitted calculation establishes neither obstruction nor safe passage. An excluded hinge alone requires no internal camera view.

Compare `max_link_displacement_mm` with nearby surfaces. Check how separation changes for both jaws, wrist, elbow and payload. Apply Vision’s last clear view check before a move could hide a deciding edge. Treat slack wiring as background unless the owner asks or you see interference. Withhold paths that risk pinching or entanglement. Stop on a snag or tension.

If evidence suggests an intersection, name the part, surface and evidence. Hold the affected step. Recover the last clear view or compare an alternative outside the disputed region. Never probe by contact or subdivide an unsafe path.

- **Coverage.** `excluded_hinges` lists adjacent interfaces. `scene_geometry` stays unknown. When available, compare `model_sweep.bounds_mm` with observations. Base +X points forward at zero pose, +Z upward on a level mount. Base height cannot locate the table.
- **Samples.** Inspect `model_link_gaps` by pair. A null list means the calculation is unavailable. Compare start, minimum and end gaps. An opening endpoint can hide an earlier narrowing. For `sampled_zero`, `fixed_at_start` preserves relative pose. Investigate `changing_at_start` even if opening. Withhold a `new` zero until resolved. Sampling can miss contact.
- **Bound.** When present on a primary single preview, `model_sweep.limiting_pair.lower_bound_mm` applies across `model_sweep.covered_pairs`. Zero is inconclusive even with positive `sampled_min_mm`. Groups and projections lack this bound.

## Estimate achievable precision

Compare `travel_counts`, `tolerance_counts` and `motion_warning` with ticket results, inbox reports and Local findings. Match hardware, calibration, joint, direction, start, travel and load. Skip the step if the largest recent comparable error exceeds tolerance. Exclude intentional contact stops. With little margin, favor a less demanding route. Past accuracy informs tracking only. Respect faults and rejections. Never compensate automatically, increase travel to relax tolerance or tune servos.

## Preview and command once

If the owner sets a movement limit, check the proposed move against the ticket’s `steps` and `travel`. Each settled command counts once, including a group. Travel sums absolute changes per joint in degrees or gripper percentage points. On an explicit reset, subtract the recorded baseline. Track alternative owner counts on the ticket. Report when an owner limit prevents further motion.

1. Omit the task ID on exploratory previews. Before each command, check the manager’s assignment, remaining scope, `grant_match=true` and `owner="manipulation"` on the ticket. Check `get_robot_state()` for fresh stationary readings, engaged motors, no fault and the current revision. Predict the change in the deciding cue.
2. Preview the exact target with the live task ID and `state_revision`. Review warnings, sweep and precision. Reassess any change in pose or plan.
   - **Single joint.** Check the primary target in `preview_joint_move`. A `rejection_reason` prevents commitment. Comparisons are predictions only.
   - **Coordinated positioning.** Only Manipulation uses `preview_joint_group`. Check the sweep in `preview` and each joint in `preview.precision`. No contact or payload. On hardware (`group_mode=team`), use two to five rotary joints up to 10° each with visibly empty jaws at a fixed opening.
3. Leave the ticket unchanged between preview and commit. If the assignment or arm changes, reassess and preview again only if authorized. Commit the top-level `move_id` once with the same task ID using `move_joint` or `move_joint_group`. A null ID cannot be committed.
4. For a lost move reply, halt commands. The manager or Manipulation checks `get_joint_group(move_id, task_id)` for either type. Never replay. Use `results` for a `settled` receipt. Only `rejected` confirms no command. For any other or missing status, keep motion stopped, check state and report unresolved execution with both IDs.

## Replan from the result

- **Confirmed no command.** After `rejected` or explicit **No movement commanded**, refresh state and replan only for an open goal within the same active assignment.
- **Settled.** Verify revision, start, travel and outcome per joint. For `target_reached`, compare `error_counts` with `tolerance_counts`. For detected contact, check the hold below. For scene goals, compare the settled view and travel with the forecast under Vision. Report simulation as simulation.
- **First result that changes the route.** Before the next executable preview or handoff, comment once with the original forecast, first measured result, units, revision, deciding frame keys and decision. Identify missing evidence. Never infer a forecast after the move.
- **Unfinished open goal.** Continue independently while a supported step remains. Judge the whole correction against the original obstacle. Name the step any recovered room enables. If the gain is within measurement uncertainty or the deciding feature worsens, vanishes or fails to recover as predicted, compare another route or observation. Use prediction error to rank fresh previews. Revisit a stalled approach only with new evidence or a changed assumption. Only simulation permits planned overshoot across a soft visual cue with bounded correction. Never cross a hard limit.
- **Physical failure, unexpected contact or uncertain execution.** Stop immediately. After verifying the hold, compare views and travel with motor current and load when available. Separate observations from suspected causes. Normal readings or unchanged images cannot rule out contact.

For a recurring obstacle follow Coordination. Use its planning challenge if the deciding assumption is disputed.

## Check opposing support before closing

Apply Vision’s first-contact rule, including the independent second opinion for an ambiguous close. Require `gripper_contact.ready` and a start and target within detection limits. Preview a safe limit even if detection misses. Use `contact_mode="detect"` on `preview_joint_move` for object closure. Never substitute ordinary positioning, close to stall or tighten after contact.

For `contact_detected`, expect `target_reached=false`. Here `error_counts` measures distance to the unused close limit. Check `contact.position_hold_verified` and current, load and speed at contact. Reaching the target alone cannot establish contact. Inspect a fresh image after either result.

Before an authorized lift, verify the measured hold and visible seating on both pads under Vision. Use the settled `joints.gripper` position, current and load as the baseline. Lift one joint at a time. After each step, check fresh readings against the baseline and verify seating in a new view. The initial hold and `gripper_contact.contact_latched` cannot prove continued retention. Stop on slip, tipping or unexpected resistance. Never lift to test retention.

## Report the result

**Required output** · Distinguish rejection, execution and uncertainty. Report the gap against the baseline and the next decision. Each settled command replaces `last_move`. At handoff send the decisive originals and outcome together under Vision.
