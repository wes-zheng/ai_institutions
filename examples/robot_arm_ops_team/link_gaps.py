import math
from functools import cache
from itertools import combinations

from kinematics import arm_model, model_angle, single_joint_bounds_mm

try:
    import coal
    import numpy as np
except ImportError:
    coal = None

_MAX_INTERVALS = 16


@cache
def _meshes():
    scene, data = arm_model()

    def triples(index):
        # The bundled GLB stores tightly packed XYZ vertices and triangle indices
        accessor = scene["accessors"][index]
        view = scene["bufferViews"][accessor["bufferView"]]
        offset = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
        dtype = {5123: "<u2", 5125: "<u4", 5126: "<f4"}[accessor["componentType"]]
        count = accessor["count"] * (3 if accessor["type"] == "VEC3" else 1)
        return np.frombuffer(data, dtype, count, offset).reshape(-1, 3)

    meshes = []
    for node in scene["nodes"]:
        mesh = coal.BVHModelOBBRSS()
        mesh.beginModel(0, 0)
        for part in scene["meshes"][node["mesh"]]["primitives"]:
            offset = mesh.num_vertices
            mesh.addVertices(triples(part["attributes"]["POSITION"]).astype(float) * 1000)
            mesh.addTriangles(triples(part["indices"]).astype(np.int64) + offset)
        mesh.endModel()
        mesh.computeLocalAABB()
        origin = np.array(node["matrix"]).reshape(4, 4).T
        origin[:3, 3] *= 1000
        meshes.append((node["name"], mesh, origin))
    return meshes


def _objects(positions):
    transform = np.eye(4)
    objects = []
    for name, mesh, origin in _meshes():
        if name != "base":
            angle = model_angle(name, positions[name])
            c, s = math.cos(angle), math.sin(angle)
            transform = transform @ origin @ ((c, -s, 0, 0), (s, c, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))
        pose = coal.Transform3s(transform[:3, :3], transform[:3, 3])
        objects.append(coal.CollisionObject(mesh, pose, False))
    return objects


def model_link_gaps(poses):
    return _sampled_gaps(poses, None)[0]


def _sweep_pairs(names, pairs, distance, displacements):
    # With one moving joint each changing pair has a fixed upstream mesh.
    # Include every such pair, even those pruned from the sampled minima.
    covered = []
    closest = math.inf
    pair = None
    for (i, j), moving in pairs.items():
        if not moving:
            continue
        gap = distance(0, i, j)
        if not math.isfinite(gap) or names[j] not in displacements:
            return None, None
        links = [names[i], names[j]]
        covered.append(links)
        bound = gap - displacements[names[j]]
        if bound < closest:
            closest = bound
            pair = {
                "links": links,
                "start_mm": round(gap, 2),
                "lower_bound_mm": max(0, math.floor(bound * 100) / 100),
            }
    return covered, pair


def _sampled_gaps(poses, displacements):
    if coal is None or None in poses[0].values():
        return None, None, None
    if len(poses) > _MAX_INTERVALS + 1:
        stride = (len(poses) - 1) / _MAX_INTERVALS
        poses = [poses[round(i * stride)] for i in range(_MAX_INTERVALS + 1)]
    names = [name for name, _, _ in _meshes()]
    changed = {name for name in poses[0] if any(pose[name] != poses[0][name] for pose in poses)}
    # Neighbors share a joint. Only joints between two meshes affect their relative pose.
    pairs = {
        (i, j): bool(changed.intersection(names[i + 1 : j + 1]))
        for i, j in combinations(range(len(names)), 2)
        if j > i + 1
    }
    request = coal.DistanceRequest()
    request.enable_signed_distance = False

    samples = [_objects(pose) for pose in poses]

    @cache
    def distance(index, i, j):
        objects = samples[index]
        return coal.distance(objects[i], objects[j], request, coal.DistanceResult())

    closest = {False: math.inf, True: math.inf}
    minima = {}
    for index, objects in enumerate(samples):
        boxes = [obj.getAABB() for obj in objects]
        # Box distances cheaply rule out pairs that cannot beat the best triangle distance
        for bound, i, j in sorted((boxes[i].distance(boxes[j]), i, j) for i, j in pairs):
            moving = pairs[i, j]
            # Keep every gap that could round to zero, even behind an existing overlap
            if (index and not moving) or bound > max(closest[moving], 0.05):
                continue
            if minima.get((i, j)) == 0:
                continue
            gap = distance(index, i, j)
            closest[moving] = min(closest[moving], gap)
            minima[i, j] = min(minima.get((i, j), math.inf), gap)

    results = []
    for (i, j), gap in sorted(minima.items(), key=lambda item: item[1]):
        moving = pairs[i, j]
        minimum = round(gap, 1)
        if minimum and (gap > closest[moving] or (results and not moving)):
            continue
        initial = round(distance(0, i, j), 1)
        final = round(distance(len(samples) - 1, i, j), 1) if moving else initial
        zero = "new" if not minimum else "none"
        if not initial:
            zero = "changing_at_start" if moving else "fixed_at_start"
        results.append(
            {
                "links": [names[i], names[j]],
                "relative_pose_changes": moving,
                "start_mm": initial,
                "sampled_min_mm": minimum,
                "sampled_zero": zero,
                "end_mm": final,
                "trend": "opening" if final > initial else "closing" if final < initial else "unchanged",
            }
        )
    if not displacements:
        return results, None, None
    covered, limiting = _sweep_pairs(names, pairs, distance, displacements)
    return results, covered, limiting


def add_plan_gaps(start, plans):
    primary = plans[0][0] if plans and plans[0] else None
    if primary:
        primary["model_sweep"] = None
    for plan in plans:
        pose = start
        for step in plan:
            target = step.get("predicted_position")
            if target is None:
                break
            joint = step["joint"]
            delta = target - pose[joint]
            intervals = min(_MAX_INTERVALS, max(2, math.ceil(abs(delta) / 2)))
            samples = [pose | {joint: pose[joint] + delta * i / intervals} for i in range(1, intervals)]
            end = pose | {joint: target}
            offsets = step.get("max_link_displacement_mm") if step is primary else None
            step["model_link_gaps"], covered, limiting = _sampled_gaps([pose, *samples, end], offsets)
            if step is not primary:
                for gap in step["model_link_gaps"] or ():
                    del gap["trend"]
            if offsets and None not in pose.values():
                step["model_sweep"] = {
                    "bounds_mm": single_joint_bounds_mm(pose, offsets),
                    "covered_pairs": covered,
                    "limiting_pair": limiting,
                    "uncertainty_mm": None,
                }
            pose = end
