# SO-101 hardware

[← Quickstart](../README.md) · [Tracking and faults](#tracking-and-faults) · [Supervised trial](#supervised-hardware-trial) · [Motor tuning](#motor-tuning) · [Gripper feedback](#gripper-contact-detection) · [Shutdown](#shut-down-safely)

## Connect and test the SO-101 locally

Manual control, diagnostics and joint tests work without an organization, API key or tunnel. Try the [simulator](../README.md#start-in-simulation) first. Stop it with **Ctrl+C** before starting the hardware server.

Use Python 3.12 from the repository root. If you followed the quickstart, activate the environment with `source .venv/bin/activate` on macOS or Linux, or `.\.venv\Scripts\Activate.ps1` in PowerShell. Then install the full dependencies.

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

## Test individual joints

Open **Robot Control**. Expand **Motor diagnostics** below the workspace to check encoder counts and torque. On narrow screens, scroll across the table to see all readings. Speed, current and load are raw readings. Under **Joint tests**, select one joint or **All six joints**, choose **Run test** and confirm the movement. Try this sequence in simulation first.

Each joint moves 112 encoder counts (about 10°) toward the side with more calibrated travel, holds for one second and returns to its measured starting position. The table shows start, moved and return readings. Each target has a tolerance of 24 counts. The full sequence checks shoulder pan, shoulder lift, elbow flex, wrist flex, wrist roll and gripper in order. **Server Inspector → All events** shows the per-joint results.

**Stop test** interrupts the sequence and requests a hold at the current pose. A failed check also ends the sequence. If the dashboard says **Checking arm…**, wait for the check to finish. Inspect the arm and readings before proceeding. Motors stay engaged between checks and after the test. After any active grant ends, support the stationary arm. Choose **Disconnect arm** on **Robot Control** or **Setup** and confirm **Release and disconnect**. The controller verifies that all six motors have released before closing the connection.

Calibrated limits cannot establish clearance or prevent collisions. Supervise every movement. Grasping is experimental.

## Tracking and faults

The controller checks raw positions before conversion, including gripper travel. During single-joint travel, the controller limits each target to 30 encoder counts ahead of the measured position for the five rotating joints and 24 for the gripper. **Server Inspector → All events → Motor fault** shows the last available joint reading before a hold and, when confirmed, the encoder reading immediately afterward.

**Reviewed start.** The server binds all six `start_encoders` to a saved preview. Manual controls supply their own reviewed readings automatically. A fresh check rejects movement, drift over two counts on any joint or a reversal of the reviewed direction before sending a goal. Read fresh state after a rejection. A confirmed **No movement commanded** leaves the grant available for replanning. A successful single move needs an unchanged encoder and zero reported speed throughout the settling window. A feedback gap over 250 ms during physical travel interrupts the move and requests a hold.

**Small moves.** A nonzero request needs measured travel in the requested direction. The target tolerance is one third of the requested travel, rounded down and bounded to 2–24 counts. For example, a 46-count step must travel at least 31 counts to finish within 15 of the target. The preview flags rotations requiring tighter accuracy than the 24-count hold tolerance. The team checks recent reports for comparable errors before assigning a move.

**Replanning.** Joint tests are optional diagnostics. The team can plan from live readings immediately after connecting. Previews report the requested travel and allowed error in encoder counts. Check the [preview and receipt](robot-mcp.md#commit-a-reviewed-move) to distinguish a refusal from a command that may have run. The team can read fresh state, compare other previews and choose a different step within the same active task. A successful move reports the starting and measured positions, target, unit, absolute error and tolerance. The assigned decision owner uses the measured result to plan any remaining work.

After a **stopped short** result, the controller remembers the miss for that joint and direction. For both manual and employee moves it rejects a step before motion if it starts within 24 counts of the earlier start and requires tighter accuracy than observed. The team can replan. A settled move in that direction clears the entry. A group clears only the directions it traveled, after every joint settles. Disconnecting clears local entries. Hosted playbooks and inbox reports survive a restart. The controller does not download or enforce those reports.

**Stopped short.** During an employee or inspector rotation longer than 24 counts, a joint can settle inside the hold tolerance yet miss the target. If it made measurable progress beyond the target tolerance and stopped at its furthest reading with zero reported speed, the controller ends the entire grant and checks a hold at the measured pose. The move fails. A confirmed hold returns the arm to manual mode with motors engaged. Inspect the arm for obstruction or load before considering a new grant. Never automatically enlarge or retry a failed move. Insufficient progress, unstable readings, a failed hold and servo faults still lock motion. Direct manual moves, joint checks and gripper moves retain the stricter fault lock.

**Tracking diagnostics.** On hardware, **Server Inspector → All events → Connected** records the servo gains and dead zones when available, without changing them. The controller reads back the goal register at engagement, at the 30-count intermediate limit for rotations, at the final target and when holding. LeRobot can retry that read once after a communication error. A failed read or mismatched goal locks motion.

When a rotation reaches the intermediate limit, the 0.6-second progress check starts from that command. The controller waits for encoder movement without advancing or repeating the command. **Intermediate goal confirmed** means the motor registered the command but the encoder showed no further progress. Check for binding or unexpected load before another move.

**Recover from a fault.** Motion stays locked. Inspect **Motor diagnostics** and the ticket’s **Event log**. Support the stationary arm, choose **Disconnect arm** in the fault banner and confirm **Release and disconnect**. If the release cannot be verified, keep supporting the arm and check motor power. Resolve the fault before using **Connect arm**. Reconnecting starts manual control and never resumes a test or grant.

## Supervised hardware trial

Start with the [simulated group](robot-mcp.md#try-coordinated-movement-in-simulation) and verify individual joints first. You can run the following checks locally without a tunnel or organization.

- [ ] Secure the arm, empty the jaws, clear the full swept space and keep the physical power cutoff accessible from outside that space. Connect and engage. Leave AI control off.
- [ ] In **Server Inspector → MCP tools**, run `preview_joint_group` for two small rotary changes from the measured pose. Enter **absolute angles**. Leave other fields blank. Check both tips and the whole path, including the elbow. The preview cannot detect obstacles.
- [ ] Select `move_joint_group` and **Review move**. Check current and target angles. Confirm **Move once** only if the sweep is clear. Watch both joints and check the individual measurements and errors in **Server Inspector → All events**. Verify the other joints held.
- [ ] On a separately reviewed, unloaded trial, check **Emergency stop** during travel. Confirm the whole arm stops and holds, the grant ends and motion never resumes on its own. If the hold is uncertain, keep clear. A software stop depends on communication.
- [ ] Validate each intended combination, direction and starting region under supervision. Record tracking, final errors and stopping travel. Stop testing on any fault, unexpected contact, drift or unexplained result. Reassess after changes to calibration, tuning, mounting or hardware.

After verifying the arm, [check the team’s roles and guidance](team.md#how-the-team-uses-playbooks) and keep the first supervised task within the tested conditions. No restart is needed. A readiness check cannot certify the physical setup.

**Hardware limits.** Each group moves two to five rotary joints by up to 10° each, using half the usual encoder step. The gripper holds position. Use empty jaws and no payload. Detected jaw contact blocks groups until a verified opening. Motor current and load checks cannot establish that the jaws are empty. Deliberate visual overshoot remains simulation-only.

The controller checks all six encoders before committing. More than two counts of drift or nonzero speed invalidates the reviewed start. Every planned change must exceed that two-count margin. Each tick sends one [LeRobot group write](https://github.com/huggingface/lerobot/blob/main/src/lerobot/motors/motors_bus.py) and reads back each commanded goal. All joints wait together if one would fall too far behind. Each joint’s lead is bounded by its own travel and the absolute tracking limit, with an allowance for one tick. This prevents a stationary short axis from being masked by the tolerance for a long move. Each moving joint must reach its tolerance. All six encoders must remain stable with zero reported speed for 100 ms. Preview duration excludes communication, waiting and settling.

The controller checks motor alarms, torque, current and absolute drive load against the [servo settings](https://github.com/Mowibox/stm32-sts3215-lib/blob/main/docs/sts3215_memory_table.md). A feedback gap over 250 ms, tracking failure or missed goal write stops the group and requests a measured hold. Never retry an uncertain move. Check **Server Inspector → All events** and `get_joint_group` first.

## Motor tuning

Open **Setup → SO-101 follower → Motor tuning**. Connected motors are read-only. P controls how strongly the servo corrects position error. Only P is editable, from the local dashboard.

1. End any motion grant. Support the stationary arm before choosing **Disconnect arm → Release and disconnect**. All six joints can drop. Keep USB and power attached. Select the port and calibration, then **Read gains**. Each read or edit briefly opens the bus with torque off. In simulation, the gains are already visible.
2. Select a joint. Enter a whole number from **1 to 32** and choose **Apply P**. Review the joint and both values before confirming. Change one joint at a time. Higher gains can cause vibration.
3. Check **Current P** and **Server Inspector → All events → Motor tuned**. The controller writes once, verifies the reading and leaves the motors released. **Restore original** writes the value from before that joint’s first edit, even across restarts with the same profile. It can restore a saved value above 32.
4. When ready, choose **Connect arm** and confirm **Connect and engage**. After a gripper change, check **Gripper feedback**. Contact detection needs a reference matching the new settings.

[Servo memory](https://github.com/adoodevv/so101_ros2/blob/main/so101_hardware/README.md#parameters) retains P after shutdown. Keep `local/.config` for restoration. Other controllers can overwrite gains on connection. If verification fails, choose **Read gains** before making another change. Simulation only changes the displayed gains for the current server session.

## Gripper contact detection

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
