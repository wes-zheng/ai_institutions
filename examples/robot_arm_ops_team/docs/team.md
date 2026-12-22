# Working with the team

[← Quickstart](../README.md) · [Task Board](#following-the-task) · [Motion grants](#managing-a-motion-grant) · [Retrospectives](#learn-from-a-finished-task) · [Roles](#role-templates) · [Playbooks](#how-the-team-uses-playbooks)

## Send a task to the manager

For a first run, try the [5° hosted move](../README.md#try-one-hosted-move). On **Robot Control → Messages**, choose the manager or a specialist by name and title. If the roster is missing, choose **Load team…**. The inbox and **View profile** follow your selection. Switching recipients keeps each draft and its attachments separate in this tab. Only the manager can receive a new motion grant.

**Plan without moving.** For a new manager draft, **Allow motion** starts checked to the left of **Send message**. Sending it checked grants AI control. The grant event distinguishes hardware from simulation. Uncheck it for a read-only request. The box resets after each send. Sending an unchecked message leaves an existing grant active. Use **Revoke control** first if you need the team to stop. From the simulator's initial pose, try this.

> Compare shoulder lift previews at −3° and +3°. Which target would raise the gripper? Report both predicted height changes and the state revision. Do not move.

**Try a visual investigation.** With a [camera connected](setup.md#connect-a-camera), uncheck **Allow motion** and use **Send message**. In simulation, the camera still shows the real room.

> Investigate how to point the fingertips toward the lens. Ask Spatial Perception to compare alternatives using a fresh photo. Report which visible cue would show progress. Do not move.

Check Spatial Perception’s inbox for the original attachment and the manager’s inbox for the recommendation. The viewer's virtual camera is independent of the physical camera. The team can compare visible features with its predictions, but cannot compute an exact lens angle without knowing the camera pose.

**Authorize a task.** Start in simulation. With the team ready and motors engaged, select the manager, enter a goal and choose **Send message** with **Allow motion** checked. Sending rechecks the team, roles, tools and local state. The server appends the task ID and a simulation label where applicable. The team can start moving immediately. Here’s a one-step example.

> Raise the empty gripper one step. Compare the predicted height changes and choose a measurable lift. Report the measured joint position and estimated height change.

**Delegate a goal.** Sending with **Allow motion** opens a ticket on the [Task Board](#following-the-task). Your original request stays at the top through every handoff. For an open goal, the manager assigns the full outcome with success criteria and your restrictions. Manipulation verifies each move and adapts the route without asking for approval at each step. Only you set a move count or travel limit. The board counts each settled single or group move once and totals absolute travel per joint, including the return path. The team follows your written limits. The controller does not enforce those totals.

**Change the plan.** A follow-up with **Allow motion** checked keeps the ticket and its measurements, invalidates pending moves, ends the current assignment and returns the decision to the manager. The manager updates the criteria and limits before reassigning. Your new directions replace only what you change. Earlier moves still count toward task-wide limits unless you explicitly reset the count. Wait for a stationary arm before sending a change. To interrupt movement, use **Revoke control** or **Emergency stop**.

## Following the task

**Follow the selected inbox.** Choose **Load inbox** if needed. Each row shows the sender’s current name, including when employees message themselves. **You** means no employee sender ID was provided. **Unknown employee** means the ID could not be matched to the roster. Choose **Refresh team** in **AI Organization** to update names. Expand a row to read the full exchange.

The latest inbox page updates automatically while visible. Choose **Check this page** to update an older page. Use **Older** and **Newer** to browse history. Choose **Latest** to return to page 1. New arrivals change this button to **New messages** without moving you.

**Follow a ticket.** Choose **View task** on a message or search **Recent tasks** on the **Task Board** by objective or ID. The original request, grant status and next decision or outcome stay above the selected view. When a grant ends before review, **Why the grant ended** shows the reason alongside the next decision. **Task details** opens automatically when there are success criteria, limits or joint travel to show. Collapse it to make more room for the selected view. Rotations use degrees and gripper travel uses percentage points.

| View | What to check |
|---|---|
| **History** | Read decisions and handoffs, newest first. Names and titles come from the roster saved when the task opened. For entries saved by role alone, a tooltip identifies names from the current verified team. Expand **Planning and execution stamps** to read the employee’s notes in Markdown. |
| **Team messages** | Find messages and replies that include the exact task ID. **Check inboxes** checks for new replies and keeps saved matches. **Search older messages** checks earlier pages. A partial snapshot flags missing pages or inboxes. |
| **Event log** | Compare requests and measured results for this task. **During task** marks observations made under the active grant. A request naming an older task stays with that task even during a new grant. |
| **Progress & timing** | Check the last measured step, pending replies and who decides next. Once motion ends, check the recorded stop. Compare the time from grant to first measured result with the longest gap from one result to the next successful command’s start. Use those timestamps to find messages and captures in the timeline. Expand **Messages and photos** to see how many captured images appeared in messages and the median message time. These times include waiting. |

**Review pending** means the grant ended before a verdict. A stop alone sends no message. Check **Team messages** for a reply. If needed, choose **Draft review request** to prepare a manager message with the original ticket ID and **Allow motion** unchecked. Review it before sending. The manager can finish reporting without affecting another grant. **Completed** and **Blocked** are final verdicts. Keep task IDs private.

Open **Task Board → Event log → Stopped** for a grant’s closing hold. The `hold` snapshot records verification, simulation, revision, reading freshness, settling, motor engagement and fault at that stop. Wait for the stop to finish before switching organizations. The event and grant notice belong to the original team. The dashboard distinguishes **Hold verified** from **Simulated hold**. Without a verified snapshot, a closed ticket shows **Hold unconfirmed**. A missing hardware reading gives `readings_stale: null` and `verified: false`. A verified arm hold says nothing about whether the jaws retained an object.

When a motor fault ends a grant, the ticket’s **Event log** keeps team state checks and captures during fault review. This history grants no control. New observations stop linking at the verdict, a subsequent stop, motor release or arm disconnection.

Open **Server Inspector → All events** for the latest 250 events across tasks, manual controls and joint tests, even before you have a ticket. Choose **Show older events** to go further back or follow a task link to its record. An unfinished request from a previous server run appears as **Unconfirmed**. Check the measured outcome before deciding what to do next.

For a [disputed planning decision](#when-the-first-route-fails), look for the mover’s question, Spatial Perception’s finding and the mover’s answer. A progress comment leaves the assignment unchanged.

**Done** applies to one message. Compare `start_encoder`, `target_encoder` and the measured `encoder` in the ticket’s `move_joint` events and use a fresh view to verify claims about the object. A successful preview or stop alone shows no evidence of travel.

**Motion grant ended** shows the reason, including after reconnecting to the same server session. Choose **View task → Event log** for the related events. Closing or losing all dashboard connections immediately blocks new grants and manual moves. The server revokes an existing grant once the last dashboard update is over six seconds old. Tunnel loss, a motion fault and server shutdown also end the grant. Reconnecting never restores motion permission.

## Managing a motion grant

**One untimed grant** covers the arm across dashboard tabs. Only Manipulation can use it to move the arm through the team’s tools. It starts only on send. Checked follow-ups to the manager use the same ID, as do delegated steps and self-reviews. Unchecked messages and direct notes to specialists give no new permission. End the current grant before starting another. Earlier tickets can still be reviewed.

**Drafts and permission.** Switching organizations clears drafts and attached photos. If a manager draft remains after a task change, arm change or reconnect, review it and recheck **Allow motion** to authorize it again. Switching browser tabs leaves the grant intact.

A ticket is the shared work record. Employees check `task_board(task_id)` before acting on a ticket. A matching grant permits work only within the recorded assignment. The manager must also send an explicit assignment using `message_employee`. Changing a field alone never wakes an employee.

See the [Task Board tool](robot-mcp.md#task-board-tool) for the ticket fields, write rules and handoff versions.

Keep the dashboard open and watch the arm. You can switch tabs or apps while the dashboard stays connected. The server checks the WebSocket independently of the browser’s screen refresh. A connected browser can still answer while the page is unresponsive. The controller rejects stale revisions and overlapping independent commands.

### End control

- **Routine closure** belongs to the manager. For a matching live grant, the controller revokes motion, writes a hold and checks all six motors for healthy readings, stable encoders and zero speed. If the hold fails or cannot be verified, the ticket stays in review with `hold_verified=false`. The manager can record a blocked verdict after review. A retry or restart cannot turn that failure into completion.
- **Emergency stop through MCP** uses `stop_motion()` without arguments. Both the manager and Manipulation can interrupt motion immediately. Check the returned `hold.verified` separately from the grant status. If the call fails or the hold is unconfirmed, alert the operator.
- **Revoke control** immediately withdraws the shared task’s permission and requests a hold. Employees may finish reporting on the same ticket. The grant has no idle timeout. Revoke it if work stalls.
- **Emergency stop** stays at the top right, including while a preview or dialog is open. It cancels motion, ends any grant and requests a hold. **Esc** does the same during motion or a live grant. When idle, **Esc** dismisses the open dialog or expanded view.

A software hold depends on communication with the arm. Motors can remain powered. Keep a physical power cutoff within reach. [Support the arm before releasing motors or exiting](hardware.md#shut-down-safely).

<details>
<summary>Diagram · From the first message to the retrospective</summary>

```mermaid
sequenceDiagram
    participant D as Dashboard
    participant B as Task Board
    participant M as Manager
    participant A as Manipulation
    participant P as Spatial Perception
    participant R as Robot controller
    participant L as Learning
    alt Allow motion unchecked
        D->>M: Message only, no change to a ticket or grant
    else Allow motion checked
        D->>B: Open ticket or append direction for manager
        D->>M: Request with matching task ID
        M->>B: Check grant and apply owner directions in order
        opt Manager needs an independent scene reading
            M->>B: Set criteria and limits, assign review
            M->>P: Ask for an assessment with the originals
            P->>B: Return decision to manager if still assigned
            P-->>M: Send finding
        end
        opt Movement authorized and needed
            M->>B: Assign Manipulation, record criteria and owner limits
            M->>A: Send outcome or exact order with ticket ID and handoff version
            loop While assigned, authorized and a useful step remains
                A->>B: Match the latest assignment and check scope
                opt Independent review needed
                    A->>B: Transfer decision to reviewer
                    A->>P: Send originals and the decision to review
                    P->>B: Record finding and return to mover if still assigned
                    P-->>A: Cite request and return versions with findings
                end
                A->>R: Check state, compare routes and preview exact step
                opt Supported move under the current assignment
                    A->>R: Commit once
                    R-->>B: Count settled step and measured travel
                    R-->>A: Receipt and readings
                    opt Missing image or file needed for the next decision
                        A->>A: Send originals with the goal, forecast and next decision
                        A->>B: Check grant, handoff and last move before resuming
                    end
                    A->>A: Compare readings and any settled view with the forecast
                    opt First route change or recurring obstacle
                        A->>B: Comment with forecast, measured result and next decision
                    end
                end
            end
            Note over D,R: Revoke or emergency stop interrupts at any time
            alt Grant ended during the task
                R-->>B: Mark review pending and link stop evidence
                A->>B: Comment with incident evidence
            else Grant still active
                A->>B: Return decision to manager
            end
            A-->>M: Send decisive originals and outcome together
        end
        opt Interrupted with no manager reply
            D->>M: Operator sends reviewed draft with motion unchecked
        end
        M->>B: Request verdict for original ticket
        opt Matching grant still active
            B->>R: End grant and confirm hold before saving verdict
            R-->>B: Save hold evidence in the task event log
            opt Hold failed or unconfirmed
                B-->>M: Review required · completion unavailable
                M->>B: Record blocked verdict after review
            end
        end
        Note over B,M: Later comments cannot restore motion or change the verdict
        Note over M,L: Request one retrospective after confirming the verdict
        M->>L: Send the owner’s request, assignment, forecasts and results
        L->>B: Check assignment, compare forecasts with results and record review
        opt Comparable earlier finding
            L->>B: Check use and effect or resolve missing evidence
        end
        opt Reusable change proposed
            L->>M: Propose a playbook or role change with supporting evidence
            M->>B: Record the verified version or explain why no edit was made
        end
    end
```

</details>

## Learn from a finished task

After every **completed** or **blocked** ticket, the manager [requests one retrospective](../playbooks/retrospectives.md#review-every-closed-task), even if the arm never moved. The manager reports the verdict without waiting for Learning. The review uses an employee execution.

Look for Learning’s comment in **Task Board → History**. Learning independently checks the assignment against your request, including any constraints the manager added. If the route changed, Learning compares Manipulation’s forecast with the first measurement that prompted the change. For a visual decision, the manager sends Learning the original frames and the outcome together. If nothing moved, Learning checks the reason the team stopped.

One-off observations stay on the ticket. Learning evaluates simulation and hardware separately. For a reusable change, Learning sends a proposal to the manager. Between grants the manager can revise procedures in a playbook or clarify responsibilities in a role. Expanding authority requires your decision. The ticket records the verified version or the reason for holding or dropping the proposal.

On the next comparable task, Learning checks whether the team followed the new guidance and whether it helped. A missed rule and a rule that failed in use call for different fixes. This check uses recorded evidence and requires no extra movement.

To request a change yourself, [message the manager](../README.md#ask-the-manager-to-change-how-the-team-works). You can do this between tasks without waiting for another retrospective.

### Read and compare versions

Open **AI Organization** and select a playbook or open an employee’s **View role**. If it has more than one version, use the version menu to read earlier Markdown. **Compare** starts with the previous version and the selected version. Choose any earlier and later pair. The two line numbers refer to the old and new source. Green **+** and red **−** mark additions and removals. On similar lines, deeper shading highlights the words, numbers or punctuation that changed.

**Read** shows the selected text. Browsing history never changes the active role or playbook. Names and titles stay current. **Refresh team** picks up newer versions. Comparisons run locally on redacted Markdown, with two lines of context and a limit of 250,000 characters and 4,000 lines per version. Longer versions remain readable.

**Diagrams.** In **Read**, switch between **Diagram** and **Source** on any Mermaid block. Use **Expand** for a larger view, **+** and **−** to zoom and **Fit** to see the whole flow. This works for current and past versions of roles and playbooks. **Compare** shows the source changes. If a diagram cannot render, its source stays readable.

The dashboard renders fenced `mermaid` blocks locally as static images using [Mermaid 13.0.0](https://www.npmjs.com/package/mermaid/v/13.0.0) ([MIT license](../static/mermaid.LICENSE.txt)). The [bundled script](../static/mermaid.min.js.gz) is a gzip copy of `dist/mermaid.min.js`. No external rendering service, Node installation or build step is needed. Inbox messages keep code blocks as text.

Changes stay in your hosted organization. The Markdown files here are starting points. Editing a local file alone leaves your hosted team unchanged.

## Role templates

Each specialist role needs exactly one standalone assignment line, either `Specialty: manipulation`, `Specialty: perception` or `Specialty: learning`. Each specialty belongs to one employee. Keep credentials out of instructions.

**Compare templates** can show intentional changes made by the manager. A difference alone needs no repair. Expand a row to review the changes from the organization’s text (−) to the local example (+). Only check the roles and playbooks you want to replace, then choose **Apply selected**. Nothing is preselected. This preserves job titles, tools and each guide’s trailing `## Local findings` section. If an update stops partway, check the saved versions and review the remaining differences. A green check verifies configuration. Read your instructions before authorizing hardware.

| Role | Decisions | Robot MCP access |
| --- | --- | --- |
| [General Manager](../roles/manager.md) | Delegate the goal, verify blockers and results, close the grant, request a review and decide which lessons to adopt | Assign and close tickets, read state, capture, preview one joint, look up a move and stop in an emergency |
| [Manipulation Specialist](../roles/manipulation.md) | Choose the intended contact for a grasp, plan and execute the route across all six joints, and adapt from feedback | Update tickets, observe, preview, move one joint or a group, look up moves and stop in an emergency. The only employee with movement tools |
| [Spatial Perception Specialist](../roles/perception.md) | Interpret images, look beyond the proposed moves when a task stalls and independently assess ambiguous first contact | Review tickets, read state, capture and preview one joint |
| [Learning Specialist](../roles/learning.md) | Review completed and blocked tasks, including the manager’s assumptions, and propose reusable changes | Read the Task Board and comment after motion ends. Originals arrive through messages |

## How the team uses playbooks

Follow the [manager’s response to a blocker](../playbooks/operations.md#resolve-a-blocker), [how the mover adapts](../playbooks/motion.md#choose-a-useful-step) and [when to request a second opinion](../playbooks/vision.md#independent-second-opinion). Employees receive the Mermaid source as part of the playbook text. When a procedure changes, the manager keeps its rule, diagram, examples and affected role references in sync. The diagram summarizes the rule and grants no movement authority.

Employees use `list_playbooks` to find the current guides and `read_playbook` for the decision at hand. A read returns a whole guide. Handoffs carry the decision and evidence without copying guide text.

| Employee | Start with | Open another guide when |
| --- | --- | --- |
| General Manager | [Coordination](../playbooks/operations.md) for live tasks | Vision for image judgments. Motion for disputed feasibility or a missing move receipt. [Task Retrospectives](../playbooks/retrospectives.md) when closing a task or deciding on a proposal. |
| Manipulation | [Motion](../playbooks/motion.md) | Vision for images and grasping. Coordination for assignment changes, handoffs, stalls or closure. A matching photo reply continues unfinished work. |
| Spatial Perception | [Vision](../playbooks/vision.md) | Coordination for handoffs or a planning challenge. Motion for a disputed sweep. |
| Learning | [Task Retrospectives](../playbooks/retrospectives.md) | Check the relevant guide when evaluating a specific decision or proposing a change. |

Manipulation and Spatial Perception choose a Python reference by question. [Image Measurements](../playbooks/image_measurements.md) covers pixel measurements and visible gap forecasts. [Python Geometry Reference](../playbooks/geometry.md) covers preview ranking, pose searches and opposing support. A visual judgment or simple calculation can use the available evidence directly.

**Custom playbooks.** The manager can change procedures while keeping the six required titles. Verification and each send with **Allow motion** check all six. **Install missing** adds only absent titles. Lessons specific to your setup go under `## Local findings` at the end of a guide. Changes confined to that section do not affect the template comparison or grant.

## How the team chooses a move

**Choose the next action.** Manipulation can [explore first](../playbooks/motion.md#choose-a-useful-step) with a bounded noncontact move. If two plausible observations would lead to the same decision, preview that action directly. As soon as a grasp surface is visible, the mover [plans backward from the finish](../playbooks/motion.md#plan-backward-from-the-finish). Which pad would touch first? Would the opposite pad support the object at that height? Compare what each route reveals or avoids and whether the next correction preserves the gain. A projection alone cannot authorize closure.

**Get an independent opinion.** For a live review, the manager or Manipulation assigns the ticket to Spatial Perception before sending a question and the originals. The arm waits. Spatial Perception returns the decision to `review_for` if the same review is still active. A manager’s request cannot transfer movement authority to Manipulation. An unticketed question stays in messages.

**Pause for review.** With the arm stationary, the manager takes ownership on the ticket and notifies the mover. That update invalidates saved previews. The mover can still preview without a task ID. A reply cannot restart motion. The manager must resolve the concern, check scope, pose and grant, and explicitly reassign movement. An unchecked message alone does not pause or revoke control.

### When the first route fails

The team assesses the next step without requiring a full route or numerical depth map. Missing model coverage alone cannot establish an obstruction. When evidence points to a possible intersection, the team holds that step and looks for another way to learn or advance. Unexpected contact stops motion immediately. Once the arm is holding, compare images with measured travel and any available current and load readings. These signals can miss contact.

<details>
<summary>Diagram · Alternatives and planning challenges</summary>

```mermaid
flowchart TD
    Start{"What prevents progress?"}
    Start -->|Danger or uncertain execution| Stop["Stop immediately · verify hold · never replay"]
    Start -->|Grant ended · no current emergency| Ended["Manager reviews evidence · block if the hold is unconfirmed or the goal is unmet"]
    Stop --> Incident["Comment on original ticket · manager reviews outcome"]
    Start -->|Unsupported exact order or binding owner limit| Report["Report the constraint without substitution"]
    Start -->|Correction stalls| Options["Compare different approaches from one pose"]
    Start -->|Different route also stalls| Record["Record evidence on the ticket"]
    Record --> Options
    Start -->|Other planning uncertainty| Options
    Options --> Compare{"Supported alternative within the assignment?"}
    Compare -->|Yes| Act["Manipulation continues under Motion"]
    Compare -->|Specific constraint rules out all routes| Review["Manager checks deciding reason, evidence and remaining scope"]
    Compare -->|Disputed inference or missing model coverage| Ask["Manipulation assigns review · ask Spatial Perception"]
    Ask -->|Review available| Peer["Look beyond the proposed moves for another route or observation"]
    Ask -->|Handoff failed · hold step| Review
    Peer --> Answer["Return decision to mover · assess finding"]
    Answer -->|Supported repair| Act
    Answer -->|No supported route| Review
    Review -->|Incomplete · return once| Repair["Mover answers the missing question"]
    Repair -->|Deciding assumption unexamined| Ask
    Repair -->|Still valid · reuse finding| Answer
    Review -->|Supported and assigned| Act
    Review -->|No supported option| Close["Manager records blocker · close stationary grant"]
```

</details>

If a different approach also stalls on the same obstacle, Manipulation records what changed on the ticket. It continues supported work without messaging the manager for a routine update. A decision about scope or authority still requires a handoff.

In a [planning challenge](../playbooks/operations.md#resolve-a-blocker), Spatial Perception looks beyond the proposed moves. Manipulation evaluates the alternative and continues if supported and assigned. The manager checks whether the finding covers the actual reason for blocking. Reuse a current answer to the same question. Return only a missing question to Manipulation once. A failed handoff leaves the disputed step on hold. One observed hazard can exclude every route. After a pause, movement requires explicit reassignment. In an emergency, the manager or Manipulation calls `stop_motion()` immediately. Other witnesses alert both. A report about a past incident alone never justifies stopping a newer task.

### When a grasp needs a second opinion

Even open jaws can shift an object. Before a move hides a deciding edge, Manipulation checks what either fingertip or shaft could touch along the way. If the last clear view leaves that question unresolved, it looks for a supported observation or another entry that keeps the edge visible. When assessing a close, it compares opposing support across plausible depths, heights and jaw positions.

<details>
<summary>Diagram · Check first contact and opposing support</summary>

```mermaid
flowchart TD
    View["First useful view of a grasp surface"] --> Plan["Compare first touch and opposing support"]
    Plan -->|Weak| Replan
    Plan -->|Hidden| Observe["Choose a view that could change the decision"]
    Observe --> Plan
    Plan -->|Plausible| Path["Check both tips and shafts before a gap disappears"]
    Path -->|Contact risk unresolved| Replan
    Path -->|Approach supported| Approach["Preview and verify the next step"]
    Approach -->|Another correction| Plan
    Approach -->|Ready to assess closing| Support{"Opposing support at first touch?"}
    Support -->|Clear| Verify["Manipulation verifies grant and previews contact intent"]
    Support -->|Known push| Replan["No close · change the approach"]
    Support -->|Ambiguous| Review["Hold close · assign review and send originals"]
    Review --> Return["Give the contact verdict · include a separate alternative if the obstacle recurs"]
    Return -->|Contact supported| Check{"Same proposal and evidence, independently verified?"}
    Return -->|Unclear or unsupported| Replan
    Check -->|No| Replan
    Check -->|Yes| Verify
    Verify -->|All checks pass| Close["Commit the reviewed ID once · verify seating"]
```

</details>

Clear support needs no referral. For an ambiguous grasp, Manipulation must obtain an [independent second opinion](../playbooks/vision.md#independent-second-opinion) from Spatial Perception via `message_employee`. Choose **View task** on the message. On the **Task Board**, match the question and reply to the same task, measured pose, close limit and original photos. A handoff changes the revision even when the arm stays still. Preview again using the current revision. A `supported` reply must explain what rules out the push. Manipulation [checks the evidence independently](../playbooks/motion.md#check-opposing-support-before-closing) and rechecks the grant, scene and preview. A changed proposal or scene needs a fresh assessment. Silence, `unclear` or `unsupported` leaves that close on hold. A different, clearly supported approach can proceed within scope. When the obstacle recurs, the reviewer gives a distinct alternative and deciding cue in the same reply. This suggestion cannot approve a close.

The roles and playbooks require this review. The controller checks the grant and motor readings but cannot determine from the image whether the pads will support the object.

Only Manipulation can request an authorized [contact close](hardware.md#gripper-contact-detection). A motor can reach its target while the object slips away. Check the images after the close even when the detector reports no contact. A requested lift requires a verified jaw hold and visible seating on both pads. Verify seating again after each separately previewed single-joint step. Report retention only when the object follows the jaws clear of its support. Never add a lift just to test retention. Stop on a jam, ejection, slip or unexpected contact.

### Face the camera during a lift

For “make the opening face the camera,” judge the space between the jaws at the **same aperture**. Look for less overlap, distinct inner edges and more visible space relative to jaw size. For “point the fingertips at the camera,” look for more visible tip ends and receding sides. State the interpretation and proceed. Honor explicit angle, height or aperture constraints.

Wrist roll leads opening visibility. Wrist flex leads fingertip pointing. Compare `gripper_orientation` with `predicted_gripper_orientation`. The approach vector points toward the fingertips. The jaw opening vector is a reference direction toward the moving side. The moving tip traces an arc, so the line between tips can differ from this axis. Rolling turns the gap around the approach axis. Opening the jaws alone changes neither axis. The 3D viewer and base vectors cannot establish an exact lens angle.

Suppose the lift succeeds within tolerance but leaves a height difference too small to correct reliably. Revisit any deferred roll proposal at the latest revision. Compare the predicted change in height, tilt, displacement and aperture with the expected effect on overlap. If a supported step remains, verify both the gap and height afterward. Otherwise name the specific conflict and consider the next distinct option. A better view can establish improved visibility without proving exact alignment.

### Using Python for difficult comparisons

The [opposing support check](../playbooks/geometry.md#check-opposing-support) uses Python with measured inputs when available. [Vision](../playbooks/vision.md#approach-touch-or-grasp) covers the same decision by inspection. A calculation can rule out a candidate but cannot prove a grasp. The geometry calculations use standard Python. Image measurements use Pillow when available in the hosted container. If loading an original fails, the reviewer reports what the visible evidence supports. Robot commands go through MCP.

**Compare approaches when choosing a route or when progress stalls.** Use Python directly for simple arithmetic on visible measurements or preview deltas. Open the reference when a method there would help compare options. The [short comparison](../playbooks/geometry.md#compare-the-next-step) ranks options by one measure at a time. If progress toward the target is unknown, compare the travel each option restores or predict what it could reveal. When reach, orientation and support interact, the [full search](../playbooks/geometry.md#search-from-coarse-to-fine) compares poses. Omit `tilt_deg` when the goal leaves the angle free. A first observation or recovery can precede the comparison. Every command still needs its own preview.

**Learn from each view.** Unknown target depth can be a reason to take a bounded observation step. Compare the original and settled images with measured travel. Track the left and right margins separately, matching the finger and nearby edge at the same height. A sideways shift can reduce one margin while total spare width stays constant. Unmatched sections or uncertain depth leave physical fit unresolved. Reset the comparison if the view changed. A newly visible edge can also guide an exploratory move.

The model chooses the cue. With Pillow available, the [image example](../playbooks/image_measurements.md#measure-image-features) tracks a tip and a target separately. Check two fixed landmarks before trusting the comparison. If the change is smaller than the measurement uncertainty, the team compares alternatives instead of assuming progress. Python can [forecast a gap](../playbooks/image_measurements.md#predict-a-visible-gap-from-measured-motion) from comparable observations and measured tip travel. A moving arm in a fixed view can reveal relative depth without yielding an absolute distance. See [learning from comparable views](../playbooks/vision.md#learn-from-comparable-views).

**Offline file processing.** Both providers receive JPEG, PNG and PDF attachments in automatic Python containers. Use only installed packages. [Anthropic lists Pillow, NumPy and pdfplumber](https://platform.claude.com/docs/en/agents-and-tools/tool-use/code-execution-tool#pre-installed-libraries). [OpenAI shows Pillow and NumPy in use](https://developers.openai.com/cookbook/examples/multimodal/image_evals) but does not guarantee a fixed package list. The [file example](../playbooks/image_measurements.md#measure-image-features) checks original bytes for captures and requires an unambiguous filename for other attachments. If decoding fails, report what can be verified visually. WebP is available only to the model.
