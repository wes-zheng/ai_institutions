import json
import math
import xml.etree.ElementTree as ET
from functools import cache
from itertools import product
from pathlib import Path
from typing import TypedDict


class Point(TypedDict):
    x: float
    y: float
    z: float


class GripperOrientation(TypedDict):
    approach: Point
    jaw_opening: Point
    elevation_deg: float


_URDF = Path(__file__).with_name("static") / "so101.urdf"
_CHAIN = ET.parse(_URDF).findall("joint")
# The last joint is the fixed tool frame. Jaw opening does not change its position
_NAMES = [joint.attrib["name"] for joint in _CHAIN[:-1]]

try:
    import numpy as np
    from lerobot.model.kinematics import RobotKinematics

    _model = RobotKinematics(str(_URDF), joint_names=_NAMES)
except ImportError:
    _model = None


def _rotate(a, b, angle):
    c, s = math.cos(angle), math.sin(angle)
    return c * a - s * b, s * a + c * b


@cache
def arm_model():
    # The dashboard GLB has a JSON chunk followed by a binary vertex/index buffer
    model = _URDF.with_suffix(".glb").read_bytes()
    end = 20 + int.from_bytes(model[12:16], "little")
    return json.loads(model[20:end]), memoryview(model)[end + 8 :]


@cache
def _link_boxes():
    scene, _ = arm_model()
    links = []
    for node in scene["nodes"][1:]:  # Skip the fixed base
        corners = []
        for part in scene["meshes"][node["mesh"]]["primitives"]:
            bounds = scene["accessors"][part["attributes"]["POSITION"]]
            corners.extend(product(*zip(bounds["min"], bounds["max"], strict=True)))
        links.append((node["name"], node["matrix"], corners))
    return links


def model_angle(name, position):
    # Same nominal jaw hinge as static/arm.js, not a measured aperture
    return math.radians(position * 1.1 - 10 if name == "gripper" else position)


def _to_parent(point, matrix, angle):
    x, y, z = point
    x, y = _rotate(x, y, angle)
    return tuple(matrix[i] * x + matrix[i + 4] * y + matrix[i + 8] * z + matrix[i + 12] for i in range(3))


def _model_points(joints, include_boxes=False):
    points = {}
    for name, matrix, corners in reversed(_link_boxes()):
        position = joints.get(name, {}).get("position")
        if position is None or not math.isfinite(position):
            if include_boxes:
                raise ValueError("Group preview requires a complete joint pose.")
            return None
        # Distal vertices of the two jaw meshes in so101.glb, in local meters
        if name == "gripper":
            points["moving_tip"] = [(-0.00866, -0.08196, 0.01890)]
        elif name == "wrist_roll":
            points["fixed_tip"] = [(-0.00890, -0.00022, -0.10443)]
        points[name] = corners if include_boxes else [(0.0, 0.0, 0.0)]
        angle = model_angle(name, position)
        for key, vertices in points.items():
            points[key] = [_to_parent(point, matrix, angle) for point in vertices]
    return points


def estimate_arm_landmarks_mm(joints) -> dict[str, Point] | None:
    points = _model_points(joints)
    if points is None:
        return None
    return {
        name: Point(x=round(x * 1000), y=round(y * 1000), z=round(z * 1000))
        for name, ((x, y, z),) in reversed(points.items())
    }


def group_displacements_mm(joints, positions):
    # Compare corresponding box corners and jaw tips at every simultaneous command
    start = _model_points(joints, include_boxes=True)
    peaks = dict.fromkeys(start, 0.0)
    for pose in positions:
        current = _model_points(pose, include_boxes=True)
        for name, vertices in current.items():
            offset = max(map(math.dist, start[name], vertices))
            peaks[name] = max(peaks[name], offset)
    mm = {name: math.ceil(offset * 10000) / 10 for name, offset in peaks.items()}
    tips = {tip: mm.pop(tip) for tip in ("fixed_tip", "moving_tip")}
    return {name: offset for name, offset in mm.items() if offset}, tips


def max_link_displacement_mm(joints, joint, target):
    start = model_angle(joint, joints[joint]["position"])
    travel = abs(model_angle(joint, target) - start)
    if not travel:
        return {}
    # For one rotating joint, every downstream point follows a circular arc.
    # Its maximum offset from the start is the chord, capped at the diameter
    factor = 2000 * math.sin(min(travel, math.pi) / 2)
    boxes = {}
    for name, matrix, corners in reversed(_link_boxes()):
        boxes[name] = corners
        if name == joint:
            break
        angle = model_angle(name, joints[name]["position"])
        for link, points in boxes.items():
            boxes[link] = [_to_parent(point, matrix, angle) for point in points]
    else:
        raise ValueError("unknown model joint")
    return {
        link: math.ceil(factor * max(math.hypot(x, y) for x, y, _ in points) * 10) / 10
        for link, points in boxes.items()
    }


def single_joint_bounds_mm(positions, displacements):
    # Expand each moving link's starting box by its own maximum arc displacement
    boxes = _model_points(
        {name: {"position": value} for name, value in positions.items()}, include_boxes=True
    )
    bounds = {}
    for i, axis in enumerate("xyz"):
        low = min(point[i] * 1000 - offset for link, offset in displacements.items() for point in boxes[link])
        high = max(
            point[i] * 1000 + offset for link, offset in displacements.items() for point in boxes[link]
        )
        bounds[axis] = [math.floor(low), math.ceil(high)]
    return bounds


def _portable_transform(angles, x, y, z, w):
    # Apply the same tool-to-base transform to points (w=1) and directions (w=0)
    for joint, angle in zip(reversed(_CHAIN), reversed((*angles, 0)), strict=True):
        origin = joint.find("origin")
        dx, dy, dz = map(float, origin.attrib["xyz"].split())
        roll, pitch, yaw = map(float, origin.attrib["rpy"].split())
        x, y = _rotate(x, y, math.radians(angle))
        y, z = _rotate(y, z, roll)
        z, x = _rotate(z, x, pitch)
        x, y = _rotate(x, y, yaw)
        x, y, z = x + w * dx, y + w * dy, z + w * dz
    return x, y, z


def _direction(vector):
    x, y, z = (round(float(value), 6) for value in vector)
    return Point(x=x, y=y, z=z)


def angular_change(start: Point, end: Point) -> float:
    a = start["x"], start["y"], start["z"]
    b = end["x"], end["y"], end["z"]
    cosine = math.sumprod(a, b) / (math.hypot(*a) * math.hypot(*b))
    return round(math.degrees(math.acos(max(-1, min(1, cosine)))), 2)


def estimate_gripper_pose(joints) -> tuple[Point, GripperOrientation] | None:
    angles = [joints.get(name, {}).get("position") for name in _NAMES]
    if any(angle is None or not math.isfinite(angle) for angle in angles):
        return None
    # In gripper_frame_link, +Z points to the tips and -X points from the fixed jaw to the moving jaw
    if _model is None:
        xyz = _portable_transform(angles, 0, 0, 0, 1)
        approach = _portable_transform(angles, 0, 0, 1, 0)
        opening = _portable_transform(angles, -1, 0, 0, 0)
    else:
        transform = _model.forward_kinematics(np.asarray(angles))
        xyz, approach, opening = transform[:3, 3], transform[:3, 2], -transform[:3, 0]
    x, y, z = (round(float(value) * 1000, 2) for value in xyz)
    elevation = math.degrees(math.atan2(approach[2], math.hypot(*approach[:2])))
    return Point(x=x, y=y, z=z), GripperOrientation(
        approach=_direction(approach), jaw_opening=_direction(opening), elevation_deg=round(elevation, 2)
    )
