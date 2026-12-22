from collections import deque

from settings import load_arm_reference, save_arm_reference

# Upper bounds from LeRobot's SOFollower.configure, in native register units
PROTECTIONS = {"Max_Torque_Limit": 500, "Protection_Current": 250, "Overload_Torque": 25}
VIRTUAL_OBJECT = 30
MAX_SAMPLE_GAP = 0.25


def effort_within_limits(readings, limits):
    current = limits.get("Protection_Current", 0)
    torque = limits.get("Max_Torque_Limit", 0)
    overload = limits.get("Overload_Torque", 0)
    if not (0 < current <= 511 and 0 < torque <= 1000 and 0 < overload <= 100):
        raise RuntimeError("motor protection limits unavailable")
    # STS3215 load and torque limit use tenths of a percent, overload uses whole percent
    return 0 <= readings["current"] < current and abs(readings["load"]) < min(torque, 10 * overload)


def _valid_reference(saved, limits):
    return (
        isinstance(saved, dict)
        and all(type(saved.get(k)) in (int, float) for k in ("low", "high", "current", "load"))
        and type(saved.get("count")) is int
        and saved["count"] == 2
        and 0 < saved["low"] <= saved["high"] - 10 <= 90
        and saved["current"] > 0
        and saved["load"] > 0
        and effort_within_limits(saved, limits)
    )


class GripperFeedback:
    def __init__(self, simulated):
        self.simulated = simulated
        self.history = deque(maxlen=6)
        self.calibration = None
        self.identity = None
        self.reference = {}
        self.registers = {}

    def configure(self, identity, registers):
        self.registers = {key: readings["gripper"] for key, readings in registers.items()}
        if not all(0 < self.registers[k] <= cap for k, cap in PROTECTIONS.items()):
            return
        self.identity = [*identity, self.registers]
        self._load_reference()

    def _load_reference(self):
        self.reference = {}
        saved = load_arm_reference("GRIPPER_REFERENCE", self.identity)
        if _valid_reference(saved, self.registers):
            self.reference = saved

    def status(self):
        low, high = self.reference.get("low"), self.reference.get("high")
        ready = False
        if self.simulated:
            ready, low, high = True, 1, 100
            reason = "Simulation · Virtual object at 30% on contact detection only."
        elif self.identity is None:
            reason = "Gripper protection settings unverified. Check the connection and servo settings in Server Inspector → All events."
        elif not self.reference:
            reason = "The operator can choose Calibrate contact in Setup under Operation readiness."
        else:
            ready = True
            reason = "Empty travel reference saved."
        return {
            "ready": ready,
            "protection_verified": self.identity is not None,
            "reason": reason,
            "reference_count": self.reference.get("count", 0),
            "min_position": low,
            "max_position": high,
        }

    @staticmethod
    def include_close(previous, row):
        if row["samples"] < 5 or row["peak_current"] <= 0 or row["peak_load"] <= 0:
            raise ValueError(
                "Insufficient empty-close readings. Check current and load in Motor diagnostics."
            )
        # Keep the intersection of the tested ranges and the highest empty effort
        low = max(previous.get("low", 0), row["target"], row["position"])
        high = min(previous.get("high", 100), row["start_position"])
        if high - low < 10:
            raise ValueError(
                "Insufficient gripper travel. Check the measured positions in Motor diagnostics."
            )
        return {
            "count": previous.get("count", 0) + 1,
            "low": low,
            "high": high,
            "current": max(previous.get("current", 0), row["peak_current"]),
            "load": max(previous.get("load", 0), row["peak_load"]),
        }

    def save(self, reference):
        save_arm_reference("GRIPPER_REFERENCE", self.identity, reference)
        self.reference = reference

    def close_issue(self, start, target):
        status = self.status()
        if not status["ready"]:
            return status["reason"]
        low, high = status["min_position"], status["max_position"]
        if not low <= target < start <= high:
            return f"Contact detection requires closing inside the reference range {low}–{high}%."
        if self.simulated and start <= VIRTUAL_OBJECT:
            return "Open the simulated gripper above 30% first."
        return None

    def record(self, trace, outcome):
        self.history.appendleft({**trace.data, "outcome": outcome})


class GripperRun:
    def __init__(self, target, feedback, mode):
        self.data = {"target": target, "samples": 0, "peak_current": 0, "peak_load": 0}
        self.detect = mode == "detect"
        self.check_effort = mode != "avoid"
        self.last = None
        self.candidate = None
        self.max_current = feedback.reference.get("current", 0)
        self.max_load = feedback.reference.get("load", 0)
        self.limits = PROTECTIONS if feedback.simulated else feedback.registers

    def sample(self, info, now, started=None):
        if self.last is None:
            self.last = started if started is not None else now
        gap = now - self.last
        self.last = now
        row = self.data
        row.setdefault("start_position", info["position"])
        row.update(
            position=info["position"],
            samples=row["samples"] + 1,
            peak_current=max(row["peak_current"], info["current"]),
            peak_load=max(row["peak_load"], abs(info["load"])),
        )
        if self.check_effort:
            if gap > MAX_SAMPLE_GAP:
                raise RuntimeError("gripper feedback interrupted")
            if not effort_within_limits(info, self.limits):
                raise RuntimeError("gripper effort outside limits")

    def contact(self, info, lag, travel):
        # Freeze the command on the first loaded sample. Require repeat evidence
        # at rest before accepting contact, never convert a stall or fault
        loaded = info["current"] > self.max_current and abs(info["load"]) > self.max_load
        if self.candidate is not None:
            if (
                not loaded
                or lag <= 0
                or travel <= 0
                or abs(info["encoder"] - self.candidate) > 2
                or info["speed"] != 0
            ):
                raise RuntimeError("ambiguous gripper resistance")
            return True
        if loaded and info["speed"] == 0:
            if travel <= 0 or lag <= 0:
                raise RuntimeError("unexpected gripper resistance")
            self.candidate = info["encoder"]
        return False
