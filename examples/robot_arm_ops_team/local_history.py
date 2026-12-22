import asyncio
import json
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import settings

TASK_ID = re.compile(r"\btask_[0-9a-f]{32}\b")
MESSAGE_FIELDS = (
    "message_id",
    "employee_id",
    "sender_id",
    "message_status",
    "created_timestamp",
    "updated_timestamp",
    "text",
    "response",
    "attachments",
    "failure_reason",
)


class LocalHistory:
    def __init__(self, launch_id):
        # Keep evidence writes off the motion loop and out of the ticket database's write lock.
        self.path = settings.CONFIG_FILE.with_name("history.sqlite3")
        self.launch_id = launch_id
        self.warning = None
        self.revision = 0
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="history")
        self._db = None

    def _open(self):
        if self.path.is_symlink():
            raise OSError
        if not self.path.exists():
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.path.touch(mode=0o600)
        db = sqlite3.connect(self.path, timeout=1)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, team TEXT, task TEXT, launch TEXT, record TEXT);
            CREATE INDEX IF NOT EXISTS by_task ON events(team, task);
            CREATE TABLE IF NOT EXISTS photos (id TEXT PRIMARY KEY, team TEXT, task TEXT, upload TEXT, record TEXT, jpeg BLOB);
            CREATE INDEX IF NOT EXISTS by_upload ON photos(team, upload);
            CREATE TABLE IF NOT EXISTS messages (team TEXT, task TEXT, id TEXT, updated REAL, record TEXT,
                PRIMARY KEY (team, task, id));
        """)
        return db

    def _execute(self, operation, args):
        try:
            if self._db is None:
                self._db = self._open()
            with self._db as db:
                result = operation(db, *args)
            self.revision = db.total_changes
            return result
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError):
            # Never retry a physical action because local evidence could not be saved.
            self.warning = (
                "Local history is incomplete. Check storage space and access to local/history.sqlite3."
            )

    async def read(self, operation, *args):
        if self._worker:
            return await asyncio.get_running_loop().run_in_executor(
                self._worker, self._execute, operation, args
            )

    def write(self, operation, *args):
        if self._worker:
            self._worker.submit(self._execute, operation, args)

    async def close(self):
        def finish():
            if self._db is not None:
                self._db.close()

        worker, self._worker = self._worker, None
        if worker:
            await asyncio.get_running_loop().run_in_executor(worker, finish)
            worker.shutdown()

    def event(self, db, team, event):
        details = event["details"]
        task = details.get("task_id") or details.get("active_task_id")
        if "replaces" in event:
            db.execute("DELETE FROM events WHERE id=? AND team=?", (event["replaces"], team))
        db.execute(
            "INSERT INTO events VALUES(?,?,?,?,?)",
            (event["id"], team, task, self.launch_id, json.dumps(event)),
        )

    def events(self, db, team, task, before):
        query = "SELECT launch,record FROM events WHERE team=?"
        params = [team]
        if task:
            query += " AND task=?"
            params.append(task)
        if before:
            query += " AND rowid < (SELECT rowid FROM events WHERE id=? AND team=?)"
            params.extend([before, team])
        rows = db.execute(query + " ORDER BY rowid DESC LIMIT ?", (*params, -1 if task else 250))
        events = []
        captures = {}
        for launch, record in rows:
            event = json.loads(record)
            if launch != self.launch_id and event["outcome"] == "pending":
                event["outcome"] = "unconfirmed"
            if event["action"] == "capture_view" and event["outcome"] == "success":
                for file in event["details"].get("result", {}).get("attachments", []):
                    captures[file["key"]] = event
            events.append(event)
        if captures:
            for key, photo in self.originals(db, team, captures).items():
                captures[key]["local_photo"] = photo
        return events

    @staticmethod
    def capture(db, team, task, photo, jpeg):
        db.execute(
            "INSERT INTO photos VALUES(?,?,?,NULL,?,?)", (photo["id"], team, task, json.dumps(photo), jpeg)
        )

    @staticmethod
    def uploaded(db, team, photo_id, key):
        db.execute("UPDATE photos SET upload=? WHERE team=? AND id=?", (key, team, photo_id))

    @staticmethod
    def image(db, team, photo_id):
        row = db.execute("SELECT jpeg FROM photos WHERE team=? AND id=?", (team, photo_id)).fetchone()
        return row[0] if row else None

    @staticmethod
    def originals(db, team, keys):
        originals = {}
        for key in keys:
            row = db.execute("SELECT record FROM photos WHERE team=? AND upload=?", (team, key)).fetchone()
            if row:
                originals[key] = json.loads(row[0])
        return originals

    @staticmethod
    def remember(db, team, records):
        for message in records:
            body = "\n".join(message.get(k) or "" for k in ("text", "response"))
            for task in set(TASK_ID.findall(body)):
                db.execute(
                    """INSERT INTO messages VALUES(?,?,?,?,?) ON CONFLICT(team,task,id)
                    DO UPDATE SET updated=excluded.updated,record=excluded.record WHERE excluded.updated>messages.updated""",
                    (
                        team,
                        task,
                        message["message_id"],
                        message.get("updated_timestamp") or message.get("created_timestamp") or 0,
                        json.dumps(message),
                    ),
                )

    @staticmethod
    def messages(db, team, task):
        rows = db.execute("SELECT record FROM messages WHERE team=? AND task=?", (team, task))
        return [json.loads(row[0]) for row in rows]

    @staticmethod
    def overview(db, team, before):
        counts = {}
        for table in ("photos", "messages", "events"):
            counts[table] = db.execute(f"SELECT COUNT(*) FROM {table} WHERE team=?", (team,)).fetchone()[0]
        rows = db.execute(
            """SELECT rowid,record,upload,task FROM photos WHERE team=? AND rowid<? ORDER BY rowid DESC LIMIT 13""",
            (team, before or 2**63 - 1),
        ).fetchall()
        photos = [{**json.loads(record), "key": key, "task_id": task} for _, record, key, task in rows[:12]]
        return {"counts": counts, "photos": photos, "next": rows[11][0] if len(rows) > 12 else None}
