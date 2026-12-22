# Robot Arm Operations

I’m using an SO-101 follower to study a **self-evolving AI organization**. Can the team learn from one task and make a better decision on the next?

The hosted team shares a local Task Board. The General Manager assigns the goal to Manipulation, the only specialist that can move the arm. Spatial Perception helps interpret the scene. After each completed or blocked task, the Learning Specialist [reviews what happened](#learn-from-a-finished-task) and the manager can revise a playbook or role. You control the arm, camera and permission to move. To change how the team works, [message the manager](#ask-the-manager-to-change-how-the-team-works).

[Free local move](#start-in-simulation) · [Same move with the hosted team](#try-one-hosted-move) · [Physical arm](#connect-and-test-the-so-101-locally) · [Tests](#verification) · [Share an experiment](../../CONTRIBUTING.md)

**Reference** · [Local MCP](#try-the-robot-mcp-locally) · [Settings](#local-settings) · [Tunnel](#set-up-an-https-tunnel) · [Camera](#connect-a-camera) · [Team setup](#connect-a-dedicated-organization) · [Task Board](#following-the-task) · [Shutdown](#shut-down-safely)

## Start in simulation

**Free local move.** Use Python 3.12 and a browser on macOS, Linux or Windows. Support for Linux and Windows is experimental. Run these commands from the repository root in a fresh Python environment. No account, hardware, LeRobot, camera or tunnel is required.

```sh
python -m pip install -r examples/robot_arm_ops_team/requirements-sim.txt
python examples/robot_arm_ops_team/server.py --simulate
```

The dashboard opens at [127.0.0.1:8765](http://127.0.0.1:8765). Choose **Start simulation**. In **Manual mode**, click **+** once on **Shoulder pan**. The base turns from 0° to 5°. The other five readings stay put. **Local controls ready** in Setup means you can keep experimenting here for free.

![Robot Arm Operations in Manual mode with shoulder pan at 5°, the 3D arm and six joint controls](docs/simulator.png)

### Try one hosted move

**Hosted moves use real model calls.** New accounts include 1,000 credits to try the team. For ongoing experiments, I recommend [adding your own OpenAI or Anthropic API key](#manage-provider-keys) to monitor usage and costs in your provider dashboard. Local controls and setup checks are free.

1. Stay in simulation. Use **−** once to return **Shoulder pan** to 0° if you just tried the local move.
2. [Connect a dedicated organization](#connect-a-dedicated-organization), [start a tunnel](#set-up-an-https-tunnel) and choose **Verify setup**. For the example team, [apply the example roles](#role-templates) and finish the checks until you see **Motion ready**. Leave the camera off.
3. In **Robot Control → Messages**, select the manager, paste the request below and choose **Send message** with **Allow motion** checked.

> In simulation only, ask Manipulation to move shoulder pan from 0° to +5° once. Keep the other joints fixed. If the starting angle differs, report it without moving. Verify the measured result and close the grant.

Choose **View task** to [follow the trial on the Task Board](#following-the-task). Look for a manager-to-Manipulation handoff, one settled shoulder move near +5° with the other joints unchanged, and **Motion grant ended** with a completed outcome. **Done** describes a single message. If the grant stays open, use **Revoke control**.

The manager can report the result while the retrospective is still underway. Leave the server and tunnel running while Learning posts its review in **Task Board → History** and the manager considers any proposal. Choose **Stop tunnel** when you finish.

### What the simulator shows

The simulator models joint motion. It has no object physics, collision detection or virtual camera. Scripted gripper contact cannot establish a successful grasp. A webcam shows your real room. Tunnels, uploads and employee messages use real services even in simulation.

Use `--no-browser` to print the URL or `--port` to choose the first of three consecutive ports. The server remembers the port after a successful start. There is no frontend build. Open **Joint tests** to [test one joint or all six](#connect-and-test-the-so-101-locally). Drag a slider to preview its target and release it to commit. For a numeric target press Enter. Leaving the number field cancels the edit.

The **3D arm view** on **Robot Control** stays visible when you turn on the camera. It shows the six joint readings on a local WebGL 2 model. Drag or use the arrow keys to rotate the view. Double-click or press Home to reset it. These gestures only change the viewpoint. Expanding the arm or camera keeps keyboard focus out of hidden controls. Emergency stop and Revoke control remain available. When the arm is idle, hover over a control to highlight its joint. During motion, each moving joint and its control row light up in green. Hover highlights resume when the arm settles. The gripper gap is approximate.

Choose **Preview move** below the arm to compare a joint target with the current pose without commanding a move. The table estimates the gripper frame's position in millimeters relative to the base. Positive Z points up on a level mount. Try wrist flex and wrist roll from the simulator's starting pose. Flex changes where the tips point. Roll turns the jaw opening around that direction. Opening the jaws leaves the reference frame fixed. Expand **Estimated movement by part** after calculating a preview to see which parts move, the space they could sweep, the omitted hinge and any limiting pair.

The full macOS and Linux installation uses LeRobot’s `RobotKinematics` with Placo. Without that dependency, including in the lightweight simulator, the server applies the same five joint transforms directly. The estimate depends on calibration and model geometry. It cannot establish tabletop height, clearance, contact or a collision-free path.

The [diagram](static/so101.glb) and [reduced kinematic model](static/so101.urdf) are derived from [The Robot Studio's SO-101 follower meshes and joint transforms](https://github.com/TheRobotStudio/SO-ARM100/tree/141aea7bcac2744d92998e30268c413202a56f96/Simulation/SO101) under the [Apache 2.0 license](static/so101.LICENSE.txt).

### How the parts connect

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

## Try the robot MCP locally

Open **Server Inspector → MCP tools** in simulation. Select `get_robot_state` and choose **Run tool**. Then try `preview_joint_move` to compare a target with the current position. **Last exchange** shows the JSON-RPC request, response, timing and errors. Expand **Input and output schemas** to see the contract the SDK advertises.

The inspector sends `tools/list` and `tools/call` through the same MCP SDK and controller as employee requests. Tool calls reject unknown argument names so a typo cannot silently change the requested action. It runs in process, so it works without a tunnel or an employee and does not test public authentication or provider connectivity. Open **Server Inspector → All events** to distinguish local Inspector calls from remote MCP calls.

- For one joint, choose `preview_joint_move`, enter an absolute target and select **Run tool**. Review the prediction, then select `move_joint` → **Review move** → **Move once** with motors engaged. The server checks the reviewed pose and issues a separate local grant for this call. It cannot borrow a team grant. On hardware this moves the physical arm.
- **Stop motion** acts immediately and ends any active grant, including a team's task.
- **Review upload** requires a camera and a connected organization. Confirming `capture_view` uploads a real photo even in simulation. The Inspector shows the attachment descriptor and omits the image bytes.

**Try a contact close in simulation.** With the gripper at 50%, select `preview_joint_move` → **Gripper**, enter **25**, check **Detect contact** and run the preview. Select `move_joint` and verify the contact setting before confirming. Expect contact at the virtual object near 30%. Inspect **Server Inspector → All events** and **Robot Control → Motor diagnostics**. To open, preview **50** with detection off and commit the new move. A second close stays locked until the gripper opens.

### Try coordinated movement in simulation

Start in **Manual mode** with shoulder pan at 0° or 5° and wrist flex at 0°. If the simulator is offline, choose **Start simulation**. In **Server Inspector → MCP tools** choose `preview_joint_group`. Enter **10** for shoulder pan and **−3** for wrist flex. These are absolute targets. Leave the other joints blank. Choose **Run tool**. Compare the endpoint, both tips and the largest sampled offsets of the moving links. The model has no obstacle map. Even a nearly stationary tip can hide a moving elbow.

Select `move_joint_group`, check the same targets and choose **Review move → Move once**. Watch both joints in **Robot Control** and check each result in **Server Inspector → All events**. If the reply is lost, reconnect in the same tab and choose `get_joint_group` to check the last single or group plan. The Inspector keeps the ID for lookup only. A disconnect clears permission to commit the preview. Restarting ends the live lookup. Use the saved event log to review what was recorded. Never replay a move to find out whether it ran.

The simulation interpolates two to six absolute targets on one clock. The slowest joint sets the duration. Each update checks commanded and held joints. A tracking error, timeout, stale reading or stop interrupts the group. On hardware, [validate the arm under supervision](#supervised-hardware-trial) before granting team control. Starting the server grants no motion. Intentional jaw contact always uses a separate single-joint command.

## Local settings

Start the server and use **Setup**. The server creates `local/.config` beside the example’s source files and remembers your choices across restarts. Git ignores the entire `local/` directory. **Keep this file private. It contains plaintext API keys.** On macOS and Linux the server limits file access to your user. On Windows use a folder private to your account.

You can also edit `local/.config` with the server stopped. It uses one `NAME=value` per line. Saved values take precedence over exported defaults.

| Setting | How to set it |
| --- | --- |
| `ARM_PORT`, `ARM_ID` | In **SO-101 follower**, save the serial port and calibration ID or connect the arm. |
| `PROMPT_FUNCTIONS_API_KEY`, `PROMPT_FUNCTIONS_ORGANIZATION_ID` | In **Prompt Functions**, [connect an organization](#connect-a-dedicated-organization). Listing organizations alone leaves the saved connection unchanged. |
| `ROBOT_MCP_API_KEY` | The server generates this private signing key and replaces it when switching organizations or choosing **Clear saved connection**. Keep it local. |
| `ROBOT_ACCESS` | Keep this set to `scoped`. The server replaces a signing key that lacks this marker. |
| `TUNNEL_PROVIDER` | In **HTTPS tunnel**, start a tunnel with `cloudflare` or `hostc`. Setup preselects the saved provider when installed. |
| `MOTOR_ORIGINAL_P_<profile>` | [Motor tuning](#motor-tuning) saves each joint’s original P before its first edit. The profile matches the calibration ID and joint calibration, even if the USB port changes. |
| `GRIPPER_REFERENCE` | **Calibrate contact** saves the [empty travel reference](#gripper-contact-detection) after both passes and reopening succeed. |
| `DASHBOARD_PORT` | Start with `--port` to change the default of `8765`. |

### Local history

Open **Server Inspector → Local data** to review saved stills, storage use and record counts. Choose **View task** on a linked capture to open its ticket. A photo taken during a task may be unrelated to the move.

The dashboard uses Python’s built-in SQLite support. Keep `local/` private. Its files are unencrypted and persist when you disconnect or clear a saved connection.

| File | Contents |
| --- | --- |
| `local/tasks.sqlite3` | Requests, employee names and titles, directions, criteria, limits, decisions and measured progress on the [Task Board](#following-the-task). |
| `local/history.sqlite3` | Requested JPEGs and their original context, upload keys, events and the latest task messages the dashboard has read. The live preview is never recorded. |

Records are separated by organization. Without a selection you see only captures and events saved outside an organization. File sizes include all organizations. Message snapshots require the exact task ID in the text or response. Use **Team messages → Check inboxes** and **Search older messages** to fill gaps from Prompt Functions. An attachment needs a matching local upload key for a preview. A missing original cannot be recovered from the key alone.

History grows as you work. Stop the server before backing up or deleting either database. Deleting a file removes that history for every local organization. It leaves hosted records intact. If storage fails, the dashboard warns you. Check free space and folder permissions before relying on the archive.

Restarting disconnects the physical arm and camera and clears motion authorization. A running [HTTPS tunnel](#set-up-an-https-tunnel) reconnects automatically.

## Set up an HTTPS tunnel

Open **Setup → HTTPS tunnel** to create a temporary HTTPS address for the robot MCP server and phone camera. AI employees use MCP to inspect the arm, request camera views and move joints when you authorize a task. The dashboard stays on your computer. Choose one provider. Neither requires an account.

- [Cloudflare Quick Tunnel](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/) uses [cloudflared](https://developers.cloudflare.com/tunnel/downloads/).
- [hostc](https://hostc.dev/) uses [Node.js](https://nodejs.org/en/download) 22.1 or newer with npx. **Start tunnel** fetches and runs the pinned CLI without a global npm install.

Setup checks for installed tools. If yours is missing, use the installer link or copy the command shown for your system when available. After installing, choose **Check again**. If your PATH changed, restart the dashboard from a terminal that can find the tool. Commands using `export PATH` apply only to the current shell.

Choose **Start tunnel** and wait for the hostname. The tunnel persists across server restarts. A local helper rejects requests while the server is offline. On startup the server uses `local/.tunnel` to reconnect to the helper and reuse the link. **Keep this file private. Do not edit or delete it.**

Choose **Stop tunnel** to close the link or switch providers. If you already quit, restart the server to reach this button. A provider failure or computer shutdown can also end the tunnel. Check **Connection diagnostics** and start a new tunnel if needed. If a provider is rate limited, try the other one.

After a server restart or tunnel loss, pair the phone again if you use it. Choose **Verify setup** and follow the [repair shown for each role](#connect-a-dedicated-organization). If the hostname and robot key are unchanged, the team can usually keep its existing connection. Motion requires a fresh grant.

## Connect a camera

Choose a source in **Setup → Operation readiness → Camera feed** or **Robot Control → Camera**. Both control the same feed. The readiness check turns green when fresh frames arrive.

- **Computer camera** asks the browser for permission to use your webcam.
- **Phone camera** needs a [running tunnel](#set-up-an-https-tunnel). Scan the single-use QR code within two minutes. On an iPhone, tap **Start camera** in Safari, allow access and keep the page in the foreground. After locking or switching apps, tap **Resume camera**. If the page was reloaded, pair again.
- **Turn off camera** in Setup or **Camera off** on Robot Control disconnects the current camera.

Choose **Expand camera view** to enlarge the live feed. The 3D view and camera expand one at a time. Expanding does not take a photo or restart the stream. When the arm is still, select **Capture**. The server checks joint readings immediately before and after the camera request. It rejects a move in progress or a changed revision. It leaves geometry unknown if fresh, stationary encoder readings don’t agree. A disconnected dashboard hides the preview until it reconnects. Click a thumbnail to enlarge the image. Use the capture ID, source, time and arm revision to tell frames apart. Several photos can share a revision. In a message, **Capture context differs** flags a mismatch against the saved original. Review the modeled pose at capture separately from forwarded values. If the original is no longer available, its context cannot be verified. Use the arrows or the ← and → keys to browse recent captures. Opening an image in a message limits browsing to that message’s locally available images. Other files still show their attachment details.

The phone sends frames through the selected provider. For [hostc’s 1 MiB WebSocket limit](https://github.com/akazwz/hostc#limits), the phone reduces JPEG quality if needed. The webcam sends frames over loopback. Previews stay out of Prompt Functions. An MCP capture or a still attached to a message to any employee triggers an upload. Concurrent requests for the same capture share an upload and reuse its attachment key. If the upload fails, the still stays in the local gallery. The live gallery shows the last 16 captures. [Local history](#local-history) keeps the originals across restarts. If a selected photo leaves the gallery, sending pauses until you remove or replace the attachment. Uploaded attachments, messages, roles and playbooks remain in Prompt Functions.

### How employees see a photo

`capture_view()` uploads one still and returns its attachment key and capture context. The `sha256` value identifies the original JPEG bytes even if Python sees a different filename. By default, `include_image` is `false`. For an immediate review, pass `{"include_image": true}` to receive the same JPEG in an MCP image block alongside the descriptor. The server keeps image bytes out of the event logs and returns only the descriptor in **Server Inspector → MCP tools**. An Inspector upload requires the camera source and organization you confirmed. If either changes, review the request again.

The connector decides whether the employee sees the inline JPEG. Routine checks can finish in that turn. When a small difference could change a decision, the reviewer can [measure the originals in Python](playbooks/image_measurements.md#measure-image-features). Seeing a photo inline or reading a key from an inbox does not guarantee that Python has the file.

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

## Connect a dedicated organization

Use a dedicated organization because setup grants robot access and can remove it from employees outside the team. Your own role and playbook wording can stay in place. You can connect without a tunnel or hardware.

In **Setup → Prompt Functions**, enter your **Prompt Functions user API key** and choose **List organizations**. If you need a key, follow [steps 1 and 2 of the quickstart](../../api/README.md#1-create-an-account-and-sign-in). If you see ••••••••, the dashboard already has a saved user key.

- For an existing team, select it under **Organization** and choose **Connect organization**.
- For a new team, choose **Create organization**. This form opens automatically if your list is empty. Name the team and choose **Create and connect**. Prompt Functions adds a manager and two starter playbooks. The team starts on **Account credits**. You can [add provider keys](#manage-provider-keys) at any time after connecting.

**Connect organization** validates and saves your selection. Switching organizations clears drafts and attached captures so a message cannot carry over to a different team. It does not wait for the roster, playbooks or inboxes. Open **AI Organization** to load the team and selected inbox. **Robot Control** opens the manager’s inbox by default and checks the team before enabling motion.

In the [HTTPS tunnel card](#set-up-an-https-tunnel), choose **Start tunnel** if no tunnel is running. **Operation readiness** stays visible throughout setup. **Live status** tracks the follower connection, motor engagement, gripper contact calibration, the HTTPS tunnel and the camera feed. **Team setup** shows the latest organization checks.

With **Account credits**, the **Prompt Functions** card and **Messages** show the balance. It refreshes every 30 seconds while connected and after replies. Choose **Retry** in Setup if the balance is unavailable. At zero credits or below, [add a provider key](#manage-provider-keys) to keep messaging. With **Provider billing**, Setup shows which providers the team uses and hides the credit balance.

**Before sending a message**, choose **Verify setup**. It checks which billing method is configured without testing the provider keys. A failed balance lookup leaves local controls available.

```mermaid
flowchart TD
    Setup["Operation readiness"] --> Live["Live status"]
    Live -->|Simulator| Sim["Start simulation"]
    Live -->|SO-101| Arm["Connect and engage"]
    Arm -->|If needed · empty jaws| Cal["Calibrate contact"]
    Arm -->|Support arm · disconnect| Offline["Motors released"]
    Offline -->|Optional| Tune["Motor tuning · Read gains"]
    Tune -->|Apply or restore P| Offline
    Live --> Tunnel["Start tunnel"]
    Live --> Camera["Camera feed"]
    New["Create and connect · account credits"] --> Connected["Connected · show billing method"]
    Org["Connect organization"] --> Connected
    Connected -.->|Optional · now or later| Keys["Manage provider keys"]
    Keys -->|Save changes| Charges["Account credits or provider billing"]
    Connected --> Verify["Verify setup"]
    Tunnel --> Verify
    Verify -.-> Charges
    Verify -.->|Custom functions| Warning["Show affected employees · external client needed"]
    Verify -->|Missing required titles| Install["Install missing"]
    Verify -->|Duplicate or unreadable| Resolve["Resolve issue and verify again"]
    Install --> Verify
    Verify -.->|Different wording · optional| Compare["Compare templates · choose individual roles or guides"]
    Compare -->|Apply selected| Verify
    Verify -->|Six readable guides| Manager["Connect manager tools if needed"]
    Manager --> Roles["Specialist roles and tools"]
    Roles -->|Missing or duplicate| Staff["Ask manager to staff · uses a model"]
    Roles -->|Missing robot tools or Python| Align["Connect specialist tools"]
    Roles -->|Custom or duplicate interpreter| Custom["Review automatic container in Prompt Functions"]
    Custom --> Verify
    Staff -->|After reply| Check
    Roles -->|Stale endpoint or extra access| Sync["Reconnect organization"]
    Roles -->|Assignments current| Check
    Align & Sync -->|After updates or a tunnel change| Check["Verify setup and check live status"]
```

1. **Verify setup** reads the roster, roles, tools and [robotics playbooks](#how-the-team-uses-playbooks). It makes no model calls. Differences from the example text appear separately under **Example templates**. Keep your wording or review the differences.
2. Under **Robotics playbooks**, choose **Install missing** for missing titles. Resolve duplicate titles or unreadable versions before continuing.
3. For a new organization, use **Compare templates** to review and apply the [manager role](roles/manager.md) if you want the example workflow. Choose **Connect manager tools** when needed. Tool changes always leave role and playbook text intact.
4. Under **Specialist roles and tools**, choose **Ask manager to staff** for missing or duplicate assignments. This uses a model. The manager needs robot tools and all six guides installed. After the reply, the dashboard checks the team again. Review the specialist roles under **Compare templates** to adopt the examples.
5. Choose **Connect specialist tools** for missing tools. For stale access or robot access outside the team, use **Reconnect organization**. It also connects the manager and removes `robot_arm` access from other employees. Both actions add missing Python tools for Manipulation and Spatial Perception and preserve unrelated tools and existing automatic container settings. For a custom container ID or duplicate interpreters, configure a single `{"type":"code_interpreter"}` in Prompt Functions first.
6. Open **AI Organization** to inspect the roster, tool names, inboxes and playbooks. Choose **View role** or a playbook to read its Markdown. Expand a message to see the response and attachment details. Saved captures open full-size.

**Custom function tools detected** lists the employees and functions that need an external application to run calls and submit results through the Prompt Functions message API. A message can wait indefinitely without that application. The warning leaves tools, readiness and permissions unchanged. MCP, web search and hosted Python work without this extra step.

If the tunnel changes during a tool update, setup stops further writes. Check the new address, choose **Verify setup** and reconnect any employees still using the old address.

During a grant, verification checks for changes to the actual instructions and access in effect when you authorized it. A change to a participating role, assignment, required tool access or shared guide text requests a hold and revokes control. So does a missing or duplicate required guide. A temporary guide read failure prevents a new authorization but leaves an existing grant unchanged.

Once assignments match, **Specialist roles and tools** lists the employee responsible for each specialty. **Motion ready** means you can use **Allow motion** on a manager message for a pose change. **Ready** also requires a live camera and [gripper contact calibration](#gripper-contact-detection). **Contact recorded** means another close is locked until a measured opening. Coordinated hardware moves also need an empty gripper. Simulation provides a virtual reference. The two endpoint addresses reflect the local tunnel status. Use an observation request and a phone preview to test remote access.

### Manage provider keys

After connecting, open **Setup → Prompt Functions → Manage provider keys**. Enter an OpenAI key, an Anthropic key or both. Review the billing preview and choose **Save changes**. You can do this before or after your first trial.

Prompt Functions stores the keys with the organization. The dashboard shows which providers are configured and keeps their keys out of `local/.config`. Employees use only the configured providers. Each provider bills you directly. Monitor usage and costs in the [OpenAI dashboard](https://platform.openai.com/usage) or [Claude Console](https://platform.claude.com/usage). For photo measurements, the provider key needs file upload and code execution access. **Verify setup** checks the tool configuration without uploading a file or testing those permissions.

To replace a key, paste a new one. Leave a field blank to keep its current setting. Select **Remove** and save to remove a key. Removing the last key switches the team back to Prompt Functions credits.

### Ask the manager to change how the team works

I recommend telling the General Manager what you want in plain language. The manager uses the [two writing standards](../playbooks/README.md) to decide whether to change a shared procedure or an employee’s responsibilities, then checks the saved version. You can ask directly without waiting for a retrospective.

Between tasks, open **Robot Control → Messages** and select the manager. Enter your request, uncheck **Allow motion** and choose **Send message**. The box resets after each send. Clearing it leaves any existing grant active.

> When a joint misses its target, please put the requested and measured positions side by side in the first line of your report. Make this our usual practice and tell me what you changed.

You can [compare versions](#read-and-compare-versions) in **AI Organization**. Changes stay in your hosted organization. The Markdown files here are starting points. You can edit them if you prefer. Editing a local file alone leaves your hosted team unchanged.

### Read and compare versions

Open **AI Organization** and select a playbook or open an employee’s **View role**. If it has more than one version, use the version menu to read earlier Markdown. **Compare** starts with the previous version and the selected version. Choose any earlier and later pair. The two line numbers refer to the old and new source. Green **+** and red **−** mark additions and removals. On similar lines, deeper shading highlights the words, numbers or punctuation that changed.

**Read** shows the selected text. Browsing history never changes the active role or playbook. Names and titles stay current. **Refresh team** picks up newer versions. Comparisons run locally on redacted Markdown, with two lines of context and a limit of 250,000 characters and 4,000 lines per version. Longer versions remain readable.

**Diagrams.** In **Read**, switch between **Diagram** and **Source** on any Mermaid block. Use **Expand** for a larger view, **+** and **−** to zoom and **Fit** to see the whole flow. This works for current and past versions of roles and playbooks. **Compare** shows the source changes. If a diagram cannot render, its source stays readable.

The dashboard renders fenced `mermaid` blocks locally as static images using [Mermaid 13.0.0](https://www.npmjs.com/package/mermaid/v/13.0.0) ([MIT license](static/mermaid.LICENSE.txt)). The [bundled script](static/mermaid.min.js.gz) is a gzip copy of `dist/mermaid.min.js`. No external rendering service, Node installation or build step is needed. Inbox messages keep code blocks as text.

### Role templates

Each specialist role needs exactly one standalone assignment line, either `Specialty: manipulation`, `Specialty: perception` or `Specialty: learning`. Each specialty belongs to one employee. Keep credentials out of instructions.

**Compare templates** can show intentional changes made by the manager. A difference alone needs no repair. Expand a row to review the changes from the organization’s text (−) to the local example (+). Only check the roles and playbooks you want to replace, then choose **Apply selected**. Nothing is preselected. This preserves job titles, tools and each guide’s trailing `## Local findings` section. If an update stops partway, check the saved versions and review the remaining differences. A green check verifies configuration. Read your instructions before authorizing hardware.

| Role | Decisions | Robot MCP access |
| --- | --- | --- |
| [General Manager](roles/manager.md) | Delegate the goal, verify blockers and results, close the grant, request a review and decide which lessons to adopt | Assign and close tickets, read state, capture, preview one joint, look up a move and stop in an emergency |
| [Manipulation Specialist](roles/manipulation.md) | Choose the intended contact for a grasp, plan and execute the route across all six joints, and adapt from feedback | Update tickets, observe, preview, move one joint or a group, look up moves and stop in an emergency. The only employee with movement tools |
| [Spatial Perception Specialist](roles/perception.md) | Interpret images, look beyond the proposed moves when a task stalls and independently assess ambiguous first contact | Review tickets, read state, capture and preview one joint |
| [Learning Specialist](roles/learning.md) | Review completed and blocked tasks, including the manager’s assumptions, and propose reusable changes | Read the Task Board and comment after motion ends. Originals arrive through messages |

The [opposing support check](playbooks/geometry.md#check-opposing-support) uses Python with measured inputs when available. [Vision](playbooks/vision.md#approach-touch-or-grasp) covers the same decision by inspection. A calculation can rule out a candidate but cannot prove a grasp. The geometry calculations use standard Python. Image measurements use Pillow when available in the hosted container. If loading an original fails, the reviewer reports what the visible evidence supports. Robot commands go through MCP.

### How the team uses playbooks

Follow the [manager’s response to a blocker](playbooks/operations.md#resolve-a-blocker), [how the mover adapts](playbooks/motion.md#choose-a-useful-step) and [when to request a second opinion](playbooks/vision.md#independent-second-opinion). Employees receive the Mermaid source as part of the playbook text. When a procedure changes, the manager keeps its rule, diagram, examples and affected role references in sync. The diagram summarizes the rule and grants no movement authority.

Employees use `list_playbooks` to find the current guides and `read_playbook` for the decision at hand. A read returns a whole guide. Handoffs carry the decision and evidence without copying guide text.

| Employee | Start with | Open another guide when |
| --- | --- | --- |
| General Manager | [Coordination](playbooks/operations.md) for live tasks | Vision for image judgments. Motion for disputed feasibility or a missing move receipt. [Task Retrospectives](playbooks/retrospectives.md) when closing a task or deciding on a proposal. |
| Manipulation | [Motion](playbooks/motion.md) | Vision for images and grasping. Coordination for assignment changes, handoffs, stalls or closure. A matching photo reply continues unfinished work. |
| Spatial Perception | [Vision](playbooks/vision.md) | Coordination for handoffs or a planning challenge. Motion for a disputed sweep. |
| Learning | [Task Retrospectives](playbooks/retrospectives.md) | Check the relevant guide when evaluating a specific decision or proposing a change. |

Manipulation and Spatial Perception choose a Python reference by question. [Image Measurements](playbooks/image_measurements.md) covers pixel measurements and visible gap forecasts. [Python Geometry Reference](playbooks/geometry.md) covers preview ranking, pose searches and opposing support. A visual judgment or simple calculation can use the available evidence directly.

**Follow the movement loop.** Motion guides Manipulation through choosing, previewing, executing and checking each move. Vision explains how to interpret what changed. Manipulation can approach, restore useful travel or reveal a hidden feature, even if the arm temporarily moves farther from the target. An exact command stays exact. A mechanical jam requires a stop.

**Compare approaches when choosing a route or when progress stalls.** Use Python directly for simple arithmetic on visible measurements or preview deltas. Open the reference when a method there would help compare options. The [short comparison](playbooks/geometry.md#compare-the-next-step) ranks options by one measure at a time. If progress toward the target is unknown, compare the travel each option restores or predict what it could reveal. When reach, orientation and support interact, the [full search](playbooks/geometry.md#search-from-coarse-to-fine) compares poses. Omit `tilt_deg` when the goal leaves the angle free. A first observation or recovery can precede the comparison. Every command still needs its own preview.

**Learn from each view.** Unknown target depth can be a reason to take a bounded observation step. Compare the original and settled images with measured travel. Track the left and right margins separately, matching the finger and nearby edge at the same height. A sideways shift can reduce one margin while total spare width stays constant. Unmatched sections or uncertain depth leave physical fit unresolved. Reset the comparison if the view changed. A newly visible edge can also guide an exploratory move.

The model chooses the cue. With Pillow available, the [image example](playbooks/image_measurements.md#measure-image-features) tracks a tip and a target separately. Check two fixed landmarks before trusting the comparison. If the change is smaller than the measurement uncertainty, the team compares alternatives instead of assuming progress. Python can [forecast a gap](playbooks/image_measurements.md#predict-a-visible-gap-from-measured-motion) from comparable observations and measured tip travel. A moving arm in a fixed view can reveal relative depth without yielding an absolute distance. See [learning from comparable views](playbooks/vision.md#learn-from-comparable-views).

**Offline file processing.** Both providers receive JPEG, PNG and PDF attachments in automatic Python containers. Use only installed packages. [Anthropic lists Pillow, NumPy and pdfplumber](https://platform.claude.com/docs/en/agents-and-tools/tool-use/code-execution-tool#pre-installed-libraries). [OpenAI shows Pillow and NumPy in use](https://developers.openai.com/cookbook/examples/multimodal/image_evals) but does not guarantee a fixed package list. The [file example](playbooks/image_measurements.md#measure-image-features) checks original bytes for captures and requires an unambiguous filename for other attachments. If decoding fails, report what can be verified visually. WebP is available only to the model.

**Custom playbooks.** The manager can change procedures while keeping the six required titles. Verification and each send with **Allow motion** check all six. **Install missing** adds only absent titles. Lessons specific to your setup go under `## Local findings` at the end of a guide. Changes confined to that section do not affect the template comparison or grant.

### Access and data

The dashboard listens only on loopback. The next port serves the phone page, its camera-only WebSocket and authenticated `POST /mcp` using the Python MCP SDK with buffered JSON responses. The helper uses automatically assigned loopback ports and forwards public traffic only to this second server. Cloudflare uses the third configured port for a local readiness check. Choose a provider you trust with camera traffic and MCP credentials. Keep the pairing code private.

**Disconnect organization** hides the local tickets and pauses organization access and remote robot MCP requests for this server session. The arm, camera and tunnel stay connected. Choose **Connect organization** to resume with the same selection and keys.

**Clear saved connection** removes the saved user key and organization ID, hides that organization’s local history and replaces the robot key. Your hosted organization and user API key remain active. After connecting again, choose **Verify setup** and repair any outdated access.

The server derives a separate credential for each role with robot access. Prompt Functions stores these credentials in the corresponding employee tool settings. The local server checks which tools a credential allows. A credential authorizes its holder without verifying the caller’s identity. The manager also has organizational privileges to inspect and change employee settings. Keep the team and its tools trusted.

The local signing key itself cannot authenticate to `/mcp`. After a key change, verify and repair team access even if the hostname stayed the same. Editing a role leaves tool assignments and issued credentials in place. After changing a specialty, choose **Verify setup** and review the tool repairs before granting motion. When changing operators or if a credential is exposed, revoke control, stop the tunnel and choose **Clear saved connection** before reconnecting.

## Send a task to the manager

For a first run, try the [5° hosted move](#try-one-hosted-move). On **Robot Control → Messages**, choose the manager or a specialist by name and title. If the roster is missing, choose **Load team…**. The inbox and **View profile** follow your selection. Switching recipients keeps each draft and its attachments separate in this tab. Only the manager can receive a new motion grant.

**Plan without moving.** For a new manager draft, **Allow motion** starts checked to the left of **Send message**. Sending it checked grants AI control. The grant event distinguishes hardware from simulation. Uncheck it for a read-only request. Sending an unchecked message leaves an existing grant active. Use **Revoke control** first if you need the team to stop. From the simulator's initial pose, try this.

> Compare shoulder lift previews at −3° and +3°. Which target would raise the gripper? Report both predicted height changes and the state revision. Do not move.

**Read the arm in 3D.** The server uses the same joint positions and model transforms as the yellow arm in the dashboard. Employees receive named coordinates, so rotating the viewer has no effect on their calculations. The origin is the robot base. At the zero pose +X points forward and +Y points left when facing forward. +Z points up on a level mount.

| Tool | Spatial information |
| --- | --- |
| `get_robot_state` | `arm_landmarks_mm` gives estimated XYZ for the six joint pivots and the two fingertips, rounded to millimeters. Unavailable geometry is null. |
| `preview_joint_move` | `predicted_arm_landmarks_mm` gives the same points for the primary target at the nearest encoder position. Out-of-range targets return no prediction. |
| `preview_joint_group` | Estimates a simultaneous path, including both tips, the final pose and maximum sampled link offsets. A sequential plan with the same endpoint can sweep a different region. |
| `capture_view` | The photo’s attachment context includes the revision, simulation flag and landmarks when fresh readings agree before and after capture. The image shows the physical scene even in simulation. |

A single-joint preview gives signed base-frame XYZ changes for `fixed_tip` and `moving_tip` in `tip_displacements_mm` when available. Group previews put these changes in `preview.tip_displacements_mm` and each joint’s tracking estimates in `preview.precision`. Tip displacements are endpoint changes. `max_link_displacement_mm` estimates peak travel by link. `compare_landmark` only applies to plans in `compare`.

For example, preview opening the gripper. Only `moving_tip` changes. The `fixed_tip` and the nearby tool reference `gripper_position_mm` stay still. In `gripper_orientation`, `approach` and `jaw_opening` are unit vectors for pointing and opening direction. `elevation_deg` measures pointing above horizontal. The jaw hinge uses nominal travel, so the tip coordinates cannot establish actual gap width, contact or clearance.

**Compare two routes without moving.** These are `preview_joint_move` arguments for an MCP client. The **Server Inspector** has a single-target form. Start at the initial simulated pose and replace `state_revision` with the value from `get_robot_state`. Both plans start at the same pose. The second assumes the elbow stops 12 encoder counts short.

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

In the [tested example](tests/test_mcp.py), the elbow raises both tips and the wrist gives back part of that gain. Compare the net height change after both steps, including the shorter elbow travel. Neither projection moves the arm or grants permission.

Compare up to four plans of six steps each. The returned `comparisons` show intermediate positions, full gripper orientation, moving parts and precision requirements. With `compare_landmark` set to `both_tips`, each valid step gives signed XYZ changes for `fixed_tip` and `moving_tip` in `tip_displacements_mm`. Selecting one tip or joint instead gives `landmark_displacement_mm`. Values are relative to that step’s start in base millimeters, including assumed shortfall. Add steps for the net change. Omit the selector to get the reference point `gripper_position_mm` instead. Read elevation from `gripper_orientation.elevation_deg`. An `issue` ends that projection. These are estimates at each step, with no path or collision check. The team verifies one command at a time and replans from its measured result. The model can compare tilt and displacement from the starting position. It cannot measure center of gravity.

**Compare the moving parts.** Each preview and successful projected step includes `max_link_displacement_mm`. Each key names a moving link by its driving joint. For a single rotation, the server uses the dashboard model’s bounding boxes to estimate the greatest straight-line displacement from the starting pose during the step. The wrist roll link includes the fixed jaw. The gripper link is the moving jaw. Even with zero change in reference position, the jaws can move. Compare the nominal plan as well as any assumed shortfall.

**Compare modeled gaps.** With Coal available through the full LeRobot installation, single, projected and group previews include `model_link_gaps`. The server samples up to 17 poses including the endpoints, using the dashboard surfaces and skipping neighbors joined at a pivot. It reports the closest pair, the closest affected pair and any additional gaps that round to zero. The primary and group previews name the moving pivots whose adjacent surfaces are skipped in `excluded_hinges`. Match `links` across previews and check `relative_pose_changes`. Compare `start_mm`, `sampled_min_mm` and `end_mm` together. Primary previews give the endpoint `trend`. In comparisons, use the two endpoint values directly. A gap can open overall and still narrow along the way. The lightweight install returns `null` without Coal.

These estimates exclude loose cables, carried objects, flex, calibration error and surrounding obstacles. `sampled_zero` distinguishes a new zero during the sweep (`new`) from two cases already present at the start. With `fixed_at_start` the pair stays fixed relative to itself. With `changing_at_start` the move changes that interface. Check it even if the endpoint gap opens. The value `none` means no sampled zero for that pair. A zero can mean touching, modeled overlap or rounding to 0.1 mm. A fixed pair already at zero can coexist with a new zero elsewhere. Check both. A pair missing from the sampled list may still contribute to the [single-joint lower bound](#modeled-link-distances). Sampling can miss contact. Keep `collision_checked=false` in mind even when a gap increases. Validate the model against the physical arm before relying on its dimensions.

**Try a visual investigation.** With a camera connected, uncheck **Allow motion** and use **Send message**. In simulation, the camera still shows the real room.

> Investigate how to point the fingertips toward the lens. Ask Spatial Perception to compare alternatives using a fresh photo. Report which visible cue would show progress. Do not move.

Check Spatial Perception’s inbox for the original attachment and the manager’s inbox for the recommendation. The viewer's virtual camera is independent of the physical camera. The team can compare visible features with its predictions, but cannot compute an exact lens angle without knowing the camera pose.

**Authorize a task.** Start in simulation. With the team ready and motors engaged, select the manager, enter a goal and choose **Send message** with **Allow motion** checked. Sending rechecks the team, roles, tools and local state. The server appends the task ID and a simulation label where applicable. The team can start moving immediately. Here’s a one-step example.

> Raise the empty gripper one step. Compare the predicted height changes and choose a measurable lift. Report the measured joint position and estimated height change.

**Delegate a goal.** Sending with **Allow motion** opens a ticket on the [Task Board](#following-the-task). Your original request stays at the top through every handoff. For an open goal, the manager assigns the full outcome with success criteria and your restrictions. Manipulation verifies each move and adapts the route without asking for approval at each step. Only you set a move count or travel limit. The board counts each settled single or group move once and totals absolute travel per joint, including the return path. The team follows your written limits. The controller does not enforce those totals.

**Change the plan.** A follow-up with **Allow motion** checked keeps the ticket and its measurements, invalidates pending moves, ends the current assignment and returns the decision to the manager. The manager updates the criteria and limits before reassigning. Your new directions replace only what you change. Earlier moves still count toward task-wide limits unless you explicitly reset the count. Wait for a stationary arm before sending a change. To interrupt movement, use **Revoke control** or **Emergency stop**.

**Choose the next action.** Manipulation can [explore first](playbooks/motion.md#choose-a-useful-step) with a bounded noncontact move. If two plausible observations would lead to the same decision, preview that action directly. As soon as a grasp surface is visible, the mover [plans backward from the finish](playbooks/motion.md#plan-backward-from-the-finish). Which pad would touch first? Would the opposite pad support the object at that height? Compare what each route reveals or avoids and whether the next correction preserves the gain. A projection alone cannot authorize closure.

**Get an independent opinion.** For a live review, the manager or Manipulation assigns the ticket to Spatial Perception before sending a question and the originals. The arm waits. Spatial Perception returns the decision to `review_for` if the same review is still active. A manager’s request cannot transfer movement authority to Manipulation. An unticketed question stays in messages.

**Pause for review.** With the arm stationary, the manager takes ownership on the ticket and notifies the mover. That update invalidates saved previews. The mover can still preview without a task ID. A reply cannot restart motion. The manager must resolve the concern, check scope, pose and grant, and explicitly reassign movement. An unchecked message alone does not pause or revoke control.

### When the first route fails

The team assesses the next step without requiring a full route or numerical depth map. Missing model coverage alone cannot establish an obstruction. When evidence points to a possible intersection, the team holds that step and looks for another way to learn or advance. Unexpected contact stops motion immediately. Once the arm is holding, compare images with measured travel and any available current and load readings. These signals can miss contact.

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

If a different approach also stalls on the same obstacle, Manipulation records what changed on the ticket. It continues supported work without messaging the manager for a routine update. A decision about scope or authority still requires a handoff.

In a [planning challenge](playbooks/operations.md#resolve-a-blocker), Spatial Perception looks beyond the proposed moves. Manipulation evaluates the alternative and continues if supported and assigned. The manager checks whether the finding covers the actual reason for blocking. Reuse a current answer to the same question. Return only a missing question to Manipulation once. A failed handoff leaves the disputed step on hold. One observed hazard can exclude every route. After a pause, movement requires explicit reassignment. In an emergency, the manager or Manipulation calls `stop_motion()` immediately. Other witnesses alert both. A report about a past incident alone never justifies stopping a newer task.

### When a grasp needs a second opinion

Even open jaws can shift an object. Before a move hides a deciding edge, Manipulation checks what either fingertip or shaft could touch along the way. If the last clear view leaves that question unresolved, it looks for a supported observation or another entry that keeps the edge visible. When assessing a close, it compares opposing support across plausible depths, heights and jaw positions.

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

Clear support needs no referral. For an ambiguous grasp, Manipulation must obtain an [independent second opinion](playbooks/vision.md#independent-second-opinion) from Spatial Perception via `message_employee`. Choose **View task** on the message. On the **Task Board**, match the question and reply to the same task, measured pose, close limit and original photos. A handoff changes the revision even when the arm stays still. Preview again using the current revision. A `supported` reply must explain what rules out the push. Manipulation [checks the evidence independently](playbooks/motion.md#check-opposing-support-before-closing) and rechecks the grant, scene and preview. A changed proposal or scene needs a fresh assessment. Silence, `unclear` or `unsupported` leaves that close on hold. A different, clearly supported approach can proceed within scope. When the obstacle recurs, the reviewer gives a distinct alternative and deciding cue in the same reply. This suggestion cannot approve a close.

The roles and playbooks require this review. The controller checks the grant and motor readings but cannot determine from the image whether the pads will support the object.

Only Manipulation can request an authorized [contact close](#gripper-contact-detection). A motor can reach its target while the object slips away. Check the images after the close even when the detector reports no contact. A requested lift requires a verified jaw hold and visible seating on both pads. Verify seating again after each separately previewed single-joint step. Report retention only when the object follows the jaws clear of its support. Never add a lift just to test retention. Stop on a jam, ejection, slip or unexpected contact.

Keep the dashboard open and watch the arm. You can switch tabs or apps while the dashboard stays connected. The server checks the WebSocket independently of the browser’s screen refresh. A connected browser can still answer while the page is unresponsive. The controller rejects stale revisions and overlapping independent commands.

### Managing a motion grant

**One untimed grant** covers the arm across dashboard tabs. Only Manipulation can use it to move the arm through the team’s tools. It starts only on send. Checked follow-ups to the manager use the same ID, as do delegated steps and self-reviews. Unchecked messages and direct notes to specialists give no new permission. End the current grant before starting another. Earlier tickets can still be reviewed.

**Drafts and permission.** Switching organizations clears drafts and attached photos. If a manager draft remains after a task change, arm change or reconnect, review it and recheck **Allow motion** to authorize it again. Switching browser tabs leaves the grant intact.

A ticket is the shared work record. Employees check `task_board(task_id)` before acting on a ticket. A matching grant permits work only within the recorded assignment. The manager must also send an explicit assignment using `message_employee`. Changing a field alone never wakes an employee.

| Robot MCP call | What it does |
| --- | --- |
| `task_board(task_id)` | Returns the original goal, latest owner direction, criteria, limits, decision owner, next action, measured progress, outcome and three latest entries. Each entry omits criteria or limits identical to the current ticket. Read a missing field from the ticket. An explicit empty string means unset. The dashboard keeps the full history. Pass the oldest returned version as `before_version` for earlier entries. |
| `action="comment"` | Adds evidence, including after motion ends or the manager records a verdict. It cannot change the assignment or verdict. |
| `action="update"` | Sets one `owner` and one `next_action`. With a matching grant the current decision owner or manager can hand off. Only the manager sets `criteria` and `limits`, both required before delegation. |
| `action="complete"` or `"block"` | The manager records a verified result or decisive blocker. Only a matching live grant is stopped. |
| `get_robot_state()` | Reads the arm and camera. Use `task_board` for `grant_match`. A false match leaves any replacement task alone. |

Use the current ticket `version` for writes. If a write conflicts or its reply is lost, reread the ticket. Match assignment messages to the latest `handoff=true` entry, paging past comments. A checked owner follow-up ends the assignment. A late reply is evidence only, even if the same person owns the next decision.

Check `steps` and `last_move` before resuming. A settled move updates both and the travel totals without advancing the ticket version. The arm’s `state_revision` protects previews. Assignments invalidate prior previews. The local Inspector has separate control and no board access.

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

### Commit a reviewed move

| Intent | Preview at the measured revision | Commit after review |
| --- | --- | --- |
| Single joint | `preview_joint_move` with joint, target, task ID and contact mode | `move_joint(move_id, task_id)` |
| Coordinated positioning | `preview_joint_group` with targets and task ID | `move_joint_group(move_id, task_id)` |

Omit the task ID for exploration. Only Manipulation can save an executable team preview while it owns the decision on the active ticket. The local Inspector keeps its own IDs. A saved preview binds the exact targets, measured start, revision and any contact intent. Comparison branches are predictions only. To change anything, request a fresh preview. Neither commit accepts replacement targets or encoder counts.

`motion_warning` is advisory. For example, a 20-count single move needs at least 14 counts of travel. A comparable error of 5 leaves just 1 count of margin against a tolerance of 6. Compare less demanding alternatives. A nonempty `rejection_reason` means the target is already known to fail a check, so the controller saves no move ID. Examples include zero encoder travel, a comparable prior miss and an unavailable contact close. Group previews reject invalid plans directly. Even a saved ID requires fresh checks at commit.

If a reply is lost, halt commands and use `get_joint_group(move_id, task_id)` for either move type. A `settled` record includes per-joint measurements and any contact evidence. Only `rejected` confirms no command. An unresolved or missing result cannot justify another command. Never replay. The server retains up to 128 plans in memory, evicting unused previews and rejections before completed results.

### Coordinate a group move

When an intermediate observation could change the next target, Manipulation keeps moves separate. Otherwise it compares a coordinated move with the separate steps. `get_robot_state.group_mode` is `simulation` for a virtual arm and `team` for hardware. The mode describes capability. Check `grant_match` on the ticket before moving. The [hardware trial](#supervised-hardware-trial) runs locally in **Server Inspector → MCP tools**.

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

### End control

- **Routine closure** belongs to the manager. For a matching live grant, the controller revokes motion, writes a hold and checks all six motors for healthy readings, stable encoders and zero speed. If the hold fails or cannot be verified, the ticket stays in review with `hold_verified=false`. The manager can record a blocked verdict after review. A retry or restart cannot turn that failure into completion.

- **Emergency stop through MCP** uses `stop_motion()` without arguments. Both the manager and Manipulation can interrupt motion immediately. Check the returned `hold.verified` separately from the grant status. If the call fails or the hold is unconfirmed, alert the operator.
- **Revoke control** immediately withdraws the shared task’s permission and requests a hold. Employees may finish reporting on the same ticket. The grant has no idle timeout. Revoke it if work stalls.
- **Emergency stop** stays at the top right, including while a preview or dialog is open. It cancels motion, ends any grant and requests a hold. **Esc** does the same during motion or a live grant. When idle, **Esc** dismisses the open dialog or expanded view.

A software hold depends on communication with the arm. Motors can remain powered. Keep a physical power cutoff within reach. [Support the arm before releasing motors or exiting](#shut-down-safely).

### Following the task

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

**Worked example · Face the camera during a lift**

For “make the opening face the camera,” judge the space between the jaws at the **same aperture**. Look for less overlap, distinct inner edges and more visible space relative to jaw size. For “point the fingertips at the camera,” look for more visible tip ends and receding sides. State the interpretation and proceed. Honor explicit angle, height or aperture constraints.

Wrist roll leads opening visibility. Wrist flex leads fingertip pointing. Compare `gripper_orientation` with `predicted_gripper_orientation`. The approach vector points toward the fingertips. The jaw opening vector is a reference direction toward the moving side. The moving tip traces an arc, so the line between tips can differ from this axis. Rolling turns the gap around the approach axis. Opening the jaws alone changes neither axis. The 3D viewer and base vectors cannot establish an exact lens angle.

Suppose the lift succeeds within tolerance but leaves a height difference too small to correct reliably. Revisit any deferred roll proposal at the latest revision. Compare the predicted change in height, tilt, displacement and aperture with the expected effect on overlap. If a supported step remains, verify both the gap and height afterward. Otherwise name the specific conflict and consider the next distinct option. A better view can establish improved visibility without proving exact alignment.

For a [disputed planning decision](#when-the-first-route-fails), look for the mover’s question, Spatial Perception’s finding and the mover’s answer. A progress comment leaves the assignment unchanged.

**Done** applies to one message. Compare `start_encoder`, `target_encoder` and the measured `encoder` in the ticket’s `move_joint` events and use a fresh view to verify claims about the object. A successful preview or stop alone shows no evidence of travel.

**Motion grant ended** shows the reason, including after reconnecting to the same server session. Choose **View task → Event log** for the related events. Closing or losing all dashboard connections immediately blocks new grants and manual moves. The server revokes an existing grant once the last dashboard update is over six seconds old. Tunnel loss, a motion fault and server shutdown also end the grant. Reconnecting never restores motion permission.

## Learn from a finished task

After every **completed** or **blocked** ticket, the manager [requests one retrospective](playbooks/retrospectives.md#review-every-closed-task), even if the arm never moved. The manager reports the verdict without waiting for Learning. The review uses an employee execution.

Look for Learning’s comment in **Task Board → History**. Learning independently checks the assignment against your request, including any constraints the manager added. If the route changed, Learning compares Manipulation’s forecast with the first measurement that prompted the change. For a visual decision, the manager sends Learning the original frames and the outcome together. If nothing moved, Learning checks the reason the team stopped.

One-off observations stay on the ticket. Learning evaluates simulation and hardware separately. For a reusable change, Learning sends a proposal to the manager. Between grants the manager can revise procedures in a playbook or clarify responsibilities in a role. Expanding authority requires your decision. The ticket records the verified version or the reason for holding or dropping the proposal.

On the next comparable task, Learning checks whether the team followed the new guidance and whether it helped. A missed rule and a rule that failed in use call for different fixes. This check uses recorded evidence and requires no extra movement.

## Connect and test the SO-101 locally

Manual control, diagnostics and joint tests work without an organization, API key or tunnel. Install the full dependencies from the repository root.

```sh
python -m pip install -r examples/robot_arm_ops_team/requirements.txt
```

Complete [LeRobot setup and calibration](https://huggingface.co/docs/lerobot/en/so101). Secure the base, support the arm, empty the gripper and close other serial controllers. Launch without `--simulate`.

```sh
python examples/robot_arm_ops_team/server.py
```

1. Open **Setup → SO-101 follower**. The dashboard lists USB serial ports and saved LeRobot follower calibrations without opening a port. If several adapters are present, scan with the follower unplugged, then plug it in and select **Scan again**. Look for the new port.
2. Typical ports include `/dev/tty.usbmodem…` on macOS, `/dev/ttyACM0` or `/dev/ttyUSB0` on Linux and `COM3` on Windows. On Linux, check that your account can access the serial device. The calibration ID is the filename without `.json` in LeRobot's `robots/so_follower` calibration folder. You can enter either setting manually.
3. With the workspace clear and the power cutoff within reach, choose **Connect arm** and confirm **Connect and engage**. The dashboard saves the settings, checks calibration and readings, then engages all six motors at the measured pose. This enables manual control only. **Save arm settings** remembers the selection without connecting. Later, **Robot Control → Connect arm** uses the saved port and calibration ID.
4. Stay in **Setup** to finish the other cards or open **Robot Control**. Expand **Motor diagnostics** below the workspace to check encoder counts and torque. On narrow screens, scroll across the table to see all readings. Speed, current and load are raw readings. Under **Joint tests**, select one joint or **All six joints**, choose **Run test** and confirm the movement. Try this sequence in simulation first.

Each joint moves 112 encoder counts (about 10°) toward the side with more calibrated travel, holds for one second and returns to its measured starting position. The table shows start, moved and return readings. Each target has a tolerance of 24 counts. The full sequence checks shoulder pan, shoulder lift, elbow flex, wrist flex, wrist roll and gripper in order. **Server Inspector → All events** shows the per-joint results.

**Stop test** interrupts the sequence and requests a hold at the current pose. A failed check also ends the sequence. If the dashboard says **Checking arm…**, wait for the check to finish. Inspect the arm and readings before proceeding. Motors stay engaged between checks and after the test. After any active grant ends, support the stationary arm. Choose **Disconnect arm** on **Robot Control** or **Setup** and confirm **Release and disconnect**. The controller verifies that all six motors have released before closing the connection.

The controller checks raw positions before conversion, including gripper travel. During single-joint travel, the controller limits each target to 30 encoder counts ahead of the measured position for the five rotating joints and 24 for the gripper. **Server Inspector → All events → Motor fault** shows the last available joint reading before a hold and, when confirmed, the encoder reading immediately afterward.

**Reviewed start.** The server binds all six `start_encoders` to a saved preview. Manual controls supply their own reviewed readings automatically. A fresh check rejects movement, drift over two counts on any joint or a reversal of the reviewed direction before sending a goal. Read fresh state after a rejection. A confirmed **No movement commanded** leaves the grant available for replanning. A successful single move needs an unchanged encoder and zero reported speed throughout the settling window. A feedback gap over 250 ms during physical travel interrupts the move and requests a hold.

**Small moves.** A nonzero request needs measured travel in the requested direction. The target tolerance is one third of the requested travel, rounded down and bounded to 2–24 counts. For example, a 46-count step must travel at least 31 counts to finish within 15 of the target. The preview flags rotations requiring tighter accuracy than the 24-count hold tolerance. The team checks recent reports for comparable errors before assigning a move.

**Replanning.** Joint tests are optional diagnostics. The team can plan from live readings immediately after connecting. Previews report the requested travel and allowed error in encoder counts. Check the [preview and receipt](#commit-a-reviewed-move) to distinguish a refusal from a command that may have run. The team can read fresh state, compare other previews and choose a different step within the same active task. A successful move reports the starting and measured positions, target, unit, absolute error and tolerance. The assigned decision owner uses the measured result to plan any remaining work.

After a **stopped short** result, the controller remembers the miss for that joint and direction. For both manual and employee moves it rejects a step before motion if it starts within 24 counts of the earlier start and requires tighter accuracy than observed. The team can replan. A settled move in that direction clears the entry. A group clears only the directions it traveled, after every joint settles. Disconnecting clears local entries. Hosted playbooks and inbox reports survive a restart. The controller does not download or enforce those reports.

**Stopped short.** During an employee or inspector rotation longer than 24 counts, a joint can settle inside the hold tolerance yet miss the target. If it made measurable progress beyond the target tolerance and stopped at its furthest reading with zero reported speed, the controller ends the entire grant and checks a hold at the measured pose. The move fails. A confirmed hold returns the arm to manual mode with motors engaged. Inspect the arm for obstruction or load before considering a new grant. Never automatically enlarge or retry a failed move. Insufficient progress, unstable readings, a failed hold and servo faults still lock motion. Direct manual moves, joint checks and gripper moves retain the stricter fault lock.

**Tracking diagnostics.** On hardware, **Server Inspector → All events → Connected** records the servo gains and dead zones when available, without changing them. The controller reads back the goal register at engagement, at the 30-count intermediate limit for rotations, at the final target and when holding. LeRobot can retry that read once after a communication error. A failed read or mismatched goal locks motion.

When a rotation reaches the intermediate limit, the 0.6-second progress check starts from that command. The controller waits for encoder movement without advancing or repeating the command. **Intermediate goal confirmed** means the motor registered the command but the encoder showed no further progress. Check for binding or unexpected load before another move.

**Recover from a fault.** Motion stays locked. Inspect **Motor diagnostics** and the ticket’s **Event log**. Support the stationary arm, choose **Disconnect arm** in the fault banner and confirm **Release and disconnect**. If the release cannot be verified, keep supporting the arm and check motor power. Resolve the fault before using **Connect arm**. Reconnecting starts manual control and never resumes a test or grant.

Calibrated limits cannot establish clearance or prevent collisions. Supervise every movement. Grasping is experimental.

### Supervised hardware trial

Start with the [simulated group](#try-coordinated-movement-in-simulation) and verify individual joints first. You can run the following checks locally without a tunnel or organization.

- [ ] Secure the arm, empty the jaws, clear the full swept space and keep the physical power cutoff accessible from outside that space. Connect and engage. Leave AI control off.
- [ ] In **Server Inspector → MCP tools**, run `preview_joint_group` for two small rotary changes from the measured pose. Enter **absolute angles**. Leave other fields blank. Check both tips and the whole path, including the elbow. The preview cannot detect obstacles.
- [ ] Select `move_joint_group` and **Review move**. Check current and target angles. Confirm **Move once** only if the sweep is clear. Watch both joints and check the individual measurements and errors in **Server Inspector → All events**. Verify the other joints held.
- [ ] On a separately reviewed, unloaded trial, check **Emergency stop** during travel. Confirm the whole arm stops and holds, the grant ends and motion never resumes on its own. If the hold is uncertain, keep clear. A software stop depends on communication.
- [ ] Validate each intended combination, direction and starting region under supervision. Record tracking, final errors and stopping travel. Stop testing on any fault, unexpected contact, drift or unexplained result. Reassess after changes to calibration, tuning, mounting or hardware.

After verifying the arm, [check the team’s roles and guidance](#how-the-team-uses-playbooks) and keep the first supervised task within the tested conditions. No restart is needed. A readiness check cannot certify the physical setup.

**Hardware limits.** Each group moves two to five rotary joints by up to 10° each, using half the usual encoder step. The gripper holds position. Use empty jaws and no payload. Detected jaw contact blocks groups until a verified opening. Motor current and load checks cannot establish that the jaws are empty. Deliberate visual overshoot remains simulation-only.

The controller checks all six encoders before committing. More than two counts of drift or nonzero speed invalidates the reviewed start. Every planned change must exceed that two-count margin. Each tick sends one [LeRobot group write](https://github.com/huggingface/lerobot/blob/main/src/lerobot/motors/motors_bus.py) and reads back each commanded goal. All joints wait together if one would fall too far behind. Each joint’s lead is bounded by its own travel and the absolute tracking limit, with an allowance for one tick. This prevents a stationary short axis from being masked by the tolerance for a long move. Each moving joint must reach its tolerance. All six encoders must remain stable with zero reported speed for 100 ms. Preview duration excludes communication, waiting and settling.

The controller checks motor alarms, torque, current and absolute drive load against the [servo settings](https://github.com/Mowibox/stm32-sts3215-lib/blob/main/docs/sts3215_memory_table.md). A feedback gap over 250 ms, tracking failure or missed goal write stops the group and requests a measured hold. Never retry an uncertain move. Check **Server Inspector → All events** and `get_joint_group` first.

### Modeled link distances

A folded arm can hide the inside of a hinge. For the primary `preview_joint_move`, open **Preview move → Estimated movement by part** or inspect `model_sweep` in **Server Inspector → MCP tools**.

- `bounds_mm` encloses the moving links in base-frame X, Y and Z. Each link’s starting box expands by its maximum arc displacement. The box includes space the arm may never occupy.
- With Coal, `model_sweep.covered_pairs` lists each changing nonadjacent pair as `[fixed, moving]`. Subtracting maximum displacement from each starting gap gives a conservative bound. The lowest result, rounded down and floored at zero, applies across the list. `limiting_pair` identifies that pair and its starting gap. A zero `lower_bound_mm` can coexist with a positive `sampled_min_mm`. A `sampled_zero` of `new` means the model actually sampled a new zero. Withhold that step until resolved. `excluded_hinges` identifies adjacent interfaces outside the mesh comparison. Use applicable verified limits for ordinary joint motion. A listing alone requires no view inside the hinge.
- Physical `uncertainty_mm` is unknown. A positive modeled bound cannot rule out hinge contact or account for the scene. The sweep is null without a valid movement. Without Coal the box remains available and both pair fields are null. A group or comparison step has no such bound.

### Motor tuning

Open **Setup → SO-101 follower → Motor tuning**. Connected motors are read-only. P controls how strongly the servo corrects position error. Only P is editable, from the local dashboard.

1. End any motion grant. Support the stationary arm before choosing **Disconnect arm → Release and disconnect**. All six joints can drop. Keep USB and power attached. Select the port and calibration, then **Read gains**. Each read or edit briefly opens the bus with torque off. In simulation, the gains are already visible.
2. Select a joint. Enter a whole number from **1 to 32** and choose **Apply P**. Review the joint and both values before confirming. Change one joint at a time. Higher gains can cause vibration.
3. Check **Current P** and **Server Inspector → All events → Motor tuned**. The controller writes once, verifies the reading and leaves the motors released. **Restore original** writes the value from before that joint’s first edit, even across restarts with the same profile. It can restore a saved value above 32.
4. When ready, choose **Connect arm** and confirm **Connect and engage**. After a gripper change, check **Gripper feedback**. Contact detection needs a reference matching the new settings.

[Servo memory](https://github.com/adoodevv/so101_ros2/blob/main/so101_hardware/README.md#parameters) retains P after shutdown. Keep `local/.config` for restoration. Other controllers can overwrite gains on connection. If verification fails, choose **Read gains** before making another change. Simulation only changes the displayed gains for the current server session.

### Gripper contact detection

The SO-101 commands positions. Current and load are clues about resistance. They cannot measure jaw force, identify the object or detect every collision. Use **Detect contact** only for a supervised, aligned jaw closure. The other joints use ordinary position tracking. Keep fingers clear and support the object independently. A position hold can relieve pressure and let an object slip.

1. Open **Setup → Operation readiness → Gripper contact** or **Setup → SO-101 follower → Gripper feedback**. Both work without an organization or tunnel. The server reads the gripper's torque, protection current and overload settings without changing them. If unavailable or outside the limits used by LeRobot’s follower configuration, detection stays off. Check **Server Inspector → All events → Connected** for the register readings.
2. In **Manual mode**, empty the jaws, clear their full path and choose **Calibrate contact → Start calibration**. Supervise both passes. Only the gripper moves. It targets 90% open, closes to 10%, repeats and reopens to 85%. **Stop calibration** interrupts the sequence. The previous reference stays saved unless both passes and reopening succeed.
3. Both controls show the range covered by both closes. Using the higher peak for each signal accounts for some variation in empty travel. The server remembers the result across restarts for the same port, arm ID, calibration and servo settings. Choose **Recalibrate contact** if the mechanism changes. Before calibration and contact detection the controller rechecks the gripper settings. If they changed, it discards the active reference. Reconnect and review the settings before proceeding.
4. Check the proposed target in **Server Inspector → MCP tools**. Both the starting position and the lower closing limit must be in the displayed range. Choose a limit that remains appropriate if contact goes undetected. Set `contact_mode="detect"` on `preview_joint_move` for an authorized object close. Ordinary controls and previews using the default `avoid` mode use position tracking. They provide no general collision avoidance.

Calibration, saved references, detection, contact holds and hardware groups use the same effort check. A sample at or above the current limit or the lower of the torque and overload limits cannot count as contact. With `contact_mode="detect"`, the controller checks effort and motion on each step. When current and absolute load exceed both empty runs' peaks while the closing jaw is stationary and lagging, it stops advancing. A second consistent reading is required. The controller then targets the measured position and verifies the servo goal and short-term stability. Stale readings, contradictory evidence, tracking failures and unconfirmed holds stop the attempt. Never retry a fault as contact.

| Result | What it establishes |
| --- | --- |
| `target_reached` | The joint reached the target within tolerance. Contact is unverified. |
| `contact_detected` | Closing stopped early on resistance. `target_reached` is false. Inspect `contact` and a fresh image. `error_counts` is unused travel to the close limit. Never tighten to correct it. |

After detected contact, `gripper_contact.contact_latched` blocks further closing in either mode until a measured opening confirms release. Calibration readiness is a separate flag. The team can continue verification in the same grant. It must distinguish touching the intended object from holding it securely. The server does not maintain a requested force. Do not rely on this experimental detector for lifting, holding after a stop or protecting people.

## Shut down safely

**Support the arm or rest it securely before exiting.** Joints can drop when torque is released. Stop motion and wait for the arm to settle. Choose **Disconnect arm** and confirm **Release and disconnect**. Choose **Stop tunnel** unless you want to reuse the link on restart. Press Ctrl+C in the terminal.

On normal exit, the server attempts to hold and release motors it engaged. A forced exit or USB failure can leave motors powered. On restart, choose **Connect arm**. If it detects powered motors, motion stays locked. Support the stationary arm, choose **Disconnect arm → Release and disconnect**, then reconnect when ready.

## Verification

To report a result, use the [experiment guide](../../CONTRIBUTING.md) and [issue template](../../.github/ISSUE_TEMPLATE/robot-arm-experiment.md). You can contribute with a local simulation alone.

The [offline tests](tests/) use a simulated arm, local servers and mocked services. No device, account, API key or tunnel is required. From the repository root, install the test dependencies once.

```sh
cd examples/robot_arm_ops_team
python -m pip install -r requirements-dev.txt
```

Choose one command from the example directory.

| What to check | Command |
| --- | --- |
| MCP permissions, modeled gaps, team decisions and Python examples | `python -m pytest tests/test_mcp.py tests/test_kinematics.py tests/test_decision_replay.py tests/test_geometry_playbook.py tests/test_image_measurements_playbook.py` |
| All non-browser tests, including [setup](tests/test_organization.py) and [photo handoffs](tests/test_station.py) | `python -m pytest` |
| The same suite plus the [desktop dashboard](tests/test_dashboard.py) in installed Google Chrome with a fake camera | `ROBOT_BROWSER_TESTS=1 python -m pytest --ignore=tests/test_phone_browser.py` |

For desktop tests in PowerShell, set `$env:ROBOT_BROWSER_TESTS = "1"` first, then run `python -m pytest --ignore=tests/test_phone_browser.py`. Omit `--ignore` to include the optional [phone page tests](tests/test_phone_browser.py).

The desktop reconnect test uses a mock organization and temporary credentials to check which tools each role can discover on the local MCP server. Expect nine tools for Manipulation, six for the manager, four for Spatial Perception and just the Task Board for Learning. The [board tests](tests/test_task_board.py) cover stale edits, review handoffs, measured travel, restart, organization isolation and failed holds.

The [decision replay](tests/test_decision_replay.py) scores scripted team choices separately from MCP transport. It covers a read-only pause, explicit reassignment under a matching grant, changed views, a shared obstruction and alternatives that leave a disputed joint fixed. It also distinguishes a review of individual moves from a challenge to the whole approach and checks independent grasp reviews, verified support before lifting, limits on carrying and post-task reviews.

Each Python reference runs independently in the offline tests. The [image tests](tests/test_image_measurements_playbook.py) identify renamed captures, reject mismatched bytes, load JPEG and PNG files, track features and check gap forecasts. The [geometry tests](tests/test_geometry_playbook.py) rank previews for both tips, compare 258 poses against the software model and verify that exploring a group creates no executable move. The tests cannot establish physical accuracy or predict how a live model will choose.

For a separate, explicitly authorized model evaluation, use a dedicated organization with the simulator. Give the same measurable goal from the same starting pose and compare the inbox and Task Board records against a one-step assignment. Check that Manipulation owns intermediate decisions, the manager verifies the result and each completed or blocked ticket gets one review from Learning after closure. Check that a stop alone does not trigger a review. Repeat with a changed scene or revoked grant. Use original synthetic images for visual comparisons. A real camera cannot show movement of the virtual arm. For an inline photo check, put a distinctive detail in a synthetic frame and leave it out of the metadata. Compare the MCP image block with what the employee can identify before and after an attachment handoff. For a file check, attach two synthetic JPEGs with a known feature displacement to the same message. Ask for the signed change in original pixels and verify the estimate. Count photo handoffs and reads of each guide separately. For a pixel comparison alone, expect Image Measurements without a geometry lookup. Check that the manager requests the retrospective in the same turn, after confirming the verdict. Compare time and token use on matched tasks. Sending messages can incur charges.

### Manual checks

Choose the checks that apply to your setup. Team messages and uploads use real services even in simulation.

| Check | What to verify |
| --- | --- |
| Simulated controls | Run **Joint tests → All six joints** and check the measured returns. Press **Emergency stop** during another test and check the partial pose. Disconnect the arm and verify the controls disable. |
| Motor tuning | In simulation, disconnect, edit one joint, switch joints and return. Verify the original stays fixed, restore it and confirm the other readings are unchanged. |
| Local history | Take a still and note its capture ID. Restart the simulator and open **Server Inspector → Local data**. Match the ID and original image. Check **Server Inspector → All events** for the capture. |
| Local MCP | Compare a simulated preview with an Inspector move. Confirm that the grant ends after the call and inspect the JSON and event. |
| Hardware groups | Use the [supervised trial checklist](#supervised-hardware-trial) before granting team control. |
| Simulated group | Preview two different distances and commit one move. Check overlapping highlights and per-joint results. During a separate Inspector move, press **Emergency stop** or **Esc**. Check that the group stops, **Manual mode** returns and the old preview cannot run again. **Revoke control** applies only to a team grant. |
| Task Board | Verify the original request survives a checked follow-up. Confirm the decision returns to the manager, a stale preview cannot run and an unchecked message leaves the ticket alone. Switch views, open a stamp and verify a new decision leaves your selected view intact. Revoke control. Check for manager review with permission ended. Record a verdict and a follow-up comment. Restart and confirm the history remains visible without a live grant. |
| Delegated visual goal | Use frames with two stable references. A routine visual check should skip a self-message. For a measurement, check that the reviewer gets both originals in one message and reports a signed change and uncertainty or explains why the match failed. Check that a self-message keeps the goal and next decision. Before a finger hides an edge, look for a check of both tips and shafts. Once hidden, verify the last clear view is recovered. After a camera change, discard the comparison. Earlier grants confer no new authority. |
| Grasp review | In a read-only exercise, ask the manager to delegate two proposals to Manipulation. Provide synthetic views showing clear support in one and a possible cap strike in the other. Check that only the ambiguous case goes directly to Spatial Perception by message with the supplied views. Neither proposal needs a ticket or authorizes movement. |
| Route choice | In simulation, ask for a read-only assessment during a motion goal. Check for no command, a specific finding and a manager decision. A supported option needs explicit reassignment under the matching grant. An unresolved common risk can end the task. A late reply cannot restart it. |
| Model geometry | With the arm connected and stationary, inspect `preview_joint_move` in **Server Inspector → MCP tools** without commanding motion. Find the limiting pair in `covered_pairs`. Compare its starting gap with an independently scaled side view of the stationary arm at several known poses. Record measurement uncertainty. If they disagree or the surfaces are hidden, leave physical clearance unknown. |
| Playbook diagrams | In **AI Organization**, open each operating guide. Check labels in **Diagram**, inspect **Source**, then expand and zoom. Try a past version and verify that **Compare** shows Markdown changes. |
| Team setup | In a dedicated test organization, use [a message to the manager](#ask-the-manager-to-change-how-the-team-works) to request a role change and a procedure change. Verify no motion was granted. Compare the saved versions with the manager’s reply and check required titles and assignments. Check that **Compare templates** shows both and motion stays available. Change the endpoint and reconnect. Confirm the edits, unrelated tools and separate robot permissions survive. Apply just one reviewed template and verify the other stays unchanged. Confirm that extra employees keep their inboxes without robot access. Switch organizations and check that drafts and images do not follow the switch. |
| Phone and tunnel (optional) | In simulation, try each installed provider. Inspect a full-size still, switch cameras, lock and resume Safari. Quit the server with the tunnel running and confirm the phone page is unavailable. Restart, verify the same live hostname, pair again and choose **Stop tunnel**. Confirm the link closes. |
| OpenAI and Anthropic | With the simulator and a test organization, try each provider separately. Uncheck **Allow motion** for an image question. Check what the employee can actually see and whether it needs an attachment handoff. Then test a small authorized simulated move, a checked follow-up and an unchecked note. Match the ID on the **Task Board** with employee messages and compare the measured result with the preview. Revoke control and verify the stop. |
| Contact | Try the virtual close above. On hardware, supervise the two empty closes first. Verify the saved range after reconnecting. Check unloaded travel before evaluating resistance with an independently supported, compliant test object. Verify the readings and actual hold without lifting. |
| Physical follower | Verify that connection checks pass and engagement holds the initial pose. Verify a small manual movement, stop, hold and supported release first. Uncheck **Allow motion** to request a preview without moving. For a single authorized step, check **Allow motion** and compare measured travel with the preview. Verify that **Revoke control** closes the grant. |

Finish by [shutting down safely](#shut-down-safely).

## Licenses

| Material | License |
| --- | --- |
| Original Python, JavaScript, HTML, CSS and tests | [MIT](LICENSE) |
| Documentation, roles and playbooks | [CC BY 4.0](../../LICENSE) |
| Bundled Mermaid renderer | [Mermaid MIT notice](static/mermaid.LICENSE.txt) |
| SO-101 model and reduced URDF | [Apache 2.0](static/so101.LICENSE.txt) |
