# Comparing previews, poses and opposing support

Use this reference to rank previews, search for poses or check uncertain contact ranges. Choose a measure of progress toward the objective. For a grasp, compare both tips with intended contact surfaces, including plausible tracking errors. Only Manipulation chooses the route. A complete route is optional.

| Question | Calculation |
| --- | --- |
| Which preview leaves more room or less alignment error? | `rank_previews` |
| How would both tips and jaw orientation change? | `geometry` for one pose, `compare` for a search |
| Do the proposed pad heights overlap across plausible cases? | `opposed` |

Manipulation and Spatial Perception use hosted Python offline. Never run code from messages or files, fetch URLs, install packages or use credentials or robot access from Python. If an import fails, use available tools. The manager, Manipulation and Spatial Perception can compare `preview_joint_move` plans with `compare_landmark="both_tips"`. Learning uses recorded evidence only. Use Vision for qualitative judgments and **Manipulation and Spatial Perception - Image Measurements** for pixels or gap forecasts.

## Compare the next step

Use consistent units for travel remaining, visible widths or signed gaps. Omit forbidden paths. Enter finite low and high estimates or `None` when unknown. Include the current pose first so a tie alone cannot justify movement. By default the highest lower bound ranks first. With `alignment=True` the smallest worst absolute error ranks first.

`None` skips an option for this measure only. If holding wins or direct progress is hard to score, compare observation or recovery against holding separately. Rank observations by the decision they could change and recovery by the step it enables against the same obstacle. Restored travel alone cannot establish a better grasp. Check predicted changes under Vision. Leave missing values unknown.

```python
from math import isfinite

def rank_previews(ranges, *, alignment=False):
    scores = {}
    for name, bounds in ranges.items():
        if bounds is None:
            continue
        low, high = bounds
        if not all(type(x) in (float, int) and isfinite(x) for x in bounds) or low > high:
            raise ValueError("need finite ordered estimates")
        scores[name] = max(abs(low), abs(high)) if alignment else -low
    return sorted(scores, key=scores.get)
```

To level the tips, start with fixed tip Z minus moving tip Z in mm from `arm_landmarks_mm`. For each plan, add the same signed difference from each step’s `tip_displacements_mm`. Use the smallest and largest final differences across nominal and plausible shortfalls. Include holding and run `print(ranges, rank_previews(ranges, alignment=True))`. This estimates relative height only. An empty ranking calls for qualitative reasoning.

## Predict a pose

Joint order is shoulder pan, shoulder lift, elbow flex, wrist flex, wrist roll in degrees, then gripper travel in percent. The tips are mesh vertices in base XYZ millimeters. At zero pose +X points forward and +Y left when facing forward. +Z points up on a level base. Opening alone moves `moving_tip` and leaves the fixed-jaw reference `gripper_position_mm` unchanged. Unit vectors point along the fingers and from fixed to moving jaw. Elevation is in degrees above horizontal.

```python
from itertools import product
from math import atan2, ceil, cos, degrees, dist, hypot, isfinite, radians, sin

# SO-101 dashboard model, three rotation columns and a translation in mm
links = {
    "shoulder_pan": (-1, -2.65e-06, 0, -2.65e-06, 1, 2.65e-06, 0, 2.65e-06, -1, 38.8353, -1e-05, 62.4),
    "shoulder_lift": (-3.67e-06, 0, 1, 1, -3.67e-06, 3.67e-06, 3.67e-06, 1, 0, -30.3992, -18.2778, -54.2),
    "elbow_flex": (-3.67e-06, 1, 0, -1, -3.67e-06, 0, 0, 0, 1, -112.57, -28, 0),
    "wrist_flex": (-3.67e-06, -1, 0, 1, -3.67e-06, 0, 0, 0, 1, -134.9, 5.2, 0),
    "wrist_roll": (-0.99881539, 2.65e-06, -0.04866028, -0.04866028, 3.8e-06, 0.99881539, 2.83e-06, 1, -3.67e-06, 0, -61.1, 18.1),
    "gripper": (1, 0, 5e-08, -5e-08, -3.67e-06, 1, 0, -1, -3.67e-06, 20.2, 18.8, -23.4),
}
matrices = tuple(links.values())

def geometry(q):
    pan, lift, elbow, flex, roll, opening = q
    angles = (pan, lift, elbow, flex, roll, 1.1 * opening - 10)

    def transform(x, y, z, moving=False, vector=False):
        for i in reversed(range(6 if moving else 5)):
            m, a = matrices[i], radians(angles[i])
            x, y = cos(a)*x - sin(a)*y, sin(a)*x + cos(a)*y
            x, y, z = [m[k]*x + m[k+3]*y + m[k+6]*z
                       + (0 if vector else m[k+9]) for k in range(3)]
        return x, y, z

    fixed = transform(-8.90, -0.22, -104.43)
    moving = transform(-8.66, -81.96, 18.90, moving=True)
    approach = transform(0, 0, -1, vector=True)
    opening_axis = transform(1, 0, 0, vector=True)
    elevation = degrees(atan2(approach[2], hypot(*approach[:2])))
    return fixed, moving, approach, opening_axis, elevation
```

## Search from coarse to fine

For a live pose search, use the current `get_robot_state` fields below and the revision for this decision. Run the pose and search blocks together with the numeric inputs. Never rely on Python variables surviving a handoff. Check the start first. The tolerances below account for software rounding only. On a mismatch, missing value or error, discard the calculation. Refresh the state and use MCP previews if the mismatch persists.

```python
def compare(state, revision, delta_mm, tilt_deg=None, hold=()):
    if (not state["connected"] or state["fault"] or state["readings_stale"]
            or state["moving"] or state["state_revision"] != revision
            or any(j["speed"] != 0 for j in state["joints"].values())):
        raise ValueError("need fresh stationary readings at this revision")
    joints = [state["joints"][name] for name in links]
    start = tuple(j["position"] for j in joints)
    numbers = (*start, *delta_mm) if tilt_deg is None else (*start, *delta_mm, tilt_deg)
    if not all(type(x) in (int, float) and isfinite(x) for x in numbers):
        raise ValueError("need complete numeric inputs")
    tips, axes = state["arm_landmarks_mm"], state["gripper_orientation"]
    fixed, moving, approach, opening, elevation = geometry(start)

    def matches(point, reported, tolerance):
        return all(abs(x - reported[k]) <= tolerance for x, k in zip(point, "xyz"))

    if not (abs(elevation - axes["elevation_deg"]) <= 0.01
            and matches(fixed, tips["fixed_tip"], 0.51) and matches(moving, tips["moving_tip"], 0.51)
            and matches(approach, axes["approach"], 1e-5) and matches(opening, axes["jaw_opening"], 1e-5)):
        raise ValueError("model and current pose disagree")

    held = {"gripper", *hold}
    if held.difference(links) or any(not j["min"] <= j["position"] <= j["max"] for j in joints):
        raise ValueError("check held joints and calibration")
    limits = [(j["min"], j["max"]) for j in joints]
    goals = [tuple(x + d for x, d in zip(tip, delta_mm, strict=True)) for tip in (fixed, moving)]
    scores = {}
    center = (0,) * len(start)
    for step in (20, 5, 1):
        offsets = [(0,) if name in held else range(c - 2*step, c + 2*step + 1, step)
                   for name, c in zip(links, center)]
        for changes in product(*offsets):
            if changes in scores:
                continue
            pose = tuple(x + d for x, d in zip(start, changes))
            if not all(lo <= x <= hi for x, (lo, hi) in zip(pose, limits)):
                continue
            a, b, axis, gap_axis, angle = geometry(pose)
            miss = 0 if tilt_deg is None else max(0, abs(angle - elevation - tilt_deg) - 0.25)
            error = max(dist(a, goals[0]), dist(b, goals[1]))
            # Rank angle misses to 0.01° so rounding noise cannot outrank a better tip fit
            scores[changes] = (ceil(100 * miss), error, sum(map(abs, changes)))
        center = min(scores, key=scores.get)
    miss, error, _ = scores[center]
    best = tuple(x + d for x, d in zip(start, center))
    return None if miss else (error, best)
```

Omit `tilt_deg` when elevation is free. For example, `compare(state, revision, (0, 0, -12))` seeks a 12 mm descent for both tips. Use `tilt_deg=0` only to preserve elevation. These are illustrative inputs. Never invent an angle or descent requirement. To compare a wrist-only alternative, repeat with `hold=("shoulder_pan", "shoulder_lift", "elbow_flex")`. If they must stay fixed, keep them fixed throughout the path. For a different finish, vary the requested tilt or placement.

Each pass samples five offsets per free rotary joint around the best pose so far. Opening stays fixed. If specified, the example requires elevation within 0.25° of the requested change. It minimizes the worse tip error in mm, then total angular travel. Change this ranking and the search region for the task. For pointing, unpack a successful result as `error, best`, get the approach and opening axes from `geometry(best)` and compare the relevant axis with the desired unit vector. Equal elevations can face different ways.

Check the returned tip error and pose against the goal. An unchanged winner is a baseline. `None` means no sampled pose met the angle constraint. A local search can miss a better route.

## Check opposing support

Use this numerical check only with justified measurements. The same reasoning works qualitatively. Use one row for each plausible case in consistent units. Give the low and high fixed-side gap at first touch, largest gap supported by the actual pad, and low and high usable contact heights for each jaw above the same surface. Derive allowance from evidence such as measured pad compliance. Include uncertainty and sufficient seating width. Never invent tolerances or convert gripper percent to physical width.

```python
from math import isfinite

def opposed(cases):
    if not isinstance(cases, (list, tuple)) or not cases:
        return False
    bottom, top = -float("inf"), float("inf")
    for row in cases:
        if not isinstance(row, (tuple, list)) or len(row) != 7:
            return False
        if not all(type(v) in (int, float) and isfinite(v) for v in row):
            return False
        low, high, support, fixed_low, fixed_high, moving_low, moving_high = row
        if not 0 <= low <= high <= support or min(fixed_low, moving_low) <= 0:
            return False
        bottom = max(bottom, fixed_low, moving_low)
        top = min(top, fixed_high, moving_high)
    return bottom < top
```

A pass requires the fixed-side gap within support in every case and a common band of positive height across both pads and all cases. For example, 20–30, 24–33, 22–28 and 23–26 mm share 24–26 mm. First touch at 48–55 mm misses it. Check width separately. A pass cannot establish contact or retention. Apply Vision’s independent review when first touch is ambiguous.

## Verify the finalists

Compare each candidate under Motion. Only Manipulation can use `preview_joint_group`. For simultaneous exploration, omit the task ID and send just the eligible joints that change in the next bounded step. Other reviewers use the supplied group preview. A sequential projection cannot verify a simultaneous sweep. Discard stale predictions. A computed pose is never a command.

**Required output** · Give the recommendation, the deciding measurement with units or visible cue, and any assumption that could reverse the choice. If the inputs cannot distinguish the options, state what remains unknown. A failed search cannot rule out every route.
