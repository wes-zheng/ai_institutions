# Testing Robot Arm Operations

[← Quickstart](../README.md) · [Offline tests](#verification) · [Hosted evaluation](#hosted-evaluation) · [Manual checks](#manual-checks)

## Verification

To report a result, use the [experiment guide](../../../CONTRIBUTING.md) and [issue template](../../../.github/ISSUE_TEMPLATE/robot-arm-experiment.md). You can contribute with a local simulation alone.

The [offline tests](../tests/) use a simulated arm, local servers and mocked services. No device, account, API key or tunnel is required. From the repository root, install the test dependencies once in a Python 3.12 environment. If you created `.venv` in the quickstart, activate it first with `source .venv/bin/activate` on macOS or Linux, or `.\.venv\Scripts\Activate.ps1` in PowerShell.

```sh
cd examples/robot_arm_ops_team
python -m pip install -r requirements-dev.txt
```

Choose one command from the example directory.

| What to check | Command |
| --- | --- |
| MCP permissions, modeled gaps, team decisions and Python examples | `python -m pytest tests/test_mcp.py tests/test_kinematics.py tests/test_decision_replay.py tests/test_geometry_playbook.py tests/test_image_measurements_playbook.py` |
| All non-browser tests, including [setup](../tests/test_organization.py) and [photo handoffs](../tests/test_station.py) | `python -m pytest` |
| The same suite plus the [desktop dashboard](../tests/test_dashboard.py) in installed Google Chrome with a fake camera | `ROBOT_BROWSER_TESTS=1 python -m pytest --ignore=tests/test_phone_browser.py` |

For desktop tests in PowerShell, set `$env:ROBOT_BROWSER_TESTS = "1"` first, then run `python -m pytest --ignore=tests/test_phone_browser.py`. Omit `--ignore` to include the optional [phone page tests](../tests/test_phone_browser.py).

The desktop reconnect test uses a mock organization and temporary credentials to check which tools each role can discover on the local MCP server. Expect nine tools for Manipulation, six for the manager, four for Spatial Perception and just the Task Board for Learning. The [board tests](../tests/test_task_board.py) cover stale edits, review handoffs, measured travel, restart, organization isolation and failed holds.

The [decision replay](../tests/test_decision_replay.py) scores scripted team choices separately from MCP transport. It covers a read-only pause, explicit reassignment under a matching grant, changed views, a shared obstruction and alternatives that leave a disputed joint fixed. It also distinguishes a review of individual moves from a challenge to the whole approach and checks independent grasp reviews, verified support before lifting, limits on carrying and post-task reviews.

Each Python reference runs independently in the offline tests. The [image tests](../tests/test_image_measurements_playbook.py) identify renamed captures, reject mismatched bytes, load JPEG and PNG files, track features and check gap forecasts. The [geometry tests](../tests/test_geometry_playbook.py) rank previews for both tips, compare 258 poses against the software model and verify that exploring a group creates no executable move. The tests cannot establish physical accuracy or predict how a live model will choose.

## Hosted evaluation

This uses real model calls and can incur charges. Use a dedicated organization with the simulator. Give the same measurable goal from the same starting pose and compare the inbox and Task Board records against a one-step assignment. Check that Manipulation owns intermediate decisions, the manager verifies the result and each completed or blocked ticket gets one review from Learning after closure. Check that a stop alone does not trigger a review. Repeat with a changed scene or revoked grant. Use original synthetic images for visual comparisons. A real camera cannot show movement of the virtual arm.

For an inline photo check, put a distinctive detail in a synthetic frame and leave it out of the metadata. Compare the MCP image block with what the employee can identify before and after an attachment handoff. For a file check, attach two synthetic JPEGs with a known feature displacement to the same message. Ask for the signed change in original pixels and verify the estimate. Count photo handoffs and reads of each guide separately. For a pixel comparison alone, expect Image Measurements without a geometry lookup. Check that the manager requests the retrospective in the same turn, after confirming the verdict. Compare time and token use on matched tasks.

## Manual checks

Choose the checks that apply to your setup. Team messages and uploads use real services even in simulation.

| Check | What to verify |
| --- | --- |
| Simulated controls | Run **Joint tests → All six joints** and check the measured returns. Press **Emergency stop** during another test and check the partial pose. Disconnect the arm and verify the controls disable. |
| Motor tuning | In simulation, disconnect, edit one joint, switch joints and return. Verify the original stays fixed, restore it and confirm the other readings are unchanged. |
| Local history | Take a still and note its capture ID. Restart the simulator and open **Server Inspector → Local data**. Match the ID and original image. Check **Server Inspector → All events** for the capture. |
| Local MCP | Compare a simulated preview with an Inspector move. Confirm that the grant ends after the call and inspect the JSON and event. |
| Hardware groups | Use the [supervised trial checklist](hardware.md#supervised-hardware-trial) before granting team control. |
| Simulated group | Preview two different distances and commit one move. Check overlapping highlights and per-joint results. During a separate Inspector move, press **Emergency stop** or **Esc**. Check that the group stops, **Manual mode** returns and the old preview cannot run again. **Revoke control** applies only to a team grant. |
| Task Board | Verify the original request survives a checked follow-up. Confirm the decision returns to the manager, a stale preview cannot run and an unchecked message leaves the ticket alone. Switch views, open a stamp and verify a new decision leaves your selected view intact. Revoke control. Check for manager review with permission ended. Record a verdict and a follow-up comment. Restart and confirm the history remains visible without a live grant. |
| Delegated visual goal | Use frames with two stable references. A routine visual check should skip a self-message. For a measurement, check that the reviewer gets both originals in one message and reports a signed change and uncertainty or explains why the match failed. Check that a self-message keeps the goal and next decision. Before a finger hides an edge, look for a check of both tips and shafts. Once hidden, verify the last clear view is recovered. After a camera change, discard the comparison. Earlier grants confer no new authority. |
| Grasp review | In a read-only exercise, ask the manager to delegate two proposals to Manipulation. Provide synthetic views showing clear support in one and a possible cap strike in the other. Check that only the ambiguous case goes directly to Spatial Perception by message with the supplied views. Neither proposal needs a ticket or authorizes movement. |
| Route choice | In simulation, ask for a read-only assessment during a motion goal. Check for no command, a specific finding and a manager decision. A supported option needs explicit reassignment under the matching grant. An unresolved common risk can end the task. A late reply cannot restart it. |
| Model geometry | With the arm connected and stationary, inspect `preview_joint_move` in **Server Inspector → MCP tools** without commanding motion. Find the limiting pair in `covered_pairs`. Compare its starting gap with an independently scaled side view of the stationary arm at several known poses. Record measurement uncertainty. If they disagree or the surfaces are hidden, leave physical clearance unknown. |
| Playbook diagrams | In **AI Organization**, open each operating guide. Check labels in **Diagram**, inspect **Source**, then expand and zoom. Try a past version and verify that **Compare** shows Markdown changes. |
| Team setup | In a dedicated test organization, use [a message to the manager](../README.md#ask-the-manager-to-change-how-the-team-works) to request a role change and a procedure change. Verify no motion was granted. Compare the saved versions with the manager’s reply and check required titles and assignments. Check that **Compare templates** shows both and motion stays available. Change the endpoint and reconnect. Confirm the edits, unrelated tools and separate robot permissions survive. Apply just one reviewed template and verify the other stays unchanged. Confirm that extra employees keep their inboxes without robot access. Switch organizations and check that drafts and images do not follow the switch. |
| Phone and tunnel (optional) | In simulation, try each installed provider. Inspect a full-size still, switch cameras, lock and resume Safari. Quit the server with the tunnel running and confirm the phone page is unavailable. Restart, verify the same live hostname, pair again and choose **Stop tunnel**. Confirm the link closes. |
| OpenAI and Anthropic | With the simulator and a test organization, try each provider separately. Uncheck **Allow motion** for an image question. Check what the employee can actually see and whether it needs an attachment handoff. Then test a small authorized simulated move, a checked follow-up and an unchecked note. Match the ID on the **Task Board** with employee messages and compare the measured result with the preview. Revoke control and verify the stop. |
| Contact | Try the [simulated contact close](robot-mcp.md#try-a-contact-close-in-simulation). On hardware, supervise the two empty closes first. Verify the saved range after reconnecting. Check unloaded travel before evaluating resistance with an independently supported, compliant test object. Verify the readings and actual hold without lifting. |
| Physical follower | Verify that connection checks pass and engagement holds the initial pose. Verify a small manual movement, stop, hold and supported release first. Uncheck **Allow motion** to request a preview without moving. For a single authorized step, check **Allow motion** and compare measured travel with the preview. Verify that **Revoke control** closes the grant. |

Finish by [shutting down safely](hardware.md#shut-down-safely).
