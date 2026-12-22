import math

import pytest

import kinematics
import link_gaps
from controller import JOINTS


# Reference points from LeRobot with the full upstream so101_new_calib.urdf
@pytest.mark.parametrize(
    "angles, expected_mm",
    [
        ((0, 0, 0, 0, 0), (391.36, -0.01, 226.47)),
        ((90, 0, 0, 0, 0), (38.83, -352.53, 226.47)),
        ((0, 20, -30, 40, 45), (401.04, -5.64, 156.80)),
        ((-10, -90, 80, -80, -10), (95.25, 11.33, 332.37)),
    ],
)
def test_base_relative_gripper_frame(angles, expected_mm, monkeypatch):
    joints = {name: {"position": value} for name, value in zip(JOINTS, (*angles, 0), strict=True)}
    expected = dict(zip("xyz", expected_mm, strict=True))
    pose = kinematics.estimate_gripper_pose(joints)
    position, orientation = pose
    assert position == expected
    approach, opening = orientation["approach"].values(), orientation["jaw_opening"].values()
    assert math.hypot(*approach) == pytest.approx(1, abs=1e-6)
    assert math.hypot(*opening) == pytest.approx(1, abs=1e-6)
    assert math.sumprod(approach, opening) == pytest.approx(0, abs=2e-6)
    joints["gripper"]["position"] = 100
    assert kinematics.estimate_gripper_pose(joints) == pose
    monkeypatch.setattr(kinematics, "_model", None)
    assert kinematics.estimate_gripper_pose(joints) == pose


def test_axes_point_to_tips_and_from_fixed_to_moving_jaw():
    joints = {name: {"position": 0} for name in JOINTS}
    _, orientation = kinematics.estimate_gripper_pose(joints)
    # At the zero pose the GLB fingers extend along base +X, with the moving jaw above the fixed jaw
    assert orientation["approach"] == pytest.approx({"x": 1, "y": 0, "z": 0}, abs=2e-5)
    assert orientation["jaw_opening"] == pytest.approx({"x": 0, "y": -0.04866, "z": 0.99882}, abs=2e-5)
    assert orientation["elevation_deg"] == 0
    joints["wrist_roll"]["position"] = 180
    _, rolled = kinematics.estimate_gripper_pose(joints)
    assert kinematics.angular_change(orientation["approach"], rolled["approach"]) == 0
    assert kinematics.angular_change(orientation["jaw_opening"], rolled["jaw_opening"]) == 180
    joints["wrist_flex"]["position"] = 90
    _, down = kinematics.estimate_gripper_pose(joints)
    assert down["elevation_deg"] == -90


@pytest.mark.parametrize("missing", [None, float("nan"), float("inf")])
def test_incomplete_joint_readings_do_not_invent_a_pose(missing):
    joints = {name: {"position": 0} for name in JOINTS}
    joints["wrist_roll"]["position"] = missing
    assert kinematics.estimate_gripper_pose(joints) is None
    assert kinematics.estimate_arm_landmarks_mm(joints) is None

    joints["wrist_roll"]["position"] = 0
    joints["gripper"]["position"] = missing
    assert kinematics.estimate_arm_landmarks_mm(joints) is None
    del joints["gripper"]
    assert kinematics.estimate_arm_landmarks_mm(joints) is None


def test_arm_landmarks_match_dashboard_geometry_in_base_coordinates():
    # Independent GLB reference using the joint origins and the most distal mesh vertices
    # along wrist_roll local -Z and gripper local -Y, without the display's Y-up rotation
    angles = (60, 20, -30, 40, 45, 60)
    joints = {name: {"position": value} for name, value in zip(JOINTS, angles, strict=True)}
    assert kinematics.estimate_arm_landmarks_mm(joints) == {
        "shoulder_pan": {"x": 39, "y": 0, "z": 62},
        "shoulder_lift": {"x": 38, "y": -35, "z": 117},
        "elbow_flex": {"x": 71, "y": -92, "z": 213},
        "wrist_flex": {"x": 137, "y": -206, "z": 241},
        "wrist_roll": {"x": 179, "y": -243, "z": 211},
        "gripper": {"x": 213, "y": -247, "z": 201},
        "fixed_tip": {"x": 217, "y": -321, "z": 153},
        "moving_tip": {"x": 276, "y": -299, "z": 226},
    }


def test_opening_the_gripper_only_moves_the_moving_tip():
    joints = {name: {"position": 0} for name in JOINTS}
    closed = kinematics.estimate_arm_landmarks_mm(joints)
    assert closed is not None
    assert closed["fixed_tip"] == {"x": 398, "y": 0, "z": 225}
    assert closed["moving_tip"] == {"x": 396, "y": 0, "z": 232}
    joints["gripper"]["position"] = 100
    opened = kinematics.estimate_arm_landmarks_mm(joints)
    assert opened == {**closed, "moving_tip": {"x": 311, "y": -5, "z": 337}}


def test_link_offsets_follow_the_downstream_chain_and_jaw_pose():
    joints = {name: {"position": 0} for name in JOINTS}
    # With a 60 degree rotation the chord equals the radius
    closed = kinematics.max_link_displacement_mm(joints, "wrist_roll", 60)
    assert closed == {"wrist_roll": 45.0, "gripper": 39.9}
    assert kinematics.max_link_displacement_mm(joints, "wrist_roll", -60) == closed
    joints["gripper"]["position"] = 100
    opened = kinematics.max_link_displacement_mm(joints, "wrist_roll", 60)
    assert opened == {"wrist_roll": 45.0, "gripper": 105.9}
    assert kinematics.max_link_displacement_mm(joints, "gripper", 100) == {}
    assert kinematics.max_link_displacement_mm(joints, "gripper", 0) == {"gripper": 135.8}
    joints["shoulder_pan"]["position"] = -30
    assert kinematics.max_link_displacement_mm(joints, "wrist_roll", 60) == opened


def test_large_joint_arc_includes_farthest_intermediate_excursion():
    joints = {name: {"position": 0} for name in JOINTS}
    assert kinematics.max_link_displacement_mm(joints, "shoulder_pan", 60) == {
        "shoulder_pan": 58.2,
        "shoulder_lift": 71.5,
        "elbow_flex": 204.5,
        "wrist_flex": 261.5,
        "wrist_roll": 360.1,
        "gripper": 361.2,
    }
    joints["shoulder_pan"]["position"] = -110
    half_turn = kinematics.max_link_displacement_mm(joints, "shoulder_pan", 70)
    assert kinematics.max_link_displacement_mm(joints, "shoulder_pan", 110) == half_turn
    with pytest.raises(ValueError, match="unknown model joint"):
        kinematics.max_link_displacement_mm({"other": {"position": 0}, **joints}, "other", 1)


def test_closest_surface_gap_can_be_between_endpoints():
    pytest.importorskip("coal")
    start = dict.fromkeys(JOINTS, 0) | {"wrist_roll": -45, "gripper": 50}
    plan = [{"joint": "wrist_roll", "predicted_position": 45}]
    link_gaps.add_plan_gaps(start, [plan])
    gap = plan[0]["model_link_gaps"][0]
    assert gap["links"] == ["wrist_flex", "gripper"]
    assert gap["trend"] == "closing"
    assert gap["start_mm"] > gap["end_mm"] > gap["sampled_min_mm"] > 0
    assert gap["sampled_min_mm"] == pytest.approx(9.1, abs=0.1)
    assert start["wrist_roll"] == -45


@pytest.mark.parametrize("with_coal", [False, True])
def test_single_sweep_bounds_moving_links_even_without_mesh_distances(with_coal, monkeypatch):
    if with_coal:
        pytest.importorskip("coal")
    else:
        monkeypatch.setattr(link_gaps, "coal", None)
    start = dict(zip(JOINTS, (0, -90, 92, -80, 90, 25), strict=True))
    joints = {name: {"position": value} for name, value in start.items()}
    offsets = kinematics.max_link_displacement_mm(joints, "wrist_flex", -78)
    step = {"joint": "wrist_flex", "predicted_position": -78, "max_link_displacement_mm": offsets}
    other = step.copy()
    link_gaps.add_plan_gaps(start, [[step], [other]])
    assert "model_sweep" not in other
    sweep = step["model_sweep"]
    assert sweep["uncertainty_mm"] is None
    assert sweep["bounds_mm"] == {"x": [67, 158], "y": [-43, 62], "z": [127, 320]}
    if with_coal:
        # An existing fixed overlap must not mask the moving pair
        assert any(not p["relative_pose_changes"] and not p["start_mm"] for p in step["model_link_gaps"])
        pair = sweep["limiting_pair"]
        assert pair["links"] == ["shoulder_pan", "wrist_flex"]
        assert pair["lower_bound_mm"] == pytest.approx(8.40, abs=0.01)
        assert pair["start_mm"] == pytest.approx(10.90, abs=0.01)
    else:
        assert step["model_link_gaps"] is sweep["covered_pairs"] is sweep["limiting_pair"] is None


def test_pan_bound_covers_all_five_changing_nonadjacent_pairs():
    pytest.importorskip("coal")
    start = dict(zip(JOINTS, (-16.31, -90.20, 92, -83.12, 89.45, 26.94), strict=True))
    joints = {name: {"position": value} for name, value in start.items()}
    offsets = kinematics.max_link_displacement_mm(joints, "shoulder_pan", -26.33)
    step = {"joint": "shoulder_pan", "predicted_position": -26.33, "max_link_displacement_mm": offsets}
    link_gaps.add_plan_gaps(start, [[step]])
    sweep = step["model_sweep"]
    assert sweep["covered_pairs"] == [["base", name] for name in JOINTS[1:]]
    assert sweep["limiting_pair"]["links"] == ["base", "shoulder_lift"]
    assert sweep["limiting_pair"]["lower_bound_mm"] == pytest.approx(16.19, abs=0.01)
    # Incomplete data for even the last pair invalidates the entire bound
    del offsets["gripper"]
    link_gaps.add_plan_gaps(start, [[step]])
    sweep = step["model_sweep"]
    assert sweep["covered_pairs"] is sweep["limiting_pair"] is None


def test_single_sweep_includes_pairs_pruned_from_the_sampled_minima():
    pytest.importorskip("coal")
    start = dict(zip(JOINTS, (0, -90, 92, -80, 90, 25), strict=True))
    joints = {name: {"position": value} for name, value in start.items()}
    offsets = kinematics.max_link_displacement_mm(joints, "wrist_flex", -50)
    step = {"joint": "wrist_flex", "predicted_position": -50, "max_link_displacement_mm": offsets}
    link_gaps.add_plan_gaps(start, [[step]])
    pair = step["model_sweep"]["limiting_pair"]
    assert pair["links"] == ["elbow_flex", "wrist_roll"]
    assert pair["links"] in step["model_sweep"]["covered_pairs"]
    assert all(p["links"] != pair["links"] for p in step["model_link_gaps"])
    assert pair["lower_bound_mm"] == 0


def test_existing_overlap_cannot_mask_new_interference_during_a_sweep():
    pytest.importorskip("coal")
    start = dict(zip(JOINTS, (0, -90, 92, -80, 90, 25), strict=True))
    gaps = link_gaps.model_link_gaps([start, start | {"wrist_flex": 100}, start])
    assert any(g["sampled_zero"] == "fixed_at_start" and not g["relative_pose_changes"] for g in gaps)
    new = [g for g in gaps if g["sampled_zero"] == "new"]
    assert len(new) > 1
    for gap in new:
        assert gap["relative_pose_changes"] and gap["sampled_min_mm"] == 0
        assert gap["start_mm"] == gap["end_mm"] > 0


def test_simultaneous_sweep_covers_intermediate_pose_and_both_tips():
    start = {name: {"position": 0} for name in JOINTS}
    start["wrist_roll"]["position"] = -170
    start["gripper"]["position"] = 50
    middle = {**start, "wrist_roll": {"position": 0}, "gripper": {"position": 55}}
    end = {**start, "wrist_roll": {"position": 170}, "gripper": {"position": 60}}
    sweep, tips = kinematics.group_displacements_mm(start, [middle, end])
    final, final_tips = kinematics.group_displacements_mm(start, [end])
    assert sweep.keys() == {"wrist_roll", "gripper"}
    assert sweep["gripper"] > final["gripper"] and sweep["wrist_roll"] > final["wrist_roll"]
    assert tips["fixed_tip"] > final_tips["fixed_tip"]
    assert tips["moving_tip"] > final_tips["moving_tip"]
    with pytest.raises(ValueError, match="complete joint pose"):
        kinematics.group_displacements_mm(start, [middle, {}])
