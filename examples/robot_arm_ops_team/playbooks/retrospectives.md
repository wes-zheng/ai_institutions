# Learning from a closed robot task

For a retrospective or proposal, check `task_board(task_id)` for the objective, `latest_direction`, criteria, limits, summary and recent entries. Require a `completed` or `blocked` verdict. A stop or revocation alone is not a verdict. Never reassign a closed ticket, change its verdict or reopen motion. Never request a test move or fresh image.

Page back with the oldest entry’s version as `before_version`. Read omitted `criteria` or `limits` from the ticket. An empty string means unset. Match requests to the manager’s ID and proposals to Learning’s profile by `sender_id`. Search `read_employee_inbox` after the inbox pre-check and follow `pagination_token` as needed.

For `task_board` comments, give the task ID, `action="comment"`, current `version` and a `note` with the decision and evidence. Reconcile stale or uncertain writes before retrying. For uncertain message delivery, check the ticket and recipient’s inbox. Resend only after confirmed non-delivery. Record unresolved failures.

## Review every closed task

```mermaid
flowchart TD
    Verdict["Manager confirms completed or blocked"] --> Request["Manager requests one retrospective"]
    Request --> Start["Learning checks the assignment against the owner’s request"]
    Start -->|Movement| Compare["Pair recorded forecasts with first results"]
    Start -->|No movement| Claim["Check the deciding claim against the record"]
    Compare & Claim --> Check["Check comparable attempts and earlier findings"]
    Check --> Learn["Learning records what to repeat or change on the ticket"]
    Learn -->|Isolated result or no reliable lesson| Done["Keep on the ticket"]
    Learn -->|Reusable change proposed| Decide["Manager adopts, holds or drops the proposal on the ticket"]
    Decide -->|Adopt| Edit["Manager updates the playbook or role and verifies the saved version"]
    Decide -->|Hold| Gap["Record missing evidence or defer until the active grant ends"]
    Decide -->|Drop| Done
    Edit & Gap -.->|During the next comparable review| Check
```

**Manager** · In the turn that confirms the verdict, send Learning one retrospective request via `message_employee` for every `completed` or `blocked` ticket, even if nothing moved. Report the outcome without waiting for Learning. Never start another retrospective from a review reply.

Ask the question below without suggesting a cause or singling out a step. Include the task ID, the owner’s original request, assignment, recorded forecasts, measured results and final evidence. If interrupted before delegation, say so.

> Given what was known then, what should we repeat and what was the earliest decision worth changing, if any? Comment on the ticket. Reply needed: NO.

For visual decisions, send the earliest informative pair, limiting change and outcome with the question in the final batch under **Robot Arm Team - Visual Perception and Feedback**. If needed, recover the earlier originals from the recipient’s inbox. If nothing moved, send the baseline and last clear view when available. Name missing evidence.

## Review decisions in order

**Learning** · Check the closed ticket for a review. A tracking stamp alone does not count. On a duplicate request, check the manager’s inbox for any proposal and complete only missing work.

1. Compare the original assignment with the owner’s request and later directions. Did the manager’s assumptions or added constraints affect the outcome? For a stall, recover the first sign of the obstacle and the comparison that informed the route. Match each relevant recorded prediction to the first observation after it. Never infer a prediction from the outcome. If nothing moved, check the deciding claim against evidence available then. Name any judgment the record cannot support.
2. Independently identify the earliest decision worth changing, if any. Separate planning, execution and reporting errors. Judge the reason for stopping separately. A successful finish can still hide a missed prediction.
3. Find comparable tickets in earlier review messages and check their entries. Compare independent attempts under matching conditions. Separate simulation from hardware. Multiple reports of one attempt count once. A repeated tool limitation gives no independent confirmation. Never infer mechanical clearance from tracking accuracy.
4. Revisit deferred edits and held proposals when the missing evidence becomes available. For a published finding, check whether it applied, whether the team used it and whether it helped. Check the version used if recorded. Mark unknown use explicitly. If the team missed a clear rule, identify why before proposing more text. If following it repeatedly failed, consider narrowing or retiring it.

**Required output** · Leave one review comment on the original ticket. State what to repeat or change, the conditions, counterevidence, uncertainty and what would change the conclusion. Say when no reliable lesson emerged. Keep isolated results on the ticket.

## Decide on a reusable change

**Learning** · Compare any reusable lesson with the current guidance. Include the decision it would change, expected benefit, supporting tickets and exact edit in the review comment. Only a proposal needing a new decision warrants a separate `message_employee` to the manager. Send the task ID, evidence, affected playbook or role and proposed wording. Ask for a decision on the ticket. Mark `Reply needed: NO`.

**Manager** · Check the evidence and any prior decision. Apply Maintenance in your role. Record one decision and reason on the original ticket. Never repeat a verified edit.

- **Adopt** between grants when independent attempts support a better practice. Edit procedures in playbooks. Clarify existing responsibilities or reporting in roles. Refer any expansion of authority to the owner. For a lesson specific to this setup, use `## Local findings` at the end of the relevant guide. State conditions, action and verification.
- **Hold** when evidence is inconclusive, a grant is active or its status is unknown. Record the missing observation or defer the edit until the grant ends. Revisit at a comparable review when the condition changes.
- **Drop** when the proposal duplicates existing guidance, conflicts with stronger evidence or would change no decision.

Keep task IDs, images, fitted rates and camera-specific coordinates on the ticket.

Read the current text. Replace the affected passage and align related Mermaid diagrams, examples and role references. Preserve unrelated findings. After `edit_playbook_content`, use `read_playbook` at the returned `content_version` to verify the saved version. After `edit_employee_role`, use `read_employee_profile` at the returned `role_version`. Check the text, then record the verified change and version. If verification fails, mark it unconfirmed and reconcile before retrying.
