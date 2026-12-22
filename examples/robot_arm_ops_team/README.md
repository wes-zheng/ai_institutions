# Robot Arm Operations

I’m using an SO-101 follower to study a **self-evolving AI organization**. Can a team get better at operating the arm by reviewing its own work?

Try a 5° turn yourself, then ask the team to repeat it. The General Manager delegates motion to Manipulation. Spatial Perception helps with images. After each completed or blocked task, Learning reviews the outcome and the manager can revise a role or playbook.

[Try the simulator](#start-in-simulation) · [Ask the AI team](#try-one-hosted-move) · [Connect a physical SO-101](docs/hardware.md) · [All guides](#guides)

## Start in simulation

**Free and local.** You need Git, Python 3.12 and a desktop browser. You can try all six joints without an arm, camera, account or API key. Linux and Windows support is experimental.

If you already have the repository open at its root, skip the first two lines.

**macOS or Linux**

```sh
git clone https://github.com/wes-zheng/ai_institutions.git
cd ai_institutions
python3.12 -m venv .venv
.venv/bin/python -m pip install -r examples/robot_arm_ops_team/requirements-sim.txt
.venv/bin/python examples/robot_arm_ops_team/server.py --simulate
```

<details>
<summary><strong>Windows · PowerShell</strong></summary>

```powershell
git clone https://github.com/wes-zheng/ai_institutions.git
cd ai_institutions
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r examples/robot_arm_ops_team/requirements-sim.txt
.\.venv\Scripts\python.exe examples/robot_arm_ops_team/server.py --simulate
```

</details>

1. The dashboard opens in your browser. If it doesn’t, open the URL printed in the terminal, usually [127.0.0.1:8765](http://127.0.0.1:8765).
2. On **Robot Control**, choose **Start simulation**. In **Manual mode**, click **+** once beside **Shoulder pan**.
3. Watch the base turn from **0° to 5°**. The other five joints should stay put.

![Robot Control after the first move, with shoulder pan at 5° and the virtual SO-101 in Manual mode](docs/simulator.png)

Simulation covers joint motion only. There’s no virtual camera, object physics or collision detection. Leave it running for the next step, or press **Ctrl+C** to stop. To restart, repeat the last command from the repository root.

## Try one hosted move

**Hosted messages use real model calls**, even in simulation. New Prompt Functions accounts include 1,000 credits. You can also [use your own OpenAI or Anthropic key](docs/setup.md#manage-provider-keys) to track usage and costs with your provider.

1. Stay in simulation. If **Shoulder pan** is at **5°**, click **−** once to return to **0°**. Leave the camera off.
2. [Set up the hosted team](docs/setup.md). Return here when **Operation readiness** shows **Motion ready** or **Ready**.
3. In **Robot Control → Messages**, choose the General Manager. Paste this request, leave **Allow motion** checked and choose **Send message**.

> In simulation only, ask Manipulation to move shoulder pan from 0° to +5° once. Keep the other joints fixed. If the starting angle differs, report it without moving. Verify the measured result and close the grant.

Choose **View task** to open the [Task Board](docs/team.md#following-the-task). Look for one measured move near +5°, **Completed** and **Motion grant ended**. **Done** applies to one message. If control stays active, choose **Revoke control**.

Leave the server and tunnel running for the [Learning Specialist’s review](docs/team.md#learn-from-a-finished-task) in **History**. When you finish, choose **Stop tunnel** in **Setup** before pressing **Ctrl+C**. Otherwise the tunnel persists across restarts.

## Ask the manager to change how the team works

Between tasks, uncheck **Allow motion** and ask in plain language. The manager follows the [writing standards](../playbooks/README.md) and verifies the change. You can [compare versions](docs/team.md#read-and-compare-versions) without editing Markdown.

> When a joint misses its target, show the requested and measured positions side by side. Make this our usual practice and tell me what you changed.

## Guides

| I want to… | Start here |
| --- | --- |
| Connect the team or a camera | [Setup](docs/setup.md) · organization, HTTPS tunnel, billing, [camera](docs/setup.md#connect-a-camera) and local data |
| Understand who acts and how the team learns | [Team and tasks](docs/team.md) · [roles](docs/team.md#role-templates), [playbooks](docs/team.md#how-the-team-uses-playbooks), permissions and reviews |
| Use a physical arm | [SO-101 hardware](docs/hardware.md) · calibration, joint tests, gripper feedback and [shutdown](docs/hardware.md#shut-down-safely) |
| Try robot tools without a hosted team | [Robot MCP](docs/robot-mcp.md) · Server Inspector, previews, coordinated moves and results |
| Reproduce a result or contribute | [Testing](docs/testing.md) · [Share an experiment](../../CONTRIBUTING.md) |

<details>
<summary>How the dashboard, hosted team and arm work together</summary>

```mermaid
flowchart LR
    UI["Local dashboard"] -->|Manual control| Controller["Local controller"]
    UI -->|Send message| Team["Hosted team"]
    Team <-->|HTTPS tunnel| MCP["Local robot MCP"]
    MCP --> Controller
    Controller --> Arm["Simulator or SO-101"]
    UI --> Board["Local Task Board"]
    MCP <--> Board
```

```mermaid
flowchart TD
    Setup["Start simulation and connect team and tunnel"] --> Check{"Verify setup"}
    Check -->|Needs attention| Repair["Follow the repair in Operation readiness"]
    Repair --> Check
    Check -->|Motion ready or Ready| Send["Send message with Allow motion"]
    Send --> Manager["General Manager assigns the goal"]
    Manager --> Mover["Manipulation previews and moves"]
    Mover --> Observe["Check readings and any camera evidence"]
    Observe <-->|Independent review when needed| Peer["Spatial Perception"]
    Observe -->|Another step| Mover
    Observe -->|Result or blocker| Review["Manager verifies outcome and ends control"]
    Send -.->|Revoke control or Emergency stop| Stop["Interrupt motion and end permission"]
    Stop --> Review
    Review --> Learn["Learning reviews the closed task"]
```

</details>

## Licenses

| Material | License |
| --- | --- |
| Original Python, JavaScript, HTML, CSS and tests | [MIT](LICENSE) |
| Documentation, roles and playbooks | [CC BY 4.0](../../LICENSE) |
| Bundled Mermaid renderer | [Mermaid MIT notice](static/mermaid.LICENSE.txt) |
| SO-101 model and reduced URDF | [Apache 2.0](static/so101.LICENSE.txt) |
