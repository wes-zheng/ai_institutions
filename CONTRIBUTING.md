# Contributing

I’m especially interested in changes that help someone see how an AI team made a decision and whether the action worked. A reproducible failure is useful too.

## Share a Robot Arm Operations experiment

1. Start with the [free simulator](examples/robot_arm_ops_team/README.md#start-in-simulation). No physical arm, account or paid run is required.
2. Pick one question. For example, does an exact joint target make it easier to check that only the assigned joint moved? Keep the starting pose and goal fixed. Change one instruction, setting or input.
3. Open a GitHub issue using [Robot arm experiment](.github/ISSUE_TEMPLATE/robot-arm-experiment.md). Include the commit from `git rev-parse --short HEAD`. Use role names and count employee-to-employee handoffs separately from robot commands.

**Example of a local comparison.** Use the simulator’s initial pose. Move shoulder pan from 0° to +5° with **+**, return it to 0°, then enter **5** in the target field and press Enter. Record the settled angle and check the other five joints in each run. If both read 5° with no other changes, report that result with zero handoffs. This checks two local controls. Only a hosted run can show how a model interpreted an instruction.

Share a short, synthetic account of what happened. Keep keys, configuration files, endpoint URLs, task IDs, inboxes, logs and camera images private. If a role or playbook changed, quote only the relevant public lines.

## Propose a change

For your own hosted team, [ask the manager](examples/robot_arm_ops_team/README.md#ask-the-manager-to-change-how-the-team-works) to make the change. A pull request is only needed to share a change to the example itself.

Keep a pull request focused on one change and explain how you checked it. For a procedure change, keep the role, playbook and any affected Mermaid diagram consistent. For documentation fixes, check the commands and links you touched.

Follow [Verification](examples/robot_arm_ops_team/docs/testing.md#verification) to install the test dependencies. From the example directory, choose the smallest relevant check.

| Change | Offline command |
| --- | --- |
| Role or playbook alignment | `python -m pytest tests/test_organization.py` |
| Scripted decisions and handoffs | `python -m pytest tests/test_decision_replay.py` |
| Geometry and image measurement examples | `python -m pytest tests/test_geometry_playbook.py tests/test_image_measurements_playbook.py` |
| Robot tools and permissions | `python -m pytest tests/test_mcp.py` |

The [example licenses](examples/robot_arm_ops_team/README.md#licenses) cover the code, writing and bundled assets separately.
