import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from typing import Literal, NotRequired, TypedDict

import settings

Owner = Literal["manager", "manipulation", "perception"]
Status = Literal["active", "review", "completed", "blocked"]


class Entry(TypedDict):
    version: int
    at: str
    handoff: NotRequired[bool]
    role: str
    note: str
    state_revision: int | None
    status: Status | Literal["revoked"]
    owner: Owner | None
    next_action: str
    criteria: NotRequired[str]
    limits: NotRequired[str]


class Ticket(TypedDict):
    task_id: str
    objective: str
    latest_direction: str
    simulated: bool
    created_at: str
    updated_at: str
    status: Status
    grant_match: bool
    grant_end_reason: str
    hold_verified: NotRequired[bool]
    version: int
    owner: Owner | None
    next_action: str
    review_for: Owner | None
    criteria: str
    limits: str
    summary: str
    steps: int
    travel: dict[str, float]
    last_move: str
    entries: list[Entry]


def timestamp():
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@contextmanager
def _database():
    path = settings.CONFIG_FILE.with_name("tasks.sqlite3")
    try:
        if path.is_symlink():
            raise RuntimeError("Use a regular file for local/tasks.sqlite3.")
        if not path.exists():
            path.parent.mkdir(mode=0o700, exist_ok=True)
            path.touch(mode=0o600)
        # Never wait on a database lock on the controller's event loop
        with closing(sqlite3.connect(path, timeout=0)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, team TEXT, record TEXT)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS entries (id TEXT, version INTEGER, entry TEXT, PRIMARY KEY (id, version))"
            )
            yield db
    except (sqlite3.Error, OSError) as exc:
        raise RuntimeError("Task Board unavailable. Check access to local/tasks.sqlite3.") from exc


class TaskBoard:
    def __init__(self, station):
        self.station = station
        self.arm = station.controller
        self.changed = 0
        self._current = None
        self._closing = None
        self._fault_review = None

    @property
    def closing(self):
        return self._closing is not None

    @property
    def fault_task_id(self):
        if self._fault_review and self._fault_review[0] == self.station.history_team:
            return self._fault_review[1]

    def _view(self, record):
        # Stored tickets are evidence only. A restart can never restore permission.
        live = record["task_id"] == self.arm.team_task_id
        record.setdefault("grant_end_reason", "")
        if not live and record["status"] not in ("completed", "blocked"):
            self._review(
                record,
                record["grant_end_reason"]
                or record["summary"]
                or "Session ended without a confirmed outcome.",
            )
        return {**record, "grant_match": live}

    @staticmethod
    def _review(ticket, reason):
        ticket.update(
            status="review",
            owner="manager",
            review_for=None,
            summary="",
            grant_end_reason=reason,
            next_action="The grant ended. Review the evidence and record the verdict.",
        )

    def list_tasks(self):
        with _database() as db:
            rows = db.execute(
                "SELECT record FROM tasks WHERE team=? ORDER BY rowid DESC",
                (self.station.settings.organization_id,),
            )
            return [self._view(json.loads(record)) for record, in rows]

    def _record(self, db, task_id):
        row = db.execute(
            "SELECT record FROM tasks WHERE id=? AND team=?",
            (task_id, self.station.settings.organization_id),
        ).fetchone()
        if not row:
            raise ValueError("Unknown task for this organization. Check the exact task ID.")
        return self._view(json.loads(row[0]))

    def read(self, task_id, *, before_version=None, limit=-1):
        with _database() as db:
            ticket = self._record(db, task_id)
            # Roster snapshots are for the local dashboard only
            ticket.pop("participants", None)
            rows = db.execute(
                "SELECT entry FROM entries WHERE id=? AND version<? ORDER BY version DESC LIMIT ?",
                (task_id, before_version or ticket["version"] + 1, limit),
            )
            ticket["entries"] = [json.loads(entry) for entry, in rows][::-1]
            return ticket

    def _save(self, ticket, role=None, note=None, *, handoff=False):
        ticket["updated_at"] = timestamp()
        task_id = ticket["task_id"]
        with _database() as db:
            if role:
                ticket["version"] += 1
                entry = {
                    key: ticket[key]
                    for key in ("version", "status", "owner", "next_action", "criteria", "limits")
                }
                if handoff:
                    entry["handoff"] = True
                entry.update(
                    at=ticket["updated_at"],
                    role=role,
                    note=note,
                    state_revision=(
                        self.arm.state()["state_revision"]
                        if role == "system" or task_id == self.arm.team_task_id or self._closing == task_id
                        else None
                    ),
                )
                db.execute(
                    "INSERT INTO entries VALUES (?,?,?)", (task_id, ticket["version"], json.dumps(entry))
                )
            db.execute(
                "INSERT INTO tasks VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET record=excluded.record",
                (task_id, self.station.settings.organization_id, json.dumps(ticket)),
            )
        self.changed += 1
        if ticket["owner"] and task_id == self.arm.team_task_id:
            self._current = ticket
        elif self._current and self._current["task_id"] == task_id:
            self._current = None

    def open(self, task_id, objective):
        if task_id != self.arm.team_task_id or not task_id:
            raise ValueError("A task requires an active dashboard grant.")
        team = self.station.team
        participants = {}
        if team:
            for employee in team["employees"]:
                role = (
                    "manager" if employee["employee_id"] == team["manager_id"] else employee.get("specialty")
                )
                if role and employee.get("name"):
                    participants[role] = {"name": employee["name"], "title": employee.get("title")}
        ticket = dict(
            task_id=task_id,
            participants=self.station.redact(participants),
            objective=objective,
            latest_direction="",
            simulated=self.arm.simulated,
            created_at=timestamp(),
            status="active",
            owner="manager",
            review_for=None,
            version=0,
            criteria="",
            limits="",
            next_action="Review the request and assign the next decision.",
            summary="",
            grant_end_reason="",
            steps=0,
            travel={},
            last_move="",
        )
        self._save(ticket, "owner", objective)

    def _live(self, task_id):
        ticket = self._current
        if not ticket or task_id != ticket["task_id"] or task_id != self.arm.team_task_id:
            raise ValueError("This task is no longer active. Leave any newer grant unchanged.")
        return ticket

    def require_mover(self, task_id):
        if self._live(task_id)["owner"] != "manipulation":
            raise ValueError(
                "No movement commanded. Read task_board. Manipulation must own the next decision."
            )

    def _stationary(self):
        if self.arm.transitioning or self.arm.state()["moving"]:
            raise ValueError("Wait for movement to finish and verify the result before changing the task.")

    def follow_up(self, task_id, text):
        ticket = self._live(task_id)
        self._stationary()
        if ticket["owner"] != "manager":
            self.arm.invalidate_previews()
        self._save(
            {
                **ticket,
                "latest_direction": text,
                "owner": "manager",
                "status": "review",
                "criteria": "",
                "limits": "",
                "review_for": None,
                "next_action": "Review the latest owner direction and revise the assignment.",
            },
            "owner",
            text,
        )

    def _check(self, task_id, role, version, note):
        ending = (self.arm.last_grant_end or {}).get("task_id")
        if task_id == self._closing or (task_id == ending and self.arm.transitioning):
            raise ValueError("Grant closure in progress. Read task_board again before writing.")
        if task_id == self.arm.team_task_id:
            ticket = self._live(task_id)
        else:
            with _database() as db:
                ticket = self._record(db, task_id)
            del ticket["grant_match"]
        if version != ticket["version"]:
            raise ValueError("Missing or stale version. Read task_board again before writing.")
        if not note or not note.strip():
            raise ValueError("Include a note with evidence, the decision or the blocker.")
        if role == "learning" and task_id == self.arm.team_task_id:
            raise ValueError("Learning can comment after motion ends.")
        return ticket

    def comment(self, task_id, role, version, note):
        ticket = self._check(task_id, role, version, note)
        self._save(ticket.copy(), role, note.strip())

    def update(self, task_id, role, version, note, *, owner, next_action, criteria=None, limits=None):
        ticket = self._check(task_id, role, version, note)
        self._live(task_id)
        self._stationary()
        if role != "manager" and role != ticket["owner"]:
            raise ValueError("Only the current decision owner or manager can hand off this task.")
        if role == "perception" and owner == "manipulation" and ticket["review_for"] != owner:
            raise ValueError("Perception can only return a movement assignment to the requesting mover.")
        if role != "manager" and (criteria is not None or limits is not None):
            raise ValueError("Only the manager can set success criteria and limits.")
        if not owner or not next_action or not next_action.strip():
            raise ValueError("Specify one owner and the next_action.")
        edited = ticket.copy()
        for field, value in (("criteria", criteria), ("limits", limits)):
            if value is not None:
                edited[field] = value.strip()
            if not edited[field] and (owner != "manager" or value is not None):
                raise ValueError("Set success criteria and limits before delegating.")
        if owner != "perception":
            edited["review_for"] = None
        elif role != "perception":
            edited["review_for"] = role
        edited.update(
            owner=owner,
            next_action=next_action.strip(),
            status="active" if owner == "manipulation" else "review",
        )
        self.arm.invalidate_previews()
        self._save(edited, role, note.strip(), handoff=True)

    def measured(self, task_id, result):
        ticket = self._live(task_id)
        travel = ticket["travel"].copy()
        positions = []
        for joint in (result["results"].values() if "results" in result else [result]):
            name = joint["joint"]
            travel[name] = round(travel.get(name, 0) + abs(joint["position"] - joint["start_position"]), 2)
            positions.append(f'{name} {joint["position"]}{joint["unit"]} ({joint["outcome"]})')
        last = f'Revision {result["state_revision"]} · ' + ", ".join(positions)
        self._save({**ticket, "steps": ticket["steps"] + 1, "travel": travel, "last_move": last})

    def _end(self, ticket, status, role, reason):
        reason = self.station.redact(reason, show_task_ids=True)
        self._save(
            {
                **ticket,
                "owner": None,
                "review_for": None,
                "next_action": "",
                "status": status,
                "summary": reason,
            },
            role,
            reason,
        )
        if ticket["task_id"] == self.fault_task_id:
            self._fault_review = None

    def revoked(self, hold=None):
        self._fault_review = None
        ticket = self._current
        ended = self.arm.last_grant_end
        if ticket and ended and ticket["task_id"] == ended["task_id"]:
            if hold is not None:
                ticket = {**ticket, "hold_verified": hold["verified"]}
            self._record_stop(ticket, ended["reason"])

    def _record_stop(self, ticket, reason):
        # Only observations of a fault that interrupted a team ticket belong to its review
        stopped = ticket.copy()
        if self.arm.state()["fault"]:
            self._fault_review = self.station.history_team, ticket["task_id"]
            stopped.setdefault("hold_verified", False)
        reason = self.station.redact(reason, show_task_ids=True)
        self._review(stopped, reason)
        self._save(stopped, "system", reason)

    async def close(self, task_id, role, version, note, action):
        if role != "manager":
            raise ValueError("Only the manager can close a task.")
        ticket = self._check(task_id, role, version, note)
        if ticket["owner"] is None:
            raise ValueError("The verdict is final. Add new evidence as a comment.")
        if ticket["owner"] != "manager":
            raise ValueError("Review the handoff first. The manager must own the closing decision.")
        if action == "complete" and ticket.get("hold_verified") is False:
            raise ValueError("Hold unconfirmed. Report the interruption and use block after review.")
        status = "completed" if action == "complete" else "blocked"
        if task_id != self.arm.team_task_id:
            # Recording a verdict must never stop or reopen another task.
            self._end(ticket, status, role, note.strip())
            return
        self._stationary()
        self._closing = task_id
        # Retire the grant immediately. Publish the outcome only after the controller confirms the hold.
        self._current = None
        try:
            hold = await self.arm.stop("Manager requested grant closure")
            if not hold["verified"]:
                raise RuntimeError("Hold unconfirmed. Review the ticket before recording a blocked verdict.")
        except BaseException:
            self._record_stop({**ticket, "hold_verified": False}, "Closure interrupted. Hold unconfirmed.")
            raise
        else:
            self._end({**ticket, "hold_verified": True}, status, role, note.strip())
        finally:
            self._closing = None
