import asyncio
import hashlib
import re
import time
from collections import deque
from contextlib import asynccontextmanager, suppress
from functools import partial
from uuid import uuid4

from camera import Camera
from controller import Controller
from kinematics import estimate_arm_landmarks_mm
from local_history import LocalHistory, MESSAGE_FIELDS
from move_plans import MovePlans
from organization import Organization, configured_providers, motion_message, robot_credentials
from task_board import TaskBoard, timestamp
from tunnel_service import PersistentTunnel


def _photo_summary(photo):
    # Keep capture metadata out of the gallery sent on each dashboard refresh
    return {key: value for key, value in photo.items() if key not in ("arm_landmarks_mm", "sha256")}


def _photo_context(photo):
    return {
        key: photo[key]
        for key in ("source", "captured_at", "state_revision", "simulated", "arm_landmarks_mm", "sha256")
        if key in photo
    }


def _team_access(team):
    return {
        employee["employee_id"]: (
            employee.get("specialty"),
            employee.get("role"),
            employee.get("robot"),
            employee.get("python"),
        )
        for employee in team["employees"]
        if employee["employee_id"] == team["manager_id"]
        or employee.get("specialty")
        or employee.get("robot") == "stale"
    }


class Station:
    def __init__(self, settings, simulate, public_port):
        self.settings = settings
        self.launch_id = uuid4().hex
        self.history = LocalHistory(self.launch_id)
        self.events = deque(maxlen=250)
        self._pending_teams = {}
        self.photos = deque(maxlen=16)
        self._uploads = {}
        self.controller = Controller(simulate, self.log)
        self.board = TaskBoard(self)
        self.move_plans = MovePlans(self.controller)
        self.camera = Camera(self.log)
        self.tunnel = PersistentTunnel(public_port, self.log, self.lost_tunnel, settings.tunnel_provider)
        self.dashboards = set()
        self.last_heartbeat = 0
        self.team = None
        self._grant_team = None
        self._grant_access = None
        self._grant_guides = {}
        self.verified_url = None
        self.organization_disconnected = False
        self.organization_name = self.manager_id = None
        self.model_providers = []
        self.organization_lock = asyncio.Lock()
        self.closing = False

    def redact(self, value, *, show_task_ids=False):
        key = self.settings.robot_key
        secrets = [key, self.settings.owner_key, *robot_credentials(key)]

        def clean(item):
            if isinstance(item, dict):
                return {k: clean(v) for k, v in item.items()}
            if isinstance(item, list):
                return [clean(v) for v in item]
            if isinstance(item, str):
                for secret in secrets:
                    if secret:
                        item = item.replace(secret, "[private]")
                if not show_task_ids:
                    return re.sub(r"task_[0-9a-f]{32}", "[task]", item)
            return item

        return clean(value)

    def log(self, kind, action, outcome, details, *, pending=None):
        # Tag observations with the active grant at request time for the local event log only
        if kind == "mcp" and pending is None and self.controller.active_task_id:
            details = {**details, "active_task_id": self.controller.active_task_id}
        event = {
            "id": uuid4().hex,
            "at": timestamp(),
            "kind": kind,
            "action": action,
            "outcome": outcome,
            "details": self.redact(details, show_task_ids=True),
        }
        team = self.history_team
        if kind == "robot" and action == "Motion authorized":
            self._grant_team = team
        elif kind == "robot" and details.get("task_id") and self._grant_team is not None:
            team = self._grant_team
        if outcome == "pending":
            self._pending_teams[event["id"]] = team
        if pending is not None:
            team = self._pending_teams.pop(pending["id"], team)
            # A long operation may have outlived the bounded event history
            with suppress(ValueError):
                self.events.remove(pending)
            event["replaces"] = pending["id"]
            event["details"] = {**pending["details"], "started_at": pending["at"], **event["details"]}
        if team == self.history_team:
            self.events.appendleft(event)
        self.history.write(self.history.event, team, event)
        # Save revocations only after the controller has attempted the hold
        if kind == "robot" and action in ("Stopped", "Motor fault", "Disconnected", "Motors released"):
            try:
                self.board.revoked(details.get("hold"))
            except RuntimeError as exc:
                self.log("dashboard", "Task record", "error", {"error": str(exc)})
        return event

    @property
    def organization(self):
        if self.organization_disconnected or not self.settings.owner_key or not self.settings.organization_id:
            raise ValueError("Connect a Prompt Functions organization in Setup.")
        return Organization(self.settings.owner_key, self.settings.organization_id)

    def robot_state(self):
        state = self.controller.state()
        position, orientation = self.controller.gripper_pose or (None, None)
        return {
            "readings_stale": self.controller.readings_stale,
            **state,
            "arm_landmarks_mm": estimate_arm_landmarks_mm(state["joints"]) if position is not None else None,
            "gripper_position_mm": position,
            "gripper_orientation": orientation,
            "camera": self.camera.state(),
        }

    @property
    def arm_context(self):
        return {
            "launch_id": self.launch_id,
            "simulated": self.controller.simulated,
            "group_mode": self.controller.group_mode,
            "port": self.settings.port,
            "robot_id": self.settings.robot_id,
        }

    def state(self):
        state = self.robot_state()
        return {
            **state,
            "arm_context": self.arm_context,
            "team_task_id": self.controller.team_task_id,
            "task_board_version": self.board.changed,
            "inspector_active": bool(self.controller.active_task_id and not self.controller.team_task_id),
            "joint_test": self.controller.joint_test,
            "gripper_calibration": self.controller.gripper.calibration,
            "gripper_history": list(self.controller.gripper.history),
            "motor_tuning": (
                self.controller.motor_tuning.copy() if state["connected"] or self.controller.simulated else {}
            ),
            "motion_error": self.controller.motion_error,
            "last_grant_end": self.controller.last_grant_end if self._grant_team == self.history_team else None,
            "moving_joints": self.controller.moving_joints,
            "transitioning": self.controller.transitioning,
            "tunnel": self.tunnel.state(),
            "settings": self.settings.public(),
            "organization_disconnected": self.organization_disconnected,
            "organization_name": self.redact(self.team.get("name")) if self.team else self.organization_name,
            "model_providers": self.model_providers,
            "manager_id": self.team["manager_id"] if self.team else self.manager_id,
            "captures": [_photo_summary(photo) for photo, _ in self.photos],
            "activity_id": self.events[0]["id"] if self.events else None,
            "history_warning": self.history.warning,
            "history_revision": self.history.revision,
        }

    async def lost_tunnel(self):
        self.verified_url = None
        if self.closing:
            return
        try:
            if self.controller.active_task_id:
                await self.controller.stop("Tunnel closed")
        finally:
            if self.camera.state()["source"] == "phone":
                await self.camera.disconnect()

    def require_dashboard(self):
        if not self.dashboards:
            raise RuntimeError("Reconnect the operator dashboard first.")

    async def watch_operator(self):
        while True:
            await asyncio.sleep(0.5)
            # Allow a short reconnect window for existing motion only
            if self.dashboards or time.monotonic() - self.last_heartbeat <= 6:
                continue
            if self.controller.motion_active:
                try:
                    await self.controller.stop("Dashboard connection lost")
                except RuntimeError:
                    # The controller latches the fault. Keep the dashboard available for recovery
                    continue

    async def close(self):
        self.closing = True
        # Start all cleanup immediately, even if one resource takes time to close
        results = await asyncio.gather(
            self.controller.close(), self.tunnel.detach(), self.camera.disconnect(), return_exceptions=True
        )
        failures = [
            f"{name} ({type(result).__name__})"
            for name, result in zip(("arm", "tunnel", "camera"), results, strict=True)
            if isinstance(result, BaseException)
        ]
        await self.history.close()
        if failures:
            raise RuntimeError("Shutdown incomplete. Check " + ", ".join(failures) + ".")

    @property
    def organization_context(self):
        return self.settings.owner_key, self.settings.organization_id

    @property
    def history_team(self):
        return "" if self.organization_disconnected else self.settings.organization_id

    async def _photo_attachment(self, org, photo, jpeg):
        key = photo.get("key")
        if key is None:
            photo_id = photo["id"]
            owner = self.organization_context
            if photo_id not in self._uploads:
                # A cancelled caller must not cancel another sender's upload or lose its key
                def finished(task):
                    self._uploads.pop(photo_id)
                    if not task.cancelled() and task.exception() is None:
                        self.history.write(self.history.uploaded, owner[1], photo_id, task.result())
                        if owner == self.organization_context:
                            photo["key"] = task.result()

                task = asyncio.create_task(org.upload(jpeg))
                self._uploads[photo_id] = task
                task.add_done_callback(finished)
            key = await asyncio.shield(self._uploads[photo_id])
            if self.organization_disconnected or owner != self.organization_context:
                raise RuntimeError("Organization changed during upload. Request a new view.")
        return {"key": key, "name": "workspace", "context": _photo_context(photo)}

    async def capture(self, *, upload, expected_source=None, task_id=None):
        org = self.organization if upload else None
        owner = self.organization_context
        active = self.controller.team_task_id
        team = self.history_team
        revision, before = await self.controller.capture_pose()
        jpeg, source = await self.camera.capture()
        if expected_source is not None and source != expected_source:
            raise RuntimeError("The camera changed. Review the upload again.")
        captured_at = timestamp()
        after_revision, after = await self.controller.capture_pose()
        if (upload and self.organization_disconnected) or owner != self.organization_context:
            raise RuntimeError("Organization changed during capture. Request a new view.")
        if revision != after_revision:
            raise RuntimeError("The arm moved during capture. Wait until it settles and request a new view.")
        photo = {
            "id": uuid4().hex,
            "source": source,
            "captured_at": captured_at,
            "sha256": hashlib.sha256(jpeg).hexdigest(),
            "state_revision": revision,
            "simulated": self.controller.simulated,
            # An unpowered arm can change pose without changing the command revision
            "arm_landmarks_mm": before["landmarks"] if before and before == after else None,
        }
        if team != self.history_team or self.closing:
            raise RuntimeError("Connection changed during capture.")
        self.photos.appendleft((photo, jpeg))
        self.history.write(self.history.capture, team, task_id or active, photo.copy(), jpeg)
        details = photo.copy()
        if task_id:
            details["task_id"] = task_id
        elif active:
            details["active_task_id"] = active
        self.log("camera", "Captured workspace", "success", details)
        if upload:
            return {"attachments": [await self._photo_attachment(org, photo, jpeg)]}, jpeg
        return _photo_summary(photo), jpeg

    def find_photo(self, photo_id):
        for photo, jpeg in self.photos:
            if photo["id"] == photo_id:
                return photo, jpeg
        raise ValueError("This capture is no longer available.")

    async def prepare_messages(self, messages, *, remember=True):
        history = self.history
        team = self.history_team
        if remember and team:
            records = [
                {k: message[k] for k in MESSAGE_FIELDS if k in message}
                for message in messages
                if message.get("message_id") and message.get("employee_id")
            ]
            if records:
                for record in records:
                    if record.get("attachments"):
                        record["attachments"] = [file.copy() for file in record["attachments"]]
                history.write(history.remember, team, records)
        files = [file for m in messages for file in m.get("attachments") or []]
        if not files:
            return
        # Resolve only original upload keys. A forwarded pose or revision cannot identify a frame.
        originals = {photo["key"]: photo for photo, _ in self.photos if "key" in photo}
        missing = {file["key"] for file in files} - originals.keys()
        if missing:
            originals.update(await history.read(history.originals, team, missing) or {})
        for file in files:
            photo = originals.get(file["key"])
            if photo:
                file["local_photo"] = _photo_summary(photo)
                if file.get("context") != _photo_context(photo):
                    file["original_context"] = _photo_context(photo)

    async def verify(self):
        self.team = self.verified_url = None
        url = self.tunnel.endpoint
        try:
            self.team = await self.organization.verify(url, self.settings.robot_key)
        except ValueError:
            if self.controller.team_task_id:
                await self.controller.stop("Invalid team or robot access")
            raise
        self.team["review_id"] = uuid4().hex
        self.model_providers = self.team["model_providers"]
        self.verified_url = url
        if self.controller.team_task_id and self._grant_access:
            if _team_access(self.team) != self._grant_access:
                await self.controller.stop("Team roles or robot access changed")
            elif (
                self.team.get("missing_playbooks")
                or any(issue["status"] == "duplicate" for issue in self.team.get("policy_issues", []))
                or any(
                    self._grant_guides.get(book["name"]) != book["body"]
                    for book in self.team.get("playbooks", []) if "body" in book
                )
            ):
                await self.controller.stop("Required playbooks changed. Review playbooks in Setup.")
        return self.team

    @asynccontextmanager
    async def organization_operation(self):
        if self.organization_lock.locked():
            raise RuntimeError("Another setup or messaging operation is in progress.")
        async with self.organization_lock:
            yield

    def _check_tunnel(self, endpoint, losses, updated=0):
        if self.tunnel.endpoint != endpoint or self.tunnel.losses != losses:
            self.team = self.verified_url = None
            progress = f" Check the {updated} saved tool assignment{'s' if updated != 1 else ''}." if updated else ""
            raise RuntimeError(f"Tunnel connection changed.{progress} Verify setup again.")

    async def setup(self, action, data):
        if action != "verify" and (
            self.controller.motion_active or self.controller.transitioning or self.board.closing
        ):
            raise RuntimeError("Stop the current task before changing setup.")
        if action == "arm-settings":
            arm = self.controller.state()
            if not self.controller.simulated and (arm["connected"] or arm["fault"]):
                raise RuntimeError("Disconnect the arm before changing the serial port or calibration ID.")
            await asyncio.to_thread(self.settings.save_arm, data)
            return self.settings.public()
        async with self.organization_operation():
            if action == "verify":
                return await self.verify()
            if action == "provider-keys":
                self.model_providers = await self.organization.update_provider_keys(
                    data, self.settings.robot_key
                )
                if self.team:
                    self.team["model_providers"] = self.model_providers
                return self.model_providers
            if action == "disconnect-organization":
                if not self.settings.organization_id:
                    raise ValueError("No organization is connected.")
                self.organization_disconnected = True
                self.events.clear()
                self.photos.clear()
                self.organization_name = self.manager_id = None
                self.model_providers = []
                self.verified_url = self.team = None
                return
            if action in ("organizations", "create-organization", "settings", "forget-organization"):
                owner = data.get("owner_key", "").strip() or self.settings.owner_key
                if owner == self.settings.robot_key:
                    raise ValueError("Use a separate Prompt Functions user API key.")
                if action == "organizations":
                    return await Organization(owner).organizations()
                if action == "create-organization":
                    return await Organization(owner).create_organization(data["name"])
                # A failed selection must leave the current organization and credentials intact
                if action == "forget-organization":
                    organization_id = owner = ""
                    details = {}
                else:
                    organization_id = data["organization_id"].strip()
                    details = await Organization(owner, organization_id).details()
                changed = (
                    self.organization_disconnected or (owner, organization_id) != self.organization_context
                )
                await asyncio.to_thread(self.settings.save_organization, organization_id, owner)
                self.organization_disconnected = False
                self.organization_name = self.redact(details.get("name"))
                self.model_providers = configured_providers(details)
                self.manager_id = details.get("manager_employee_id")
                if changed:
                    self.events.clear()
                    self.photos.clear()
                    self.move_plans = MovePlans(self.controller)
                self.verified_url = self.team = None
                return self.settings.public()
            reviewed = self.team
            if action in ("bind", "configure", "reconnect", "update-templates") and (
                not reviewed
                or not data.get("review_id")
                or data["review_id"] != reviewed.get("review_id")
                or (action != "update-templates" and self.verified_url != self.tunnel.endpoint)
            ):
                raise ValueError("Setup changed. Verify setup and review the changes again.")
            self.team = self.verified_url = None
            if action == "update-templates":
                return await self.organization.update_templates(
                    reviewed, data.get("template_ids"), self.tunnel.endpoint, self.settings.robot_key
                )
            if action == "install":
                return await self.organization.install_playbooks()
            url = self.tunnel.endpoint
            if not url:
                raise RuntimeError("Start a tunnel in Setup first.")
            if action == "staff":
                return await self.organization.request_staffing(url, self.settings.robot_key)
            check_tunnel = partial(self._check_tunnel, url, self.tunnel.losses)
            return await self.organization.align_employees(
                action, url, self.settings.robot_key, reviewed, check_tunnel
            )

    def _check_grant_request(self, task_id, revision):
        if task_id != self.controller.team_task_id:
            raise RuntimeError("The motion grant ended or changed. Check the current task.")
        self.controller.check_revision(revision, "Arm state changed. Check the arm before authorizing.")
        if self.controller.transitioning or self.controller.state()["moving"]:
            raise RuntimeError("Wait for the arm to settle before sending a motion request.")

    async def send(self, data):
        async with self.organization_operation():
            motion = data.get("motion", False)
            if type(motion) is not bool:
                raise ValueError("Select an ordinary message or explicitly authorize motion.")
            if data.keys() - {
                "text", "photo", "organization_id", "employee_id",
                "motion", "arm_context", "state_revision", "task_id",
            }:
                raise ValueError("Unknown message field. Refresh the dashboard before sending.")
            if not isinstance(data.get("text"), str):
                raise ValueError("Enter a message")
            text = data["text"].strip()
            revision = data.get("state_revision")
            follow_up_id = data.get("task_id") if motion else None
            if motion:
                self._check_grant_request(follow_up_id, revision)
            org = self.organization
            # Include the exact size of a new task ID before uploading a photo or granting motion
            preview = (
                motion_message(text, follow_up_id or "task_" + "0" * 32, self.controller.simulated)
                if motion and text
                else text
            )
            org.validate_message(preview)
            # Hosted roles and tools can change while the dashboard stays open
            losses = self.tunnel.losses
            if motion or not self.team or self.verified_url != self.tunnel.endpoint:
                await self.verify()
                self._check_tunnel(self.verified_url, losses)
            employee_id = data.get("employee_id", self.team["manager_id"])
            recipient = next((e for e in self.team["employees"] if e["employee_id"] == employee_id), None)
            if not recipient or recipient.get("employee_status") == "terminated":
                raise ValueError("Select a current employee from this organization.")
            is_manager = employee_id == self.team["manager_id"]
            if motion and not is_manager:
                raise ValueError("Only the general manager can receive a motion grant.")
            if recipient["robot"] == "stale":
                who = "the manager" if is_manager else "this employee"
                raise RuntimeError(f"Reconnect {who} to the current tunnel first.")
            if motion and not self.team["ready"]:
                raise RuntimeError("Verify the complete team in Setup before authorizing motion.")
            if follow_up_id:
                self._check_grant_request(follow_up_id, revision)
            attachments = []
            if data.get("photo"):
                photo, jpeg = self.find_photo(data["photo"])
                attachments.append(await self._photo_attachment(org, photo, jpeg))
            task_id = None
            if self.closing:
                raise RuntimeError("Server is shutting down.")
            if motion:
                self._check_grant_request(follow_up_id, revision)
                self._check_tunnel(self.verified_url, losses)
                if not self.tunnel.url:
                    raise RuntimeError("Verify the complete team and current tunnel in Setup first.")
                self.require_dashboard()
                task_id = follow_up_id or self.controller.grant()
                if not follow_up_id:
                    self._grant_access = _team_access(self.team)
                    self._grant_guides = {
                        book["name"]: book["body"] for book in self.team.get("playbooks", []) if "body" in book
                    }
            try:
                if task_id:
                    record = self.board.follow_up if follow_up_id else self.board.open
                    record(task_id, self.redact(text, show_task_ids=True))
                    text = motion_message(text, task_id, self.controller.simulated)
                message = await org.send(text, attachments, employee_id=employee_id)
                message_id = message.get("message_id")
                if not isinstance(message_id, str) or not message_id.strip():
                    raise RuntimeError("Owner message delivery unconfirmed. Check the recipient’s inbox.")
            except BaseException:
                if task_id and self.controller.active_task_id == task_id:
                    await self.controller.stop("Owner message delivery unconfirmed")
                raise
            details = {"message_id": message_id, "employee_id": employee_id}
            if task_id:
                details["task_id"] = task_id
            action = "Manager message sent" if is_manager else "Employee message sent"
            self.log("dashboard", action, "success", details)
            return message
