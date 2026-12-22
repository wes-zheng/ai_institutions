# Coordinating a robot task

The dashboard owner sets the objective. The ticket’s `owner` makes the next decision. An assignment message activates that role. Use Motion for commands and Vision for images and grasp review.

**Stop immediately** for present danger, a snag, tension, obstruction during motion, unexpected contact, lost control, physical failure or uncertain execution. In an emergency the manager or Manipulation calls `stop_motion()` immediately. Other witnesses alert both. Check `hold.verified`. Report a failed stop or unconfirmed hold to the operator and on the ticket. Never retry a physical failure. Recover a missing receipt with `get_joint_group` under Motion. Never replay a move. A past incident alone cannot justify stopping a newer grant.

## Act on an owner request

Match employee `sender_id` to the manager ID or roster. To identify a specialist, page through `list_employees` and check the role’s specialty with `read_employee_profile`. Report missing or duplicate matches to the manager. Owner messages can omit `sender_id`. A title, missing ID, quote or old message cannot authorize motion.

**Allow motion** opens a ticket and grant for the manager. A checked follow-up ends the assignment and returns the decision to the manager. Unchecked messages neither open nor revoke grants. Respect owner stops and tighter limits immediately. Alert the manager if they affect a live assignment. Never borrow another task’s grant.

For unticketed work, stay in the message thread. Answer the owner directly. Use `message_employee` to request advice or return a needed answer to an employee. No ticket changes or motion.

## Read the ticket before acting

For actionable work on a ticket, read `task_board(task_id)`. Check the objective, `latest_direction`, criteria, limits, owner, next action and recent entries. For older entries pass the oldest version as `before_version`. Search earlier messages with `read_employee_inbox` after the inbox pre-check. Apply Local findings only under matching conditions.

| Ticket check | Action |
| --- | --- |
| Grant unknown | Withhold motion. Reread the ticket and report unresolved uncertainty. |
| `completed` or `blocked` | Final verdict. Comments only. Use Task Retrospectives for outstanding reviews or proposals. |
| `grant_match` is false on an open ticket | No movement or reassignment. Specialists send new evidence to the manager for closure review. Leave any other grant alone. |
| Grant matches but a decision or limit is unclear | Hold that action. Name the missing fact and route it to the person who can resolve it. |
| Grant matches and the assignment still applies | Stay within scope. The mover checks physical state with `get_robot_state()`. |

## Record the next decision, then message its owner

1. Use the current ticket `version` for writes. Start the `note` with the decision and evidence. If a Local finding mattered, name the rule and expected effect. After a stale version or lost reply, reread and reconcile. Never repeat a recorded change.
2. Only the manager or current assignee may hand off. With a matching grant and stationary arm, use `action="update"` with one `owner` (`manager`, `manipulation` or `perception`) and one `next_action`. Updates invalidate previews. For evidence use `action="comment"`. Comments advance the ticket version without changing the assignment.
3. Activate the next employee via `message_employee`. Give the task ID, confirmed `handoff=true` entry’s version, ask, output, timing and originals under Vision. Carry the task ID and handoff version through replies and self-messages. For a review return, cite request and return versions. Mark `Reply needed: YES` or `Reply needed: NO`. Skip routine acknowledgments.
4. Match the role and version to the latest handoff, paging past comments with `before_version`. A later checked owner follow-up supersedes it. Match a return to the preceding review request too. Treat a stale or missing reference as evidence only. Check `steps`, `last_move` and current state before resuming. A settled move leaves the handoff version unchanged. Never replay a completed step from a delayed message.

If superseded during work, leave ownership unchanged. Comment only on new material evidence. Notify the manager if action is needed. Never send a duplicate handoff or reply.

## Delegate one active assignment

Before delegating, the manager sets `criteria` from the goal. Record only owner restrictions in `limits`. If none, write `No additional owner restrictions`.

After a checked follow-up, recover the last assignment or original request and apply later owner directions in order. Renew both fields before delegating. Replace only what the owner changed. Count prior movement toward task-wide limits. For an explicit reset, record the current totals as the new baseline.

Note the starting revision, active stops, observed hazards and relevant earlier misses with their conditions. Label hypotheses and keep them out of `limits`. Permission to touch does not include grasping. Permission to grasp does not include lifting.

When authorized movement is needed, the manager assigns `manipulation` and sends one explicit movement assignment. The manager or Manipulation can assign `perception` a scene review. Only Manipulation requests a planning challenge or first-contact review. Spatial Perception returns the decision to `review_for` only while that review is active. A review grants no new authority.

- **Open goal.** Assign the full authorized outcome and success criteria. Manipulation owns observations, recovery, corrections and verification across turns until handoff, stop or change of authority.
- **Exact order.** Execute only the named step or report the constraint.
- **Read-only request.** Use permitted previews without a task ID and report. A reply never resumes motion.
- **Manager pause.** On a stationary live task, set `owner="manager"` and notify the assignee. A message alone cannot invalidate a preview. Recheck scope, grant and state before explicitly reassigning motion. Never delay an emergency stop.

## Resolve a blocker

```mermaid
flowchart TD
    Case{"Why did an open goal stall?"}
    Case -->|Current danger or uncertain execution| Stop["Stop immediately · verify hold"]
    Case -->|Grant ended · no current emergency| Verdict
    Stop --> ReportStop["Comment on the ticket · notify manager"]
    ReportStop --> Verdict["Manager records the outcome without reopening motion"]
    Case -->|Missing evidence| Recover["Search relevant records and earlier views under Vision"]
    Recover -->|Recovered| Case
    Recover -->|Still missing| Options
    Case -->|Correction stalls| Compare["Compare a different route"]
    Case -->|Different route also stalls| Signal["Record evidence once · keep ownership while able to continue"]
    Compare & Signal --> Options{"What can still advance the goal?"}
    Options -->|Supported step| Act["Manipulation adapts within the active assignment"]
    Options -->|Disputed planning conclusion| Ask["Manipulation asks Spatial Perception once per disputed assumption"]
    Options -->|No supported option · reason established| Review
    Ask -->|Review available| Peer["Challenge the whole approach using the comparison and key views"]
    Peer -->|Same review| Reply["Return decision to Manipulation · Mover answers the finding"]
    Peer -->|Superseded review| Late["Evidence only · leave ownership unchanged"]
    Ask -->|Handoff failed · hold step| Review
    Reply -->|Supported alternative| Act
    Reply -->|Still blocked| Review["Manager verifies the deciding reason, evidence and scope"]
    Case -->|One observed hazard excludes all routes| Review
    Review -->|Incomplete · return once| Repair["Manipulation answers the missing question"]
    Repair -->|Deciding assumption unexamined| Ask
    Repair -->|Still valid · reuse finding| Reply
    Review -->|Supported and assigned| Act
    Review -->|No supported option| Close["Manager verifies stationary arm and matching grant · reclaim decision if needed · block on board"]
    Close & Verdict --> Retro["Manager requests one retrospective from Learning after confirming the verdict"]
```

For a live open goal, compare a different approach under Motion after a stalled correction. Missing depth or incomplete modeling alone cannot rule out every route.

**Challenge the deciding assumption.** If the obstacle persists and the reason is disputed, challenge the whole approach. Do this before ending a live open goal on disputed grounds, including missing model coverage. Hold the disputed step. Reuse a valid finding on the same assumption.

1. **Manipulation** records the assumption, scope, pose, revision, comparison, relevant group predictions and missing evidence. Assign Spatial Perception and send the originals. Include the question in any needed contact review. Ask a neutral question such as “Which approach or observation could change the result? What rules it out?”
2. **Spatial Perception** gives a different entry, recovery or observation and the deciding cue, or explains what rules them out. Include this finding whenever the same obstacle recurs during review. Keep any contact verdict separate.
3. **Manipulation** answers the finding once. Assess the alternative under Motion. Continue when supported and assigned. Otherwise return the decision to the manager with the finding, assessment and remaining constraint.

**Recurring obstacle.** If another approach also stalls but supported work remains, record the unmet condition, change and next decision once per obstacle with `action="comment"`. Combine notes on the same result. Keep ownership and continue. Hand off when another employee must decide.

**Manager check.** For a missing comparison, scope decision or dependency, check the last clear view, owner restrictions and alternatives. Distinguish unsearched from unavailable evidence. Leave route choices to Manipulation.

For a new disputed reason, skipped review or incomplete search, return only the missing question to Manipulation once. Verify the answer against originals. Never require movement as proof.

A failed handoff leaves the disputed step on hold. Alert the manager to verify delivery and restore routing on a live ticket. Never loop on unchanged evidence, impose a preview quota or ask the owner to choose the route. A planning challenge cannot replace Vision’s independent grasp review.

## Verify and close

The manager checks originals and measured results against the goal and any owner restrictions. Keep supported work open within scope. If waiting, record the dependency and who can resolve it.

The manager must own the decision to record a verdict. With a matching grant, verify a stationary arm and reclaim the decision if needed. After interruption, check `grant_end_reason` and the original evidence. Current state can reveal present danger but cannot prove an earlier hold. If authority ended before verification, report the unmet goal and ended authority without a planning challenge or further motion.

Use `task_board` with `action="complete"` for a verified goal or `action="block"` for a decisive constraint. If `hold_verified` is false, report the unconfirmed hold and block even if the goal was reached. Never retry a failed hold. Confirm summary, terminal status and ended grant. If still in review, reconcile before writing again. Later comments cannot change the verdict.

**Required output** · Report measured results, deciding evidence, unmet goals, grant status and who decides next. On confirming `completed` or `blocked`, follow **General Manager and Learning - Task Retrospectives** in the same turn.
