"""Each transition and its audit event commit in one SQLite transaction."""

import json
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .plan import digest, encode, label, parse, required

_SCHEMA = (
    "CREATE TABLE tasks (name TEXT PRIMARY KEY, spec TEXT NOT NULL, latest TEXT)",
    """CREATE TABLE attempts (
        id TEXT PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks(name),
        request TEXT NOT NULL, state TEXT NOT NULL, result TEXT, receipt TEXT, reason TEXT
    )""",
    """CREATE TABLE events (
        seq INTEGER PRIMARY KEY, time TEXT NOT NULL, task TEXT NOT NULL,
        attempt TEXT NOT NULL, state TEXT NOT NULL, note TEXT
    )""",
)


def _event(db, task, attempt, state, note=None):
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    db.execute("INSERT INTO events VALUES (NULL,?,?,?,?,?)", (now, task, attempt, state, note))


def _verify(row):
    payload = dict(request=json.loads(row["request"]), result=row["result"])
    if digest(payload) != row["receipt"]:
        raise ValueError("receipt mismatch")


def _snapshot(db):
    rows = db.execute("""
        SELECT t.name, t.spec, t.latest, a.state, a.receipt, a.reason
        FROM tasks t LEFT JOIN attempts a ON t.latest=a.id ORDER BY t.rowid
    """).fetchall()
    accepted = {r["name"] for r in rows if r["state"] == "accepted"}
    for row in rows:
        task = json.loads(row["spec"])
        waiting = [n for n in task["needs"] if n not in accepted]
        state = row["state"]
        if state in (None, "rejected", "unsent"):
            state = "blocked" if waiting else "ready"
        yield task, row, state, waiting


class Queue:
    def __init__(self, path):
        self.path = Path(path).resolve()

    @contextmanager
    def _open(self, *, write=False, create=False):
        uri = self.path.as_uri() + ("?mode=rwc" if create else "?mode=rw")
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db

    def load(self, raw):
        plan = parse(raw)
        specs = [(task["id"], encode(task)) for task in plan]
        with self._open(write=True, create=True) as db:
            tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if tables:
                if {row[0] for row in tables} != {"tasks", "attempts", "events"}:
                    raise ValueError("use a new database for this plan")
                existing = db.execute("SELECT name, spec FROM tasks ORDER BY rowid")
                if [tuple(r) for r in existing] != specs:
                    raise ValueError("plan changed, choose a new database")
            else:
                for statement in _SCHEMA:
                    db.execute(statement)
                db.executemany("INSERT INTO tasks(name,spec) VALUES (?,?)", specs)
        return digest(plan)

    def status(self, *, details=False):
        with self._open() as db:
            return [
                dict(id=t["id"], lane=t["lane"], state=state, waiting=waiting,
                     attempt=r["latest"], receipt=r["receipt"], **({"spec": t} if details else {}))
                for t, r, state, waiting in _snapshot(db)
            ]

    def claim(self, worker, lane="default", *, adapter=None):
        label(worker)
        label(lane)
        with self._open(write=True) as db:
            for task, row, state, _ in _snapshot(db):
                if state != "ready" or task["lane"] != lane:
                    continue
                inputs = {}
                for name in task["needs"]:
                    parent = self._current(db, name)
                    _verify(parent)
                    inputs[name] = dict(result=parent["result"], receipt=parent["receipt"])
                token = uuid.uuid4().hex
                feedback = row["reason"] if row["state"] == "rejected" else None
                if row["state"] == "unsent":
                    previous = self._current(db, task["id"])
                    feedback = json.loads(previous["request"])["feedback"]
                request = dict(task=task, attempt=token, worker=worker,
                               inputs=inputs, feedback=feedback)
                if adapter is not None:
                    request["adapter"] = adapter
                db.execute(
                    "INSERT INTO attempts(id, task, request, state) VALUES (?,?,?,'running')",
                    (token, task["id"], encode(request)),
                )
                db.execute("UPDATE tasks SET latest=? WHERE name=?", (token, task["id"]))
                _event(db, task["id"], token, "running", worker)
                return request
        return None

    @staticmethod
    def _current(db, name):
        row = db.execute(
            "SELECT a.* FROM attempts a JOIN tasks t ON t.latest=a.id WHERE t.name=?",
            (label(name),),
        ).fetchone()
        if row is None:
            raise ValueError(f"{name} has no attempt")
        return row

    def show(self, name):
        with self._open() as db:
            row = dict(self._current(db, name))
            row["request"] = json.loads(row["request"])
            return row

    def history(self):
        with self._open() as db:
            return [dict(row) for row in db.execute("SELECT * FROM events ORDER BY seq")]

    def _change(self, name, key, before, after, *, result=None, reason=None):
        with self._open(write=True) as db:
            row = self._current(db, name)
            expected = row["receipt"] if before == "review" else row["id"]
            if row["state"] != before or not expected or key != expected:
                raise ValueError(f"{name} needs state {before} and its current exact identifier")
            receipt = row["receipt"]
            if after == "review":
                required(result)
                if len(result.encode("utf-8")) > 65536:
                    raise ValueError("result exceeds 64 KiB")
                receipt = digest(dict(request=json.loads(row["request"]), result=result))
            if after in ("accepted", "rejected"):
                result = row["result"]
                _verify(row)
            db.execute(
                "UPDATE attempts SET state=?, result=?, receipt=?, reason=? WHERE id=?",
                (after, result, receipt, reason, row["id"]),
            )
            _event(db, name, row["id"], after, reason or receipt)
            return receipt

    def submit(self, name, attempt, result):
        return self._change(name, attempt, "running", "review", result=result)

    def hold(self, name, attempt, reason):
        self._change(name, attempt, "running", "uncertain", reason=required(reason))

    def recover(self, name, attempt, result, evidence):
        return self._change(name, attempt, "uncertain", "review",
                            result=result, reason=required(evidence))

    def confirm_unsent(self, name, attempt, evidence):
        self._change(name, attempt, "uncertain", "unsent", reason=required(evidence))

    def accept(self, name, receipt):
        self._change(name, receipt, "review", "accepted")

    def reject(self, name, receipt, reason):
        self._change(name, receipt, "review", "rejected", reason=required(reason))
