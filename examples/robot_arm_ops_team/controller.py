import asyncio
import logging
import math
import secrets
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from functools import partial
from typing import TypedDict

from gripper import (
    MAX_SAMPLE_GAP,
    PROTECTIONS,
    VIRTUAL_OBJECT,
    GripperFeedback,
    GripperRun,
    effort_within_limits,
)
from kinematics import (
    angular_change,
    estimate_arm_landmarks_mm,
    estimate_gripper_pose,
    group_displacements_mm,
    max_link_displacement_mm,
)
from link_gaps import add_plan_gaps, model_link_gaps
from settings import load_motor_gains, motor_profile, save_motor_gains

logger = logging.getLogger(__name__)

JOINTS = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper")
JOG_COUNTS = 112
POSITION_TOLERANCE = 24
TRACKING_TIMEOUT = 0.6
SETTLE_SECONDS = 0.1
STEP_SECONDS = 0.04
MAX_READING_AGE = 1.5
MAX_GROUP_DEGREES = 10
START_TOLERANCE = 2


class HoldResult(TypedDict):
    verified: bool
    simulated: bool
    state_revision: int
    readings_stale: bool | None
    moving: bool
    engaged: bool
    fault: str | None


def _stable_sample(previous, position, now):
    return previous if previous and previous[0] == position else (position, now)


def _goal_tolerance(distance):
    return min(POSITION_TOLERANCE, max(2, distance // 3))


def _delta_mm(before, after):
    return {axis: after[axis] - before[axis] for axis in before}


def _tip_deltas(before, after):
    return {tip: _delta_mm(before[tip], after[tip]) for tip in ("fixed_tip", "moving_tip")}


def _open_bus(port, robot_id):
    if not port or not robot_id:
        raise ValueError("select a serial port and calibration ID")
    try:
        from lerobot.robots.so_follower import SO101Follower, SO101FollowerConfig
    except ImportError as exc:
        raise RuntimeError(
            "LeRobot is unavailable. From the repository root, run "
            "python -m pip install -r examples/robot_arm_ops_team/requirements.txt"
        ) from exc

    arm = SO101Follower(SO101FollowerConfig(port=port, id=robot_id, disable_torque_on_disconnect=False))
    bus = arm.bus
    # SOFollower.connect() configures and enables motors. Opening the bus only observes
    bus.connect()
    try:
        if set(arm.calibration) != set(JOINTS) or not bus.is_calibrated:
            raise RuntimeError("saved calibration does not match the arm")
        if any(bus.sync_read("Operating_Mode", normalize=False).values()):
            raise RuntimeError("all joints must be in position mode")
        limits = {}
        for name, cal in arm.calibration.items():
            if not 0 <= cal.range_min < cal.range_max <= 4095 or cal.id != bus.motors[name].id:
                raise RuntimeError(f"invalid calibration for {name}")
            limits[name] = (cal.range_min, cal.range_max)
        # Keep the follower alive: its destructor closes the bus
        return arm, limits
    except Exception:
        bus.disconnect(disable_torque=False)
        raise


def _diagnostics(bus):
    return {
        key: bus.sync_read(register, normalize=False, num_retry=1)
        for key, register in (
            ("speed", "Present_Speed"),
            ("current", "Present_Current"),
            ("load", "Present_Load"),
            ("voltage", "Present_Voltage"),
            ("temperature", "Present_Temperature"),
        )
    }


class MoveRejected(ValueError):
    """No motion command was issued."""


class Controller:
    def __init__(self, simulate: bool, log: Callable):
        self.simulated = simulate
        self.log = log
        self._worker = ThreadPoolExecutor(max_workers=1)
        self._arm = None
        self._lock = asyncio.Lock()
        self._poller = None
        self._task_id = None
        self.inspector_task_id = None
        self.last_grant_end = None
        self._revision = 0
        self._closing = False
        self._connected = simulate
        self._motion_revision = None
        self._transitions = 0
        self._engaged = False
        self._fault = None
        self._limits = {}
        self.motor_tuning = (
            {name: {"p": 16, "i": 0, "d": 32, "original_p": 16} for name in JOINTS} if simulate else {}
        )
        self._reset()

    @property
    def group_mode(self):
        return "simulation" if self.simulated else "team"

    @property
    def _bus(self):
        return self._arm.bus

    @property
    def transitioning(self):
        return self._transitions > 0

    @property
    def motion_active(self):
        return self._task_id is not None or self._motion_revision is not None

    @property
    def active_task_id(self):
        return self._task_id

    @property
    def team_task_id(self):
        return self._task_id if self._task_id != self.inspector_task_id else None

    @property
    def readings_stale(self):
        return not self.simulated and (
            self.last_read is None or time.monotonic() - self.last_read > MAX_READING_AGE
        )

    @property
    def gripper_pose(self):
        if self._connected and not self._fault and not self.transitioning and not self.readings_stale:
            return estimate_gripper_pose(self._joints)
        return None

    def _reset(self):
        self.moving_joints = []
        self.joint_test = None
        if not self.simulated:
            self.motor_tuning = {}
        self.gripper = GripperFeedback(self.simulated)
        self._contact_position = None
        self._shortfalls = {}
        self.motion_error = None
        self.last_read = None
        self._joints = {}
        for name, span in zip(JOINTS, (120, 105, 98, 103, 180, 100), strict=True):
            gripper = name == "gripper"
            lo, hi = 0 if gripper else -span, span
            # Use illustrative limits until the physical arm's calibration is available
            if self.simulated:
                self._limits[name] = (
                    (1200, 2800)
                    if gripper
                    else (round(2047.5 - span * 4095 / 360), round(2047.5 + span * 4095 / 360))
                )
            if name in self._limits:
                raw_min, raw_max = self._limits[name]
                if not gripper:
                    hi = math.floor((raw_max - raw_min) * 1800 / 4095) / 10
                    lo = -hi
            self._joints[name] = {
                "position": None,
                "target": None,
                "min": lo,
                "max": hi,
                "unit": "%" if gripper else "deg",
                "encoder": None,
                "speed": None,
                "current": None,
                "load": None,
                "temperature": None,
                "voltage": None,
                "torque": False,
                "fault": None,
            }
            if self.simulated and self._connected:
                raw = (raw_max + raw_min) // 2
                self._joints[name].update(
                    encoder=raw,
                    position=self._position(name, raw),
                    speed=0,
                    current=0,
                    load=0,
                    temperature=25,
                    voltage=12.0,
                )

    def _position(self, joint, raw):
        low, high = self._limits[joint]
        if joint == "gripper":
            if self._arm and self._arm.calibration[joint].drive_mode:
                raw = high + low - raw
            return round((raw - low) * 100 / (high - low), 2)
        return round((raw - (low + high) / 2) * 360 / 4095, 2)

    def _encoder(self, joint, value):
        low, high = self._limits[joint]
        if joint == "gripper":
            if self._arm and self._arm.calibration[joint].drive_mode:
                value = 100 - value
            return round(low + value * (high - low) / 100)
        return round((high + low) / 2 + value * 4095 / 360)

    def state(self) -> dict:
        mode = "manual" if self._engaged else "disconnected"
        if self._task_id:
            mode = "ai"
        if self._fault:
            mode = "fault"
        return {
            "connected": self._engaged,
            "simulated": self.simulated,
            "group_mode": self.group_mode,
            "engaged": self._engaged,
            "moving": self._motion_revision is not None,
            "mode": mode,
            "state_revision": self._revision,
            "fault": self._fault,
            "gripper_contact": {
                **self.gripper.status(),
                "contact_latched": self._contact_position is not None,
            },
            "joints": {name: info.copy() for name, info in self._joints.items()},
        }

    async def _io(self, function, *args, **kwargs):
        # Keep serial operations ordered even if a request is cancelled mid-read
        return await asyncio.get_running_loop().run_in_executor(
            self._worker, partial(function, *args, **kwargs)
        )

    async def _transition(self, operation):
        # A cancelled HTTP request must not leave a torque change or hold half-verified
        async def finish():
            try:
                async with self._lock:
                    return await operation
            finally:
                self._transitions -= 1

        self._transitions += 1
        task = asyncio.create_task(finish())
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            # The serial transaction still owns the lock until all read-backs complete
            await asyncio.shield(task)
            raise

    def _require_ready(self):
        if not self._connected:
            raise RuntimeError("connect the arm first")
        if self._fault:
            raise RuntimeError("clear the fault and reconnect the arm")
        if self._motion_revision is not None:
            raise RuntimeError("movement in progress")

    def _revoke(self, reason):
        if self._task_id:
            self.last_grant_end = {"task_id": self._task_id, "reason": reason}
        self.moving_joints = []
        self._revision += 1
        self._task_id = None

    def invalidate_previews(self):
        # A handoff invalidates even a group still checking its starting encoders
        self._revision += 1

    def grant(self) -> str:
        self._require_ready()
        if not self._engaged:
            raise RuntimeError("engage motors before authorizing motion")
        if self.transitioning:
            raise RuntimeError("motor state is changing")
        if self._task_id:
            raise RuntimeError("stop the active task before starting another")
        if self.readings_stale:
            raise RuntimeError("wait for fresh arm readings before authorizing motion")
        self._revision += 1
        self.motion_error = None
        self.last_grant_end = None
        self._task_id = "task_" + secrets.token_hex(16)
        self.log(
            "robot", "Motion authorized", "success", {"task_id": self._task_id, "group_mode": self.group_mode}
        )
        return self._task_id

    @contextmanager
    def inspector_grant(self, state_revision):
        self.check_revision(state_revision)
        task_id = self.grant()
        self.inspector_task_id = task_id
        try:
            yield task_id, self._revision
        finally:
            if self.inspector_task_id == task_id:
                self.inspector_task_id = None
            if self.active_task_id == task_id:
                self._revoke("Inspector move ended")

    async def _read_raw(self, register):
        return await self._io(self._bus.sync_read, register, normalize=False, num_retry=1)

    async def capture_pose(self):
        # Sample both sides of the exposure without holding the bus while waiting for the camera
        async with self._lock:
            revision = self._revision
            if self._motion_revision is not None:
                raise RuntimeError("Wait for the arm to stop before capturing a view.")
            if not self._connected or self._fault or self.transitioning:
                return revision, None
            started = time.monotonic()
            async with self._guard():
                await self._sample(diagnostics=True)
            self.check_revision(revision, "The arm moved during sampling. Request a new view.")
            if (
                self.transitioning
                or time.monotonic() - started > MAX_SAMPLE_GAP
                or any(joint["speed"] != 0 for joint in self._joints.values())
            ):
                return revision, None
            return revision, {
                "encoders": self.group_pose(),
                "landmarks": estimate_arm_landmarks_mm(self._joints),
            }

    async def _sample(self, diagnostics=False, moving_joints=()):
        if self.simulated:
            return
        readings = await self._io(_diagnostics, self._bus) if diagnostics else {}
        # A goal write can re-enable torque. Check for a tripped servo before each step
        torque = await self._read_raw("Torque_Enable")
        status = await self._read_raw("Status")
        raw = await self._read_raw("Present_Position")
        self.last_read = time.monotonic()
        errors = []
        for name, joint in self._joints.items():
            value = raw[name]
            joint["fault"] = None
            low, high = self._limits[name]
            # Check raw counts first. Normalization can hide an out-of-range gripper
            if not low <= value <= high:
                joint["fault"] = f"encoder {value} outside [{low}, {high}]"
            elif (
                self._engaged
                and name not in moving_joints
                and joint["target"] is not None
                and abs(self._encoder(name, joint["target"]) - value) > POSITION_TOLERANCE
            ):
                joint["fault"] = f"unexpected movement at {value} counts"
            joint["encoder"] = value
            joint["position"] = self._position(name, value)
            if readings:
                joint.update({key: values[name] for key, values in readings.items()})
                joint["voltage"] /= 10
            joint["torque"] = bool(torque[name])
            if status[name]:
                joint["fault"] = f"servo status {status[name]:#x}"
            elif self._engaged and torque[name] != 1:
                joint["fault"] = "torque lost"
            if joint["fault"]:
                errors.append(f"{name}: {joint['fault']}")
        if not self._engaged and any(torque.values()):
            errors.append("motors already powered. Support the arm and release motors before reconnecting")
        if errors:
            raise RuntimeError(", ".join(errors))

    async def _write(self, values):
        if self.simulated:
            for name, value in values.items():
                self._joints[name].update(encoder=value, position=self._position(name, value))
        else:
            await self._io(self._bus.sync_write, "Goal_Position", values, normalize=False)

    async def _verify_goals(self, commands):
        # LeRobot sync writes have no acknowledgements. Read back without resending
        received = await self._read_raw("Goal_Position")
        for name, goal in commands.items():
            if received.get(name) != goal:
                raise RuntimeError(f"{name} goal read back as {received.get(name)} counts, expected {goal}")

    async def _set_hold(self, measured):
        if not self.simulated:
            await self._write(measured)
            goals = await self._read_raw("Goal_Position")
            if any(goals[name] != position for name, position in measured.items()):
                raise RuntimeError("hold targets unconfirmed")
        for name, value in measured.items():
            position = self._position(name, value)
            self._joints[name].update(encoder=value, target=position, position=position)

    async def _hold(self) -> bool:
        if not self._engaged:
            return False
        if self.simulated:
            measured = {name: joint["encoder"] for name, joint in self._joints.items()}
        else:
            raw = await self._io(self._bus.sync_read, "Present_Position", normalize=False)
            torque = await self._io(self._bus.sync_read, "Torque_Enable", normalize=False)
            measured = {
                name: value
                for name, value in raw.items()
                if torque[name] == 1 and self._limits[name][0] <= value <= self._limits[name][1]
            }
        if measured:
            await self._set_hold(measured)
        if len(measured) != len(JOINTS):
            raise RuntimeError("could not confirm a hold on every motor")
        if self.simulated:
            return True
        # Goal_Position confirms receipt only. Verify the whole arm settled without another write
        last_check = time.monotonic()
        deadline = last_check + TRACKING_TIMEOUT
        settled = None
        while True:
            await self._sample(diagnostics=True)
            now = time.monotonic()
            if now > deadline or now - last_check > MAX_SAMPLE_GAP:
                return False
            last_check = now
            if any(info["speed"] != 0 for info in self._joints.values()):
                settled = None
            else:
                settled = _stable_sample(settled, self.group_pose(), now)
                if now - settled[1] >= SETTLE_SECONDS:
                    return True
            await asyncio.sleep(STEP_SECONDS)

    @asynccontextmanager
    async def _guard(self, hold_on_fault=True, joint=None, task_id=None):
        try:
            yield
        except Exception as exc:
            task_id = task_id or self._task_id
            self._fault = str(exc) or "motor communication failed"
            self._revoke(self._fault)
            details = {"joint": joint, "last_reading": self._joints[joint].copy()} if joint else {}
            if task_id:
                details["task_id"] = task_id
            if hold_on_fault:
                # A fault can start a hold outside the usual stop transition.
                self._transitions += 1
                try:
                    if self._engaged and not await self._hold():
                        raise RuntimeError("hold unconfirmed")
                    if joint and self._engaged:
                        details["encoder_after_hold"] = self._joints[joint]["encoder"]
                except (RuntimeError, OSError, ValueError, KeyError):
                    self._fault += " — hold unconfirmed"
                    if task_id:
                        self.last_grant_end["reason"] = self._fault
                finally:
                    self._transitions -= 1
            self.log("robot", "Motor fault", "error", {"error": self._fault, **details})
            raise RuntimeError(self._fault) from exc

    async def _poll(self):
        while self._connected:
            await asyncio.sleep(0.25)
            async with self._lock:
                if not self._connected or self._motion_revision is not None:
                    continue
                try:
                    if self._fault:
                        # Keep diagnostics live without retrying the hold or clearing the original fault
                        await self._sample(diagnostics=True)
                    else:
                        async with self._guard():
                            await self._sample(diagnostics=True)
                except (RuntimeError, OSError, ValueError):
                    continue

    async def connect(self, port: str, robot_id: str):
        await self._transition(self._connect(port, robot_id))

    async def _connect(self, port, robot_id):
        if self._closing:
            raise RuntimeError("arm controller is shutting down")
        if self._connected and (not self.simulated or self._engaged or self._fault):
            raise RuntimeError("disconnect the arm before connecting again")
        if not self.simulated:
            try:
                self._arm, self._limits = await self._io(_open_bus, port, robot_id)
            except (ValueError, OSError, RuntimeError) as exc:
                raise RuntimeError(f"could not open the arm: {exc}") from exc
        self._connected = True
        self._revision += 1
        self._fault = None
        self._reset()
        if not self.simulated:
            self._poller = asyncio.create_task(self._poll())
        async with self._guard():
            await self._sample(diagnostics=True)
        details = {"simulated": self.simulated}
        if not self.simulated:
            # Inspect the existing tuning once, without changing motor settings or enabling torque
            try:
                details["servo_settings"] = await self._read_settings(port, robot_id)
            except (KeyError, RuntimeError, OSError, ValueError) as exc:
                details["servo_settings_error"] = str(exc)
        self.log("robot", "Connected", "success", details)

    async def _read_settings(self, port, robot_id):
        registers = {
            name: await self._read_raw(name)
            for name in (
                "P_Coefficient",
                "I_Coefficient",
                "D_Coefficient",
                "CW_Dead_Zone",
                "CCW_Dead_Zone",
                *PROTECTIONS,
            )
        }
        calibration = {
            name: [cal.id, *self._limits[name], cal.drive_mode, getattr(cal, "homing_offset", None)]
            for name, cal in self._arm.calibration.items()
        }
        self.gripper.configure([port, robot_id, *calibration["gripper"][1:]], registers)
        self._motor_profile = motor_profile(robot_id, calibration)
        self._original_p = load_motor_gains(self._motor_profile)
        if any(values.keys() != self._joints.keys() for values in registers.values()):
            raise ValueError("incomplete servo settings")
        self.motor_tuning = {
            name: {
                "p": p,
                "i": registers["I_Coefficient"][name],
                "d": registers["D_Coefficient"][name],
                "original_p": self._original_p.get(name, p),
            }
            for name, p in registers["P_Coefficient"].items()
        }
        return registers

    async def engage(self):
        self._require_ready()
        if self.transitioning or self._engaged:
            raise RuntimeError("motors already engaged or changing state")
        self._revision += 1
        await self._transition(self._engage(self._revision))

    async def _engage(self, revision):
        self._require_ready()
        async with self._guard():
            await self._sample(diagnostics=True)
            self.check_revision(revision, "engagement interrupted")
            start = {name: joint["encoder"] for name, joint in self._joints.items()}
            self._engaged = True
            await self._write(start)
            if self.simulated:
                for joint in self._joints.values():
                    joint["torque"] = True
            else:
                goals = await self._read_raw("Goal_Position")
                if start != goals or revision != self._revision:
                    raise RuntimeError("could not verify starting positions")
                await self._io(self._bus.enable_torque)
            await self._sample(diagnostics=True)
            for name, joint in self._joints.items():
                if abs(joint["encoder"] - start[name]) > POSITION_TOLERANCE:
                    raise RuntimeError(f"{name} moved during engagement")
                joint["target"] = self._position(name, start[name])
        self.log("robot", "Motors engaged", "success", {})

    async def release(self):
        self._revoke("Motor release requested")
        await self._transition(self._release())

    async def _release(self):
        if not self._connected:
            raise RuntimeError("arm disconnected")
        async with self._guard(hold_on_fault=False):
            if not self.simulated:
                await self._io(self._bus.disable_torque, num_retry=2)
                torque = await self._read_raw("Torque_Enable")
                if any(torque.get(name) != 0 for name in JOINTS):
                    raise RuntimeError("could not confirm release of every motor")
            self._engaged = False
            self._motion_revision = None
            for joint in self._joints.values():
                joint.update(torque=False, target=None)
        self.log("robot", "Motors released", "success", {})

    async def motor_settings(self, port, robot_id, state_revision, change=None):
        if (
            self._engaged
            or self._fault
            or self.transitioning
            or self.motion_active
            or self._closing
            or self._arm
        ):
            raise RuntimeError("Disconnect the arm before tuning motors.")
        self.check_revision(state_revision)
        return await self._transition(self._motor_settings(port, robot_id, state_revision, change))

    async def _motor_settings(self, port, robot_id, revision, change):
        # Use a short, torque-off bus session. Never start the movement controller or poller.
        if not self.simulated:
            self._arm, self._limits = await self._io(_open_bus, port, robot_id)
        try:
            if not self.simulated:
                self._reset()
                await self._sample()
                await self._read_settings(port, robot_id)
            if change is not None:
                joint = change["joint"]
                if not isinstance(joint, str) or joint not in JOINTS:
                    raise ValueError("select a valid joint")
                if change["previous_p"] != self.motor_tuning[joint]["p"]:
                    raise ValueError("P changed. Read the gains again before editing.")
                await self._tune_motor(joint, change["p"], revision)
            return self.motor_tuning.copy()
        finally:
            if self._arm:
                await self._io(self._bus.disconnect, disable_torque=False)
                self._arm = None
                self._reset()

    async def _tune_motor(self, joint, p, state_revision):
        self.check_revision(state_revision)
        gain = self.motor_tuning.get(joint)
        if not gain or not 1 <= gain["original_p"] <= 254:
            raise RuntimeError("motor settings unavailable, check the connection and reconnect")
        if type(p) is not int or not (1 <= p <= 32 or p == gain["original_p"]):
            raise ValueError("choose a whole P value from 1 to 32 or restore the original")
        if gain["p"] == p:
            return
        previous = gain["p"]
        if not self.simulated:
            await self._write_gain(joint, previous, p, state_revision)
        self._revision += 1
        self.motor_tuning[joint] = {**gain, "p": p}
        self.log("robot", "Motor tuned", "success", {"joint": joint, "previous_p": previous, "p": p})

    def _invalidate_servo_settings(self, joint):
        self.motor_tuning.pop(joint, None)
        if joint == "gripper":
            self.gripper = GripperFeedback(False)

    async def _write_gain(self, joint, previous, p, revision):
        if joint not in self._original_p:
            originals = {**self._original_p, joint: previous}
            try:
                save_motor_gains(self._motor_profile, originals)
            except OSError as exc:
                raise RuntimeError("could not save original P, check local/.config permissions") from exc
            self._original_p = originals
        # Unlock this servo's EEPROM. LeRobot's context manager would re-enable torque.
        await self._sample()
        await self._io(self._bus.disable_torque, joint)
        self.check_revision(revision, "motor tuning interrupted")
        await self._io(self._bus.write, "P_Coefficient", joint, p, normalize=False)
        actual = (await self._read_raw("P_Coefficient"))[joint]
        await self._sample()
        if actual != p:
            raise RuntimeError(f"{joint} P read back as {actual}, expected {p}. Reconnect to verify.")

    async def stop(self, reason: str) -> HoldResult:
        # Invalidate the next step immediately, without waiting for the movement to finish
        task_id = self._task_id
        self._revoke(reason)
        return await self._transition(self._stop(reason, task_id))

    async def _stop(self, reason, task_id=None):
        async with self._guard(hold_on_fault=False, task_id=task_id):
            settled = await self._hold()
        self._motion_revision = None
        if self._engaged and not settled and not self._fault:
            self._fault = "Hold unconfirmed. Motor readings did not settle in time."
        # Capture this hold under the lock. Later readings cannot verify an earlier stop
        stale = self.readings_stale if self.simulated or self.last_read is not None else None
        hold = HoldResult(
            verified=settled and self._engaged and stale is False and self._fault is None,
            simulated=self.simulated,
            state_revision=self._revision,
            readings_stale=stale,
            moving=self._engaged and not settled,
            engaged=self._engaged,
            fault=self._fault,
        )
        details = {"reason": reason, "hold": hold}
        if task_id:
            details["task_id"] = task_id
        failed = self._fault or (self._engaged and not hold["verified"])
        self.log("robot", "Stopped", "error" if failed else "success", details)
        return hold

    async def disconnect(self, *, release=False):
        await self._transition(self._close_bus(shutdown=False, release=release))

    async def _close_bus(self, shutdown, release=False, task_id=None):
        if release:
            await self._release()
        powered = any(joint["torque"] for joint in self._joints.values())
        if not shutdown:
            if self._engaged or powered:
                raise RuntimeError("support the arm and release motors before disconnecting")
            self._revoke("Arm disconnected")
        if self._poller:
            self._poller.cancel()
            self._poller = None
        if self._engaged:
            try:
                await self._stop("Server shutdown", task_id)
            except RuntimeError as exc:
                logger.warning("Hold unconfirmed during shutdown. Attempting motor release. %s", exc)
            try:
                await self._release()
            except RuntimeError as exc:
                logger.error("Motor release unconfirmed. Motors may still be powered. %s", exc)
        elif powered:
            logger.warning("The arm was already powered when observed. Motors may still be powered.")
        if self._arm:
            await self._io(self._bus.disconnect, disable_torque=False)
            self._arm = None
        self._connected = self._engaged = False
        self._fault = None
        self._reset()
        self.log("robot", "Disconnected", "success", {})

    async def close(self):
        # Interrupt travel immediately, then hold, release and disconnect under the same lock
        self._closing = True
        task_id = self._task_id
        self._revoke("Server shutdown")
        try:
            await self._transition(self._close_bus(shutdown=True, task_id=task_id))
        finally:
            self._worker.shutdown(wait=False)

    def check_revision(
        self,
        state_revision,
        message="stale state revision, read the current robot state",
        *,
        before_motion=False,
    ):
        if type(state_revision) is not int or state_revision != self._revision:
            if before_motion and self.team_task_id:
                raise ValueError(f"No movement commanded. {message.capitalize()}.")
            raise RuntimeError(message)

    @asynccontextmanager
    async def _motion(self, state_revision, task_id):
        if self.transitioning:
            raise RuntimeError("motor state is changing")
        self._require_ready()
        if not self._engaged:
            raise RuntimeError("engage motors before moving")
        if self._task_id != task_id:
            raise RuntimeError("take manual control or provide an active motion authorization")
        self.check_revision(state_revision)
        self._revision += 1
        revision = self._revision
        self._motion_revision = revision
        try:
            yield revision
        except RuntimeError as exc:
            if task_id and self._task_id == task_id:
                self.motion_error = str(exc)
                await self.stop(self.motion_error)
            raise
        except asyncio.CancelledError:
            # Stop, release or shutdown may already own the transition for this interrupted move
            if self._motion_revision == revision and (self._revision == revision or not self.transitioning):
                await self.stop("movement request cancelled")
            raise
        finally:
            if self._motion_revision == revision:
                self._motion_revision = None
                self.moving_joints = []
                # Any state observed during travel is stale once motion ends
                self._revision += 1

    def _target_info(self, joint, target, contact_mode="avoid"):
        if (
            joint not in JOINTS
            or type(target) not in (int, float)
            or (type(target) is float and not math.isfinite(target))
        ):
            raise ValueError("select a joint and a finite numeric target")
        if contact_mode not in ("avoid", "detect") or (contact_mode == "detect" and joint != "gripper"):
            raise ValueError("Contact detection is only available for gripper closure.")
        return self._joints[joint]

    async def preview_joint_move(
        self,
        joint: str,
        target: float,
        state_revision: int,
        compare=None,
        compare_landmark=None,
        contact_mode="avoid",
    ):
        info = self._target_info(joint, target, contact_mode)
        self._require_ready()
        self.check_revision(state_revision)
        if compare_landmark is not None and not compare:
            raise ValueError("Provide plans in compare when using compare_landmark.")
        result = self._preview(joint, target, info, contact_mode)
        result["start_encoders"] = self.group_pose()
        result["comparisons"] = [self._project_plan(plan, compare_landmark) for plan in compare or ()]
        # Keep mesh queries off both the event loop and the serial worker used for stopping
        start = {name: info["position"] for name, info in self._joints.items()}
        await asyncio.to_thread(add_plan_gaps, start, [[result], *result["comparisons"]])
        self.check_revision(state_revision)
        return result

    def _step_counts(self, joint):
        rate = 20 if joint == "gripper" else 15
        low, high = self._limits[joint]
        info = self._joints[joint]
        return max(1, int((high - low) * rate * STEP_SECONDS / (info["max"] - info["min"])))

    def group_pose(self):
        return {name: info["encoder"] for name, info in self._joints.items()}

    def _validate_start_encoders(self, start_encoders):
        if (
            not isinstance(start_encoders, dict)
            or start_encoders.keys() != self._joints.keys()
            or any(type(value) is not int or not 0 <= value <= 4095 for value in start_encoders.values())
        ):
            raise ValueError(
                "No movement commanded. Provide all six start_encoders from the reviewed preview."
            )

    def _pose_issue(self, start_encoders, joint=None, goal=None):
        for name, info in self._joints.items():
            if info["speed"] != 0 or abs(info["encoder"] - start_encoders[name]) > START_TOLERANCE:
                return f"No movement commanded. {name} moved since planning. Review a fresh plan."
        if joint:
            # Even within the start tolerance, drift can reverse a small reviewed move
            remaining = goal - self._joints[joint]["encoder"]
            if remaining and remaining * (goal - start_encoders[joint]) <= 0:
                return f"No movement commanded. {joint} direction changed. Review a fresh plan."

    def check_group_pose(self, start_encoders):
        if issue := self._pose_issue(start_encoders):
            raise ValueError(issue)

    def group_travel(self, joint, target):
        info = self._target_info(joint, target)
        if not info["min"] <= target <= info["max"]:
            raise ValueError(f"No movement commanded. {joint} target outside calibrated limits.")
        start = info["encoder"]
        goal = self._encoder(joint, target)
        if goal == start:
            raise ValueError(f"No movement commanded. {joint} already at that position.")
        if not self.simulated:
            if joint == "gripper":
                raise ValueError("Hardware groups must hold the empty gripper. Use a separate command.")
            if abs(goal - start) <= START_TOLERANCE:
                raise ValueError(
                    f"No movement commanded. {joint} travel is too small to verify from the preview."
                )
            travel = abs(target - info["position"])
            if travel > MAX_GROUP_DEGREES and not math.isclose(
                travel, MAX_GROUP_DEGREES, rel_tol=0, abs_tol=1e-12
            ):
                raise ValueError(f"No movement commanded. Limit {joint} travel to {MAX_GROUP_DEGREES}°.")
            issue = self._tracking_issue(joint, start, goal, _goal_tolerance(abs(goal - start)))
            if issue:
                raise ValueError(f"No movement commanded. {issue}")
        return goal - start

    def _group_step(self, joint):
        step = self._step_counts(joint)
        return step if self.simulated else max(1, step // 2)

    def _group_path(self, targets, state_revision):
        self._require_ready()
        self.check_revision(state_revision)
        if self.transitioning or self.readings_stale:
            raise RuntimeError("Wait for fresh readings and a stationary arm.")
        if not isinstance(targets, dict) or not 2 <= len(targets) <= len(JOINTS):
            raise ValueError("Provide absolute targets for at least two joints.")
        if self._contact_position is not None and (not self.simulated or "gripper" in targets):
            raise ValueError("No movement commanded. Release the object before using this group.")
        distances = {name: self.group_travel(name, target) for name, target in targets.items()}
        ticks = max(math.ceil(abs(travel) / self._group_step(name)) for name, travel in distances.items())
        # Truncation keeps every endpoint on the same final tick, even for a one-count move
        return [
            {
                name: self._joints[name]["encoder"] + math.trunc(travel * tick / ticks)
                for name, travel in distances.items()
            }
            for tick in range(1, ticks + 1)
        ]

    async def preview_joint_group(self, targets, state_revision):
        path = self._group_path(targets, state_revision)
        start = self.state()["joints"]
        encoders = self.group_pose()
        poses = [
            {**start, **{name: {"position": self._position(name, raw)} for name, raw in step.items()}}
            for step in path
        ]
        # Keep projection off the serial worker so it cannot delay a hold
        links, tips = await asyncio.to_thread(group_displacements_mm, start, poses)
        samples = [{name: info["position"] for name, info in pose.items()} for pose in [start, *poses]]
        gaps = await asyncio.to_thread(model_link_gaps, samples)
        self.check_revision(state_revision)
        position, orientation = estimate_gripper_pose(poses[-1])
        landmarks = estimate_arm_landmarks_mm(poses[-1])
        return {
            "targets": targets,
            "tip_displacements_mm": _tip_deltas(estimate_arm_landmarks_mm(start), landmarks),
            "state_revision": state_revision,
            "simulated": self.simulated,
            "start_encoders": encoders,
            "precision": {
                name: self._precision(name, encoders[name], goal, exact=self.simulated)
                for name, goal in path[-1].items()
            },
            "simultaneous": True,
            "duration_seconds": round(len(path) * STEP_SECONDS, 2),
            "max_link_displacement_mm": links,
            "max_tip_displacement_mm": tips,
            "model_link_gaps": gaps,
            "excluded_hinges": list(targets),
            "scene_geometry": "unknown",
            "collision_checked": False,
            "predicted_arm_landmarks_mm": landmarks,
            "predicted_gripper_position_mm": position,
            "predicted_gripper_orientation": orientation,
        }

    async def _sample_group(self, limits, moving=()):
        await self._sample(diagnostics=True, moving_joints=moving)
        for name, info in self._joints.items():
            if not effort_within_limits(info, limits[name]):
                raise RuntimeError(
                    f"{name} effort limit reached (load {info['load']}, current {info['current']})"
                )

    async def _prepare_group(self, revision, start_encoders):
        # Idle polling can update the measured pose without changing the revision
        async with self._lock:
            self._require_ready()
            self.check_revision(revision, before_motion=True)
            if self.transitioning or self.readings_stale or not self._engaged:
                raise RuntimeError("Check engagement and fresh readings before a hardware move.")
            async with self._guard():
                started = time.monotonic()
                registers = {register: await self._read_raw(register) for register in PROTECTIONS}
                limits = {
                    name: {key: values.get(name, 0) for key, values in registers.items()} for name in JOINTS
                }
                await self._sample_group(limits)
                if time.monotonic() - started > MAX_SAMPLE_GAP:
                    raise RuntimeError("Stale joint group readings.")
            self.check_revision(revision, before_motion=True)
            self.check_group_pose(start_encoders)
            return limits

    def _check_group_tracking(self, start, command, goals, tolerances, next_step):
        # Pause the shared clock if even one joint needs time to catch up
        waiting = None
        for name, info in self._joints.items():
            position = info["encoder"]
            initial = start[name]["encoder"]
            if self.simulated or name not in command:
                limit = 0 if self.simulated else POSITION_TOLERANCE
                expected = command.get(name, initial)
                if abs(position - expected) > limit:
                    issue = "tracking error" if name in command else "unexpected movement"
                    raise RuntimeError(f"{name} {issue} at {position} counts, expected {expected}")
                if next_step is None and info["speed"]:
                    waiting = name, "settling", f"speed {info['speed']} raw, expected 0"
                continue
            goal = goals[name]
            direction = 1 if goal > initial else -1
            travel = (position - initial) * direction
            tolerance = tolerances[name]
            lead = POSITION_TOLERANCE + self._group_step(name)
            if (
                travel < -tolerance
                or (position - goal) * direction > tolerance
                or abs(command[name] - position) > lead
            ):
                raise RuntimeError(f"{name} tracking error at {position} counts, commanded {command[name]}")
            if next_step is not None:
                # A short axis gets at most one third of its travel ahead, or one tick for rounding
                step = abs(next_step[name] - command[name])
                limit = min(lead, max(step, abs(goal - initial) // 3))
                gap = abs(next_step[name] - position)
                if gap > limit:
                    waiting = name, "next step", f"next {next_step[name]}, gap {gap} exceeds {limit} counts"
            elif travel <= 0:
                waiting = name, "final travel", f"directional travel {travel} counts, expected positive"
            elif abs(goal - position) > tolerance:
                waiting = name, "final position", f"error {abs(goal - position)} exceeds {tolerance} counts"
            elif info["speed"]:
                waiting = name, "settling", f"speed {info['speed']} raw, expected 0"
        return waiting

    async def move_joint_group(self, targets, state_revision, task_id, *, start_encoders=None):
        if not task_id or task_id != self.active_task_id:
            raise RuntimeError("Provide an active motion authorization.")
        try:
            limits = None
            if not self.simulated:
                self._validate_start_encoders(start_encoders)
                limits = await self._prepare_group(state_revision, start_encoders)
            path = self._group_path(targets, state_revision)
        except ValueError as exc:
            raise MoveRejected(str(exc)) from exc
        start = self.state()["joints"]
        goals = path[-1]
        command = {name: start[name]["encoder"] for name in targets}
        tolerances = {
            name: 0 if self.simulated else _goal_tolerance(abs(goal - command[name]))
            for name, goal in goals.items()
        }
        async with self._motion(state_revision, task_id) as revision:
            self.moving_joints = list(targets)
            for name, target in targets.items():
                self._joints[name]["target"] = target
            last_check = time.monotonic()
            deadline = last_check + len(path) * STEP_SECONDS * 2 + 2
            tick = 0
            stalled = settled = None
            while True:
                async with self._lock:
                    if revision != self._revision:
                        ended = self.last_grant_end
                        reason = ended["reason"] if ended and ended["task_id"] == task_id else "state changed"
                        raise RuntimeError(f"Group movement interrupted: {reason}")
                    async with self._guard():
                        if tick and limits is not None:
                            await self._sample_group(limits, targets)
                            if revision != self._revision:
                                continue
                        now = time.monotonic()
                        if now > deadline:
                            raise RuntimeError("Joint group timed out.")
                        if now - last_check > (MAX_READING_AGE if self.simulated else MAX_SAMPLE_GAP):
                            raise RuntimeError("Stale joint group readings.")
                        last_check = now
                        next_step = path[tick] if tick < len(path) else None
                        waiting = self._check_group_tracking(start, command, goals, tolerances, next_step)
                        if waiting:
                            settled = None
                            if stalled is None:
                                stalled = now
                            elif now - stalled >= TRACKING_TIMEOUT:
                                axis, phase, reason = waiting
                                initial = start[axis]["encoder"]
                                measured = self._joints[axis]["encoder"]
                                raise RuntimeError(
                                    f"Group paused for {now - stalled:.2f}s. Last wait on {axis} during {phase} "
                                    f"({reason}, start {initial}, measured {measured}, "
                                    f"command {command.get(axis, initial)}, goal {goals.get(axis, initial)} counts)"
                                )
                        elif next_step is None:
                            stalled = None
                            settled = _stable_sample(settled, self.group_pose(), now)
                            if now - settled[1] >= SETTLE_SECONDS:
                                break
                        else:
                            stalled = None
                            command = next_step
                            await self._write(command)
                            if not self.simulated:
                                await self._verify_goals(command)
                            tick += 1
                await asyncio.sleep(STEP_SECONDS)
        results = {}
        for name, target in targets.items():
            self._clear_shortfall(name, start[name]["encoder"], goals[name])
            info = self._joints[name]
            results[name] = {
                "joint": name,
                "target": target,
                "unit": info["unit"],
                "outcome": "target_reached",
                "target_reached": True,
                "start_position": start[name]["position"],
                "start_encoder": start[name]["encoder"],
                "target_encoder": goals[name],
                "position": info["position"],
                "encoder": info["encoder"],
                "error_counts": abs(info["encoder"] - goals[name]),
                "tolerance_counts": tolerances[name],
            }
        return {"results": results, "state_revision": self._revision, "simulated": self.simulated}

    def _project_plan(self, steps, landmark):
        # Replace entries in a shallow copy so alternatives never affect the next plan or live pose
        joints = self._joints.copy()
        previous = estimate_arm_landmarks_mm(joints) if landmark else None
        projections = []
        for step in steps:
            joint, target = step["joint"], step["target"]
            info = self._target_info(joint, target)
            shortfall = step.get("shortfall_counts", 0)
            point = dict(step)
            projections.append(point)
            if not info["min"] <= target <= info["max"]:
                point["issue"] = "Outside calibrated limits"
                break
            start, goal = joints[joint]["encoder"], self._encoder(joint, target)
            distance = abs(goal - start)
            tolerance = _goal_tolerance(distance) if distance else 0
            point.update(travel_counts=distance, tolerance_counts=tolerance)
            issue = self._tracking_issue(joint, start, goal, tolerance)
            if not distance or shortfall >= distance:
                issue = "No projected travel"
            elif shortfall > tolerance:
                issue = "Assumed shortfall exceeds tolerance"
            if issue:
                point["issue"] = issue
                break
            encoder = goal - shortfall if goal > start else goal + shortfall
            position = self._position(joint, encoder)
            point["max_link_displacement_mm"] = max_link_displacement_mm(joints, joint, position)
            joints[joint] = {"encoder": encoder, "position": position}
            pose = estimate_gripper_pose(joints)
            if pose is None:
                raise RuntimeError("gripper pose prediction unavailable")
            xyz, orientation = pose
            point.update(predicted_position=position, gripper_orientation=orientation)
            if landmark:
                projected = estimate_arm_landmarks_mm(joints)
                if previous is None or projected is None:
                    raise RuntimeError("arm landmark prediction unavailable")
                if landmark == "both_tips":
                    point["tip_displacements_mm"] = _tip_deltas(previous, projected)
                else:
                    point["landmark_displacement_mm"] = _delta_mm(previous[landmark], projected[landmark])
                previous = projected
            else:
                point["gripper_position_mm"] = xyz
        return projections

    def _clear_shortfall(self, joint, start, goal):
        if goal != start:
            self._shortfalls.pop((joint, goal > start), None)

    def _tracking_issue(self, joint, start, goal, tolerance):
        previous = self._shortfalls.get((joint, goal > start))
        if not previous or start == goal:
            return None
        origin, error = previous
        if abs(origin - start) > POSITION_TOLERANCE or error <= tolerance:
            return None
        return (
            f"{joint} previously stopped {error} counts short in this direction "
            f"from a similar position. This target allows only {tolerance} counts. "
            "Choose a different plan within the owner's request. Do not compensate by overshooting."
        )

    def _single_move_issue(self, joint, target, goal, detect, tolerance):
        info = self._joints[joint]
        if joint == "gripper":
            if self._contact_position is not None and target < max(info["position"], self._contact_position):
                return "Contact detected. Open the gripper before closing again."
            if detect and (issue := self.gripper.close_issue(info["position"], target)):
                return issue
        # Calibration and joint tests have their own travel checks
        if tolerance is None:
            return None
        if goal == info["encoder"]:
            return (
                f"{joint} target {target} {info['unit']} rounds to the current position "
                f"({info['position']} {info['unit']}, {info['encoder']} counts)."
            )
        return self._tracking_issue(joint, info["encoder"], goal, tolerance)

    def _precision(self, joint, start, goal, *, exact=False):
        distance = abs(goal - start)
        if exact or not distance:
            return {"travel_counts": distance, "tolerance_counts": 0, "motion_warning": None}
        tolerance = _goal_tolerance(distance)
        warning = None
        if distance <= POSITION_TOLERANCE or (joint != "gripper" and tolerance < POSITION_TOLERANCE):
            minimum = max(1, distance - tolerance)
            travel = "1 count" if minimum == 1 else f"{minimum} counts"
            warning = (
                f"This {distance}-count step needs at least {travel} of travel to settle within "
                f"{tolerance} counts of the target, tighter than the {POSITION_TOLERANCE}-count hold tolerance. "
                f"Margin = {tolerance} minus the largest of recent comparable errors. "
                "Compare other in-scope previews. Skip this step if the margin is negative."
            )
            if distance <= POSITION_TOLERANCE:
                warning += " Movement may be too small to verify."
        return {"travel_counts": distance, "tolerance_counts": tolerance, "motion_warning": warning}

    def _preview(self, joint, target, info, contact_mode):
        pose = self.gripper_pose
        if pose is None:
            raise RuntimeError("fresh arm readings unavailable, check the connection and read state again")
        current, orientation = pose
        within_limits = info["min"] <= target <= info["max"]
        predicted = predicted_orientation = delta = landmarks = position = None
        approach_change = jaw_change = None
        precision = {"travel_counts": None, "tolerance_counts": None, "motion_warning": None}
        displacement = {}
        issue = "Target outside calibrated limits."
        if within_limits:
            goal = self._encoder(joint, target)
            precision = self._precision(joint, info["encoder"], goal)
            issue = self._single_move_issue(
                joint, target, goal, contact_mode == "detect", precision["tolerance_counts"]
            )
            if issue:
                precision["motion_warning"] = None
            distance = precision["travel_counts"]
            position = self._position(joint, goal)
            if distance:
                displacement = max_link_displacement_mm(self._joints, joint, position)
            projected = {**self._joints, joint: {"position": position}}
            landmarks = estimate_arm_landmarks_mm(projected)
            if distance and joint != "gripper":
                pose = estimate_gripper_pose(projected)
                if pose is None:
                    raise RuntimeError("gripper pose prediction unavailable")
            predicted, predicted_orientation = pose
            delta = {axis: round(predicted[axis] - current[axis], 2) for axis in current}
            approach_change = angular_change(orientation["approach"], predicted_orientation["approach"])
            jaw_change = angular_change(orientation["jaw_opening"], predicted_orientation["jaw_opening"])
        return {
            "joint": joint,
            "target": target,
            "unit": info["unit"],
            "position": info["position"],
            "state_revision": self._revision,
            "simulated": self.simulated,
            "contact_mode": contact_mode,
            "within_joint_limits": within_limits,
            "rejection_reason": issue,
            **precision,
            "tip_displacements_mm": (
                _tip_deltas(estimate_arm_landmarks_mm(self._joints), landmarks) if landmarks else None
            ),
            "predicted_position": position,
            "predicted_gripper_displacement_mm": delta,
            "max_link_displacement_mm": displacement,
            "model_link_gaps": None,
            "model_sweep": None,
            "excluded_hinges": [joint] if displacement else [],
            "scene_geometry": "unknown",
            "collision_checked": False,
            "gripper_position_mm": current,
            "gripper_orientation": orientation,
            "predicted_arm_landmarks_mm": landmarks,
            "predicted_gripper_position_mm": predicted,
            "predicted_gripper_orientation": predicted_orientation,
            "predicted_approach_change_deg": approach_change,
            "predicted_jaw_opening_change_deg": jaw_change,
        }

    async def calibrate_gripper(self, state_revision):
        async with self._motion(state_revision, None) as revision:
            if self.simulated:
                raise ValueError("The simulated gripper already has a virtual reference.")
            if self.readings_stale:
                raise ValueError("Wait for fresh arm readings.")
            feedback = self.gripper
            if feedback.identity is None:
                raise ValueError(feedback.status()["reason"])
            await self._prepare_contact(revision)
            await self._sample_held_pose(revision)
            reference = {}
            jaw = self._joints["gripper"]
            open_encoder = self._encoder("gripper", 90)
            try:
                for n in (1, 2):
                    # Avoid a tiny correction inside the servo's settling tolerance
                    if abs(jaw["encoder"] - open_encoder) > POSITION_TOLERANCE:
                        feedback.calibration = f"Opening · Pass {n} of 2"
                        await self._calibration_move(revision, 90)
                    feedback.calibration = f"Closing · Pass {n} of 2"
                    close = await self._calibration_move(revision, 10)
                    reference = feedback.include_close(reference, close)
                # Finish inside the common range even if the two openings settled differently
                feedback.calibration = "Reopening"
                await self._calibration_move(revision, 85)
                self.check_revision(revision, "movement interrupted")
                if not reference["low"] < jaw["position"] <= reference["high"]:
                    raise ValueError("Final opening outside the reference range. Calibration not saved.")
                feedback.save(reference)
            finally:
                feedback.calibration = None

    async def _calibration_move(self, revision, target):
        feedback = self.gripper
        run = GripperRun(target, feedback, "calibrate")
        outcome = "interrupted"
        try:
            await self._travel("gripper", target, revision, run=run)
            outcome = "target_reached"
        finally:
            if run.data["samples"]:
                feedback.record(run, outcome)
        return run.data

    async def move(
        self,
        joint: str,
        target: float,
        state_revision: int,
        task_id: str | None = None,
        contact_mode="avoid",
        *,
        start_encoders=None,
    ):
        info = self._target_info(joint, target, contact_mode)
        if not info["min"] <= target <= info["max"]:
            raise ValueError(
                f"No movement commanded. {joint} target {target} outside calibrated limits "
                f"({info['min']} to {info['max']} {info['unit']})."
            )
        detect = contact_mode == "detect"
        if not self.simulated:
            self._validate_start_encoders(start_encoders)
        request = {"joint": joint, "target": target, "unit": info["unit"]}
        movement = {"simulated": self.simulated, "commanded": False}
        try:
            async with self._motion(state_revision, task_id) as revision:
                run = GripperRun(target, self.gripper, contact_mode) if joint == "gripper" else None
                outcome = "interrupted"
                try:
                    if detect:
                        await self._prepare_contact(revision, target)
                    await self._travel(joint, target, revision, movement, run, start_encoders)
                    if "contact" in movement:
                        await self._verify_contact_hold(revision, movement, run)
                    outcome = "contact_detected" if "contact" in movement else "target_reached"
                finally:
                    if run and movement["commanded"]:
                        self.gripper.record(run, outcome)
                        if self.simulated:
                            info.update(current=0, load=0)
        except (RuntimeError, ValueError, asyncio.CancelledError) as exc:
            if task_id is None:
                outcome = "cancelled" if isinstance(exc, asyncio.CancelledError) else "error"
                self.log(
                    "manual",
                    "Move joint",
                    outcome,
                    {**request, **movement, "state_revision": self._revision, "error": str(exc) or outcome},
                )
            raise
        result = {
            **request,
            "outcome": outcome,
            "target_reached": outcome == "target_reached",
            "contact": movement.get("contact"),
            "position": movement["position"],
            "start_position": movement["start_position"],
            "start_encoder": movement["start_encoder"],
            "target_encoder": movement["target_encoder"],
            "encoder": movement["encoder"],
            "error_counts": movement["error_counts"],
            "tolerance_counts": movement["tolerance_counts"],
            "state_revision": self._revision,
        }
        if task_id is None:
            self.log("manual", "Move joint", "success", {**result, **movement})
        return result

    async def test_joints(self, joint: str, state_revision: int):
        if joint != "all" and joint not in JOINTS:
            raise ValueError("select a joint or all six")
        joints = JOINTS if joint == "all" else (joint,)
        async with self._motion(state_revision, None) as revision:
            check = {"selection": joint, "status": "running", "results": [], "error": None}
            self.joint_test = check
            for name in joints:
                check.update(joint=name, phase="outbound", start=None, target=None, moved=None)
                try:
                    result = await self._check_joint(name, revision, check)
                except (Exception, asyncio.CancelledError) as exc:
                    stopped = isinstance(exc, asyncio.CancelledError) or (
                        revision != self._revision and not self._fault
                    )
                    error = str(exc) or ("movement request cancelled" if stopped else "joint check failed")
                    check.update(status="stopped" if stopped else "failed", error=error)
                    details = {
                        key: check[key] for key in ("joint", "phase", "start", "target", "moved", "error")
                    }
                    self.log("manual", "Joint check", "error", {**details, "simulated": self.simulated})
                    raise
                check["results"].append(result)
                self.log("manual", "Joint check", "success", {**result, "simulated": self.simulated})
            check["status"] = "passed"
            return check

    async def _check_joint(self, joint, revision, check):
        await self._sample_held_pose(revision)
        info = self._joints[joint]
        start = info["encoder"]
        low, high = self._limits[joint]
        goal = start + (JOG_COUNTS if high - start >= start - low else -JOG_COUNTS)
        check.update(start=start, target=goal)
        if not low <= goal <= high:
            raise RuntimeError(f"{joint} check would leave the calibrated range")
        await self._travel(joint, self._position(joint, goal), revision)
        check.update(phase="hold", moved=info["encoder"])
        until = time.monotonic() + 1
        while time.monotonic() < until:
            await asyncio.sleep(STEP_SECONDS)
            await self._sample_held_pose(revision)
        moved = info["encoder"]
        check.update(phase="return", moved=moved)
        await self._travel(joint, self._position(joint, start), revision)
        return {
            "joint": joint,
            "start": start,
            "target": goal,
            "moved": moved,
            "returned": info["encoder"],
        }

    async def _sample_held_pose(self, revision):
        async with self._lock:
            self.check_revision(revision, "movement interrupted")
            async with self._guard():
                await self._sample()
            self.check_revision(revision, "movement interrupted")

    async def _prepare_contact(self, revision, target=None):
        async with self._lock:
            self.check_revision(revision, "movement interrupted")
            if target is not None:
                reason = self.gripper.close_issue(self._joints["gripper"]["position"], target)
                if reason:
                    raise MoveRejected(f"No movement commanded. {reason}")
            if not self.simulated:
                async with self._guard(joint="gripper"):
                    registers = {k: (await self._read_raw(k)).get("gripper") for k in self.gripper.registers}
                if registers != self.gripper.registers:
                    self._invalidate_servo_settings("gripper")
                    raise MoveRejected("No movement commanded. Gripper settings changed. Reconnect the arm.")

    async def _verify_contact_hold(self, revision, movement, run):
        info = self._joints["gripper"]
        until = time.monotonic() + SETTLE_SECONDS
        while time.monotonic() < until:
            await asyncio.sleep(STEP_SECONDS)
            async with self._lock:
                self.check_revision(revision, "movement interrupted")
                async with self._guard(joint="gripper"):
                    await self._sample(diagnostics=True)
                    run.sample(info, time.monotonic())
                    if abs(info["encoder"] - movement["encoder"]) > 2 or info["speed"] != 0:
                        raise RuntimeError("gripper position hold unconfirmed")
                self.check_revision(revision, "movement interrupted")
        movement["contact"]["position_hold_verified"] = True
        movement.update(
            position=info["position"],
            encoder=info["encoder"],
            error_counts=abs(movement["target_encoder"] - info["encoder"]),
        )

    async def _travel(self, joint, target, revision, movement=None, run=None, start_encoders=None):
        goal = self._encoder(joint, target)
        info = self._joints[joint]
        detect = run is not None and run.detect
        step = self._step_counts(joint)
        tracking_limit = POSITION_TOLERANCE + step
        # A loaded joint can trail by the settling tolerance. Keep the tighter cap for the gripper
        max_lead = POSITION_TOLERANCE if joint == "gripper" else tracking_limit
        command = confirmed = None
        next_check = 0
        last_sample = None
        settled = still_since = None
        while True:
            async with self._lock:
                self.check_revision(revision, "movement interrupted")
                async with self._guard(joint=joint):
                    sample_start = time.monotonic()
                    diagnostics = run is not None or command == goal or sample_start >= next_check
                    await self._sample(diagnostics, moving_joints=(joint,) if command is not None else ())
                    if revision != self._revision:
                        continue
                    now = time.monotonic()
                    if diagnostics:
                        if now > next_check:
                            settled = None
                        next_check = now + MAX_SAMPLE_GAP
                    position = info["encoder"]
                    if movement is not None:
                        # Preserve the last verified reading before a fault hold changes the pose
                        movement.update(
                            position=info["position"], encoder=position, error_counts=abs(goal - position)
                        )
                    if run:
                        run.sample(info, now, sample_start)
                    if not self.simulated and last_sample is not None and now - last_sample > MAX_SAMPLE_GAP:
                        raise RuntimeError(f"{joint} feedback interrupted")
                    last_sample = now
                    if command is None:
                        if movement is not None and not self.simulated:
                            if now - sample_start > MAX_SAMPLE_GAP:
                                reason = "No movement commanded. Stale motor readings. Review a fresh plan."
                                break
                            if reason := self._pose_issue(start_encoders, joint, goal):
                                break
                        distance = abs(goal - position)
                        tolerance = _goal_tolerance(distance)
                        if movement is not None:
                            movement.update(
                                start_position=info["position"],
                                start_encoder=position,
                                target_encoder=goal,
                                tolerance_counts=tolerance,
                            )
                        issue = self._single_move_issue(
                            joint, target, goal, detect, tolerance if movement is not None else None
                        )
                        if issue:
                            reason = f"No movement commanded. {issue}"
                            break
                        start = command = best_position = position
                        tracking_since = now
                        direction = 1 if goal >= start else -1
                        authorized_rotation = self._task_id is not None and joint != "gripper"
                        info["target"] = target
                        deadline = now + distance / step * STEP_SECONDS * 2 + 2
                    if (position - start) * direction < -tolerance or (
                        position - goal
                    ) * direction > tolerance:
                        raise RuntimeError(f"{joint} left the movement window at {position} counts")
                    if (position - best_position) * direction > 0:
                        best_position = position
                        tracking_since = now
                        still_since = None
                    if command != goal or position != best_position or info["speed"] != 0:
                        still_since = None
                    elif still_since is None:
                        still_since = now
                    lag = (command - position) * direction
                    advance = min(step, abs(goal - command), max_lead - lag)
                    # Even a step smaller than the settling tolerance needs measured travel
                    travel = (position - start) * direction
                    reached = abs(goal - position) <= tolerance and (goal == start or travel > 0)
                    blocked = lag >= max_lead if command != goal else not reached
                    stalled = blocked and now - tracking_since >= TRACKING_TIMEOUT
                    # A partial step fails outside _guard so _motion revokes the grant and verifies the hold
                    if (
                        stalled
                        and authorized_rotation
                        and distance > POSITION_TOLERANCE
                        and tolerance < lag <= POSITION_TOLERANCE
                        and travel > tolerance
                        and still_since is not None
                        and now - still_since >= SETTLE_SECONDS
                        and now < deadline
                    ):
                        self._shortfalls[joint, goal > start] = (start, lag)
                        reason = (
                            f"{joint} stopped short. Moved {travel} of {distance} counts "
                            f"(start {start}, measured {position}, target {goal} ±{tolerance}, "
                            f"error {lag} counts). "
                            "Task ended. Check for obstruction or load. Do not retry."
                        )
                        break
                    if abs(lag) > tracking_limit or stalled:
                        reason = (
                            f"no progress for {TRACKING_TIMEOUT}s" if stalled else "tracking limit exceeded"
                        )
                        if stalled and command == confirmed and command != goal:
                            reason = f"intermediate goal confirmed, {reason}"
                        raise RuntimeError(
                            f"{joint} is not tracking the commanded position — {reason} "
                            f"(travel {travel} of {distance} counts, start {start}, measured {position}, "
                            f"commanded {command}, error {abs(lag)}, "
                            f"target {goal}, final tolerance {tolerance} counts)"
                        )
                    if now > deadline:
                        raise RuntimeError(f"{joint} timed out at {position} counts, expected {goal}")
                    if revision == self._revision:
                        if detect and run.contact(info, lag, travel):
                            self._contact_position = info["position"]
                            movement["contact"] = {
                                k: info[k] for k in ("position", "current", "speed", "load")
                            }
                            # Relieve the closing command. A position hold cannot guarantee grip force
                            await self._set_hold({joint: position})
                            if self.simulated:
                                info.update(current=0, load=0)
                            self.moving_joints = []
                            return
                        if detect and run.candidate is not None:
                            settled = None
                        elif advance > 0:
                            self.moving_joints = [joint]
                            command += direction * advance
                            if movement is not None:
                                movement["commanded"] = True
                            if (
                                detect
                                and self.simulated
                                and command < self._encoder("gripper", VIRTUAL_OBJECT)
                            ):
                                info.update(current=10, load=20)
                                await self._write({joint: self._encoder(joint, VIRTUAL_OBJECT)})
                            else:
                                await self._write({joint: command})
                            # Give a capped rotation its response window without counting the ramp
                            at_limit = joint != "gripper" and command != goal and lag + advance == max_lead
                            if at_limit:
                                tracking_since = now
                            if not self.simulated and (command == goal or at_limit):
                                await self._verify_goals({joint: command})
                                confirmed = command
                        elif command == goal and reached and info["speed"] == 0:
                            settled = _stable_sample(settled, position, now)
                            if now - settled[1] >= SETTLE_SECONDS:
                                self.moving_joints = []
                                if (
                                    joint == "gripper"
                                    and self._contact_position is not None
                                    and info["position"]
                                    > max(self._contact_position, self._position(joint, start))
                                ):
                                    self._contact_position = None
                                self._clear_shortfall(joint, start, goal)
                                return
                        else:
                            settled = None
                self.check_revision(revision, "movement interrupted")
            await asyncio.sleep(STEP_SECONDS)
        if command is None:
            raise MoveRejected(reason)
        raise RuntimeError(reason)
