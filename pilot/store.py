import contextlib
import json
import os
import sqlite3
import time
from pathlib import Path

from .config import canonical


class BudgetExceeded(RuntimeError):
    pass


class Store:
    def __init__(self, path, budget):
        self.path, self.budget = Path(path), budget
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS records (
                    kind TEXT, key TEXT, body TEXT NOT NULL, PRIMARY KEY(kind,key));
                CREATE TABLE IF NOT EXISTS calls (
                    id INTEGER PRIMARY KEY, request_key TEXT, stage TEXT, role TEXT,
                    request TEXT, status TEXT, charge REAL NOT NULL, reserved REAL NOT NULL,
                    response TEXT, error TEXT, usage_known INTEGER DEFAULT 0,
                    created REAL, finished REAL);
                CREATE INDEX IF NOT EXISTS calls_key ON calls(request_key,status);
            """)
        self.put_once("meta", "started", self.get("meta", "started") or time.time())

    def connect(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    def get(self, kind, key):
        with contextlib.closing(self.connect()) as db:
            row = db.execute("SELECT body FROM records WHERE kind=? AND key=?", (kind, key)).fetchone()
        return json.loads(row[0]) if row else None

    def records(self, kind):
        with contextlib.closing(self.connect()) as db:
            return {row["key"]: json.loads(row["body"]) for row in
                    db.execute("SELECT key,body FROM records WHERE kind=? ORDER BY key", (kind,))}

    def put_once(self, kind, key, body):
        text = canonical(body)
        with contextlib.closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT body FROM records WHERE kind=? AND key=?", (kind, key)).fetchone()
            if old and old[0] != text:
                db.rollback()
                raise ValueError(f"Immutable record changed: {kind}/{key}")
            db.execute("INSERT OR IGNORE INTO records VALUES (?,?,?)", (kind, key, text))
            db.commit()

    def set_status(self, body):
        with contextlib.closing(self.connect()) as db:
            db.execute("INSERT OR REPLACE INTO records VALUES ('meta','status',?)", (canonical(body),))

    def cached_response(self, key):
        with contextlib.closing(self.connect()) as db:
            row = db.execute("SELECT response FROM calls WHERE request_key=? AND status='success' ORDER BY id DESC LIMIT 1", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def reserve(self, key, stage, role, payload, amount):
        if amount < 0:
            raise ValueError("Negative reservation")
        with contextlib.closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            total, count = db.execute("SELECT COALESCE(SUM(charge),0),COUNT(*) FROM calls").fetchone()
            stage_total = db.execute("SELECT COALESCE(SUM(charge),0) FROM calls WHERE stage=?", (stage,)).fetchone()[0]
            elapsed = time.time() - self.get("meta", "started")
            if (total + amount > self.budget["operating_cny"] + 1e-10 or
                    total + amount > self.budget["hard_cny"] + 1e-10 or
                    stage_total + amount > self.budget["stages"][stage] + 1e-10 or
                    count >= self.budget["max_requests"] or elapsed >= self.budget["max_hours"] * 3600):
                db.rollback()
                raise BudgetExceeded("Budget, stage, request-count, or 48-hour limit reached")
            cursor = db.execute("INSERT INTO calls(request_key,stage,role,request,status,charge,reserved,created) VALUES (?,?,?,?,?,?,?,?)",
                                (key, stage, role, canonical(payload), "pending", amount, amount, time.time()))
            db.commit()
            return cursor.lastrowid

    def settle(self, call_id, response=None, charge=None, error=None):
        with contextlib.closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM calls WHERE id=?", (call_id,)).fetchone()
            if row is None or row["status"] != "pending":
                db.rollback()
                raise ValueError("Call is not pending")
            cost = row["reserved"] if charge is None else charge
            db.execute("UPDATE calls SET status=?,charge=?,response=?,error=?,usage_known=?,finished=? WHERE id=?",
                       ("success" if response is not None and error is None else "unknown", cost,
                        canonical(response) if response is not None else None, error,
                        int(charge is not None), time.time(), call_id))
            db.commit()

    def recover_pending(self):
        # A crashed request may have been billed. Keep its reservation; never assume free.
        with contextlib.closing(self.connect()) as db:
            db.execute("UPDATE calls SET status='unknown',error='interrupted_before_settlement',finished=? WHERE status='pending'", (time.time(),))

    def attempt_errors(self, request_key):
        with contextlib.closing(self.connect()) as db:
            return [r["error"] for r in db.execute(
                "SELECT error FROM calls WHERE request_key=? ORDER BY id", (request_key,))]

    def calls(self):
        with contextlib.closing(self.connect()) as db:
            return [dict(row) for row in db.execute("SELECT * FROM calls ORDER BY id")]


@contextlib.contextmanager
def run_lock(directory):
    """OS-released exclusive lock: prevents two schedulers spending the same budget."""
    path = Path(directory) / ".run.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if path.stat().st_size == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)
