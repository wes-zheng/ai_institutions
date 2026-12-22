# Set up the hosted team

[← Quickstart](../README.md) · [Tunnel](#set-up-an-https-tunnel) · [Team checks](#verify-the-team) · [Provider keys](#manage-provider-keys) · [Camera](#connect-a-camera) · [Local settings](#local-settings) · [Access and data](#access-and-data)

Start with the [running simulator](../README.md#start-in-simulation) and open **Setup**. For your first team move, you need a Prompt Functions user API key and an HTTPS tunnel. You can leave the camera off. You can verify the setup for free. Staffing and messaging use real model calls.

## Connect a dedicated organization

Use a dedicated organization because setup grants robot access and can remove it from employees outside the team. Your own role and playbook wording can stay in place. You can connect without a tunnel or hardware.

In **Setup → Prompt Functions**, enter your **Prompt Functions user API key** and choose **List organizations**. If you need a key, follow [steps 1 and 2 of the quickstart](../../../api/README.md#1-create-an-account-and-sign-in). If you see ••••••••, the dashboard already has a saved user key.

- For an existing team, select it under **Organization** and choose **Connect organization**.
- For a new team, choose **Create organization**. This form opens automatically if your list is empty. Name the team and choose **Create and connect**. Prompt Functions adds a manager and two starter playbooks. The team starts on **Account credits**. You can [add provider keys](#manage-provider-keys) at any time after connecting.

**Connect organization** validates and saves your selection. Switching organizations clears drafts and attached captures so a message cannot carry over to a different team. It does not wait for the roster, playbooks or inboxes. Open **AI Organization** to load the team and selected inbox. **Robot Control** opens the manager’s inbox by default and checks the team before enabling motion.

## Set up an HTTPS tunnel

Open **Setup → HTTPS tunnel** to create a temporary HTTPS address for the robot MCP server and phone camera. AI employees use MCP to inspect the arm, request camera views and move joints when you authorize a task. The dashboard stays on your computer. Choose one provider. Neither requires an account.

- [Cloudflare Quick Tunnel](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/) uses [cloudflared](https://developers.cloudflare.com/tunnel/downloads/).
- [hostc](https://hostc.dev/) uses [Node.js](https://nodejs.org/en/download) 22.1 or newer with npx. **Start tunnel** fetches and runs the pinned CLI without a global npm install.

Setup checks for installed tools. If yours is missing, use the installer link or copy the command shown for your system when available. After installing, choose **Check again**. If your PATH changed, restart the dashboard from a terminal that can find the tool. Commands using `export PATH` apply only to the current shell.

Choose **Start tunnel** and wait for the hostname. The tunnel persists across server restarts. A local helper rejects requests while the server is offline. On startup the server uses `local/.tunnel` to reconnect to the helper and reuse the link. **Keep this file private. Do not edit or delete it.**

Choose **Stop tunnel** to close the link or switch providers. If you already quit, restart the server to reach this button. A provider failure or computer shutdown can also end the tunnel. Check **Connection diagnostics** and start a new tunnel if needed. If a provider is rate limited, try the other one.

## Verify the team

**Operation readiness** stays visible throughout setup. **Live status** tracks the follower connection, motor engagement, gripper contact calibration, the HTTPS tunnel and the camera feed. **Team setup** shows the latest organization checks.

1. Choose **Verify setup** to check billing, roles, tools and [robotics playbooks](team.md#how-the-team-uses-playbooks). **Example templates** lists wording differences separately. You can keep your changes.
2. Under **Robotics playbooks**, choose **Install missing** for missing titles. Resolve duplicate titles or unreadable versions before continuing.
3. To try this workflow, use **Compare templates**, select the [manager role](../roles/manager.md) if it differs and choose **Apply selected**. Choose **Connect manager tools** if needed. Tool changes leave the wording intact.
4. Under **Specialist roles and tools**, choose **Ask manager to staff** for missing or duplicate assignments. This uses a model. The manager needs robot tools and all six guides installed. After the reply, the dashboard checks the team again. Review the specialist roles under **Compare templates** to adopt the examples.
5. Choose **Connect specialist tools** for missing tools. For stale access or robot access outside the team, use **Reconnect organization**. This also connects the manager and removes `robot_arm` access from other employees.
6. Open **AI Organization** to inspect the roster, tool names, inboxes and playbooks. Choose **View role** or a playbook to read its Markdown. Expand a message to see the response and attachment details. Saved captures open full-size.

When **Operation readiness** shows **Motion ready** or **Ready**, [send the first simulated task](../README.md#try-one-hosted-move). **Motion ready** is enough for a pose change. **Ready** also requires a live camera and [gripper contact calibration](hardware.md#gripper-contact-detection). Simulation provides a virtual reference.

### Troubleshoot setup

After a server restart or tunnel loss, pair the phone again if you use it. Choose **Verify setup** and follow the [repair shown for each role](#verify-the-team). If the hostname and robot key are unchanged, the team can usually keep its existing connection. Motion requires a fresh grant.

**Tool setup.** Both **Connect specialist tools** and **Reconnect organization** add missing Python tools for Manipulation and Spatial Perception. They preserve unrelated tools and existing automatic container settings. For a custom container ID or duplicate interpreters, configure a single `{"type":"code_interpreter"}` in Prompt Functions first.

**Custom function tools detected** lists the employees and functions that need an external application to run calls and submit results through the Prompt Functions message API. A message can wait indefinitely without that application. The warning leaves tools, readiness and permissions unchanged. MCP, web search and hosted Python work without this extra step.

**Contact recorded** means another close is locked until a measured opening. Coordinated hardware moves also need an empty gripper.

The two endpoint addresses reflect the local tunnel status. Use an observation request and a phone preview to test remote access. If the tunnel changes during a tool update, setup stops further writes. Check the new address, choose **Verify setup** and reconnect any employees still using the old address.

During a grant, verification checks for changes to the actual instructions and access in effect when you authorized it. A change to a participating role, assignment, required tool access or shared guide text requests a hold and revokes control. So does a missing or duplicate required guide. A temporary guide read failure prevents a new authorization but leaves an existing grant unchanged.

<details>
<summary>Diagram · Setup checks and repairs</summary>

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

</details>

## Manage provider keys

With **Account credits**, the **Prompt Functions** card and **Messages** show the balance. It refreshes every 30 seconds while connected and after replies. Choose **Retry** in Setup if the balance is unavailable. Local controls still work. At zero credits or below, add a provider key to keep messaging. With **Provider billing**, Setup shows which providers the team uses and hides the credit balance.

After connecting, open **Setup → Prompt Functions → Manage provider keys**. Enter an OpenAI key, an Anthropic key or both. Review the billing preview and choose **Save changes**. You can do this before or after your first trial.

Prompt Functions stores the keys with the organization. The dashboard shows which providers are configured and keeps their keys out of `local/.config`. Employees use only the configured providers. Each provider bills you directly. Monitor usage and costs in the [OpenAI dashboard](https://platform.openai.com/usage) or [Claude Console](https://platform.claude.com/usage). For photo measurements, the provider key needs file upload and code execution access. **Verify setup** checks the tool configuration without uploading a file or testing those permissions.

To replace a key, paste a new one. Leave a field blank to keep its current setting. Select **Remove** and save to remove a key. Removing the last key switches the team back to Prompt Functions credits.

## Connect a camera

Choose a source in **Setup → Operation readiness → Camera feed** or **Robot Control → Camera**. Both control the same feed. The readiness check turns green when fresh frames arrive.

- **Computer camera** asks the browser for permission to use your webcam.
- **Phone camera** needs a [running tunnel](#set-up-an-https-tunnel). Scan the single-use QR code within two minutes. On an iPhone, tap **Start camera** in Safari, allow access and keep the page in the foreground. After locking or switching apps, tap **Resume camera**. If the page was reloaded, pair again.
- **Turn off camera** in Setup or **Camera off** on Robot Control disconnects the current camera.

Choose **Expand camera view** to enlarge the live feed. The 3D view and camera expand one at a time. Expanding does not take a photo or restart the stream. When the arm is still, select **Capture**. The server checks joint readings immediately before and after the camera request. It rejects a move in progress or a changed revision. It leaves geometry unknown if fresh, stationary encoder readings don’t agree. A disconnected dashboard hides the preview until it reconnects. Click a thumbnail to enlarge the image. Use the capture ID, source, time and arm revision to tell frames apart. Several photos can share a revision. In a message, **Capture context differs** flags a mismatch against the saved original. Review the modeled pose at capture separately from forwarded values. If the original is no longer available, its context cannot be verified. Use the arrows or the ← and → keys to browse recent captures. Opening an image in a message limits browsing to that message’s locally available images. Other files still show their attachment details.

The phone sends frames through the selected provider. For [hostc’s 1 MiB WebSocket limit](https://github.com/akazwz/hostc#limits), the phone reduces JPEG quality if needed. The webcam sends frames over loopback. Previews stay out of Prompt Functions. An MCP capture or a still attached to a message to any employee triggers an upload. Concurrent requests for the same capture share an upload and reuse its attachment key. If the upload fails, the still stays in the local gallery. The live gallery shows the last 16 captures. [Local history](#local-history) keeps the originals across restarts. If a selected photo leaves the gallery, sending pauses until you remove or replace the attachment. Uploaded attachments, messages, roles and playbooks remain in Prompt Functions.

See [how employees see a photo](robot-mcp.md#how-employees-see-a-photo) for image delivery, original files and Python access.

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
| `MOTOR_ORIGINAL_P_<profile>` | [Motor tuning](hardware.md#motor-tuning) saves each joint’s original P before its first edit. The profile matches the calibration ID and joint calibration, even if the USB port changes. |
| `GRIPPER_REFERENCE` | **Calibrate contact** saves the [empty travel reference](hardware.md#gripper-contact-detection) after both passes and reopening succeed. |
| `DASHBOARD_PORT` | Start with `--port` to change the default of `8765`. |

### Local history

Open **Server Inspector → Local data** to review saved stills, storage use and record counts. Choose **View task** on a linked capture to open its ticket. A photo taken during a task may be unrelated to the move.

The dashboard uses Python’s built-in SQLite support. Keep `local/` private. Its files are unencrypted and persist when you disconnect or clear a saved connection.

| File | Contents |
| --- | --- |
| `local/tasks.sqlite3` | Requests, employee names and titles, directions, criteria, limits, decisions and measured progress on the [Task Board](team.md#following-the-task). |
| `local/history.sqlite3` | Requested JPEGs and their original context, upload keys, events and the latest task messages the dashboard has read. The live preview is never recorded. |

Records are separated by organization. Without a selection you see only captures and events saved outside an organization. File sizes include all organizations. Message snapshots require the exact task ID in the text or response. Use **Team messages → Check inboxes** and **Search older messages** to fill gaps from Prompt Functions. An attachment needs a matching local upload key for a preview. A missing original cannot be recovered from the key alone.

History grows as you work. Stop the server before backing up or deleting either database. Deleting a file removes that history for every local organization. It leaves hosted records intact. If storage fails, the dashboard warns you. Check free space and folder permissions before relying on the archive.

Restarting disconnects the physical arm and camera and clears motion authorization. A running [HTTPS tunnel](#set-up-an-https-tunnel) reconnects automatically.

## Access and data

The dashboard listens only on loopback. The next port serves the phone page, its camera-only WebSocket and authenticated `POST /mcp` using the Python MCP SDK with buffered JSON responses. The helper uses automatically assigned loopback ports and forwards public traffic only to this second server. Cloudflare uses the third configured port for a local readiness check. Choose a provider you trust with camera traffic and MCP credentials. Keep the pairing code private.

**Disconnect organization** hides the local tickets and pauses organization access and remote robot MCP requests for this server session. The arm, camera and tunnel stay connected. Choose **Connect organization** to resume with the same selection and keys.

**Clear saved connection** removes the saved user key and organization ID, hides that organization’s local history and replaces the robot key. Your hosted organization and user API key remain active. After connecting again, choose **Verify setup** and repair any outdated access.

The server derives a separate credential for each role with robot access. Prompt Functions stores these credentials in the corresponding employee tool settings. The local server checks which tools a credential allows. A credential authorizes its holder without verifying the caller’s identity. The manager also has organizational privileges to inspect and change employee settings. Keep the team and its tools trusted.

The local signing key itself cannot authenticate to `/mcp`. After a key change, verify and repair team access even if the hostname stayed the same. Editing a role leaves tool assignments and issued credentials in place. After changing a specialty, choose **Verify setup** and review the tool repairs before granting motion. When changing operators or if a credential is exposed, revoke control, stop the tunnel and choose **Clear saved connection** before reconnecting.
