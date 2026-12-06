"""SQLite-backed job queue and result store (durable, safe across threads/processes)."""
import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

PENDING, RUNNING, SUCCEEDED, FAILED = "pending", "running", "succeeded", "failed"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL,
    run_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    result TEXT,
    error TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_ready ON jobs(status, run_at);
"""


@dataclass
class Job:
    id: int
    name: str
    payload: Any
    status: str
    attempts: int
    max_attempts: int
    run_at: float
    started_at: Optional[float]
    finished_at: Optional[float]
    result: Any
    error: Optional[str]
    created_at: float


def _load(s):
    return None if s is None else json.loads(s)


class JobStore:
    def __init__(self, path: str = ":memory:", clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock
        self._local = threading.local()
        self._keepalive = None
        if path == ":memory:":
            # Share one in-memory DB between threads via a named shared-cache URI.
            self._uri = f"file:jobstore{id(self)}?mode=memory&cache=shared"
            self._keepalive = self._connect()
        else:
            self._uri = f"file:{path}"
        self._conn().executescript(_SCHEMA)

    def _connect(self):
        c = sqlite3.connect(self._uri, uri=True, timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        return c

    def _conn(self):
        c = getattr(self._local, "c", None)
        if c is None:
            c = self._local.c = self._connect()
        return c

    def enqueue(self, name: str, payload: Any = None, max_attempts: int = 3,
                delay: float = 0) -> int:
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        now = self.clock()
        cur = self._conn().execute(
            "INSERT INTO jobs(name,payload,status,max_attempts,run_at,created_at)"
            " VALUES(?,?,?,?,?,?)",
            (name, json.dumps(payload), PENDING, max_attempts, now + delay, now),
        )
        return cur.lastrowid

    def claim(self) -> Optional[Job]:
        """Atomically take the oldest due pending job and mark it running."""
        c, now = self._conn(), self.clock()
        c.execute("BEGIN IMMEDIATE")
        try:
            row = c.execute(
                "SELECT id FROM jobs WHERE status=? AND run_at<=? ORDER BY run_at, id LIMIT 1",
                (PENDING, now),
            ).fetchone()
            if row is not None:
                c.execute(
                    "UPDATE jobs SET status=?, attempts=attempts+1, started_at=? WHERE id=?",
                    (RUNNING, now, row["id"]),
                )
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        return None if row is None else self.get(row["id"])

    def mark_succeeded(self, job_id: int, result: Any) -> None:
        self._conn().execute(
            "UPDATE jobs SET status=?, result=?, error=NULL, finished_at=? WHERE id=?",
            (SUCCEEDED, json.dumps(result), self.clock(), job_id),
        )

    def mark_retry(self, job_id: int, error: str, run_at: float) -> None:
        self._conn().execute(
            "UPDATE jobs SET status=?, error=?, run_at=? WHERE id=?",
            (PENDING, error, run_at, job_id),
        )

    def mark_failed(self, job_id: int, error: str) -> None:
        self._conn().execute(
            "UPDATE jobs SET status=?, error=?, finished_at=? WHERE id=?",
            (FAILED, error, self.clock(), job_id),
        )

    def requeue_stale(self, timeout: float) -> int:
        """Recover jobs stuck 'running' (e.g. worker crashed) for longer than timeout."""
        now = self.clock()
        cur = self._conn().execute(
            "UPDATE jobs SET status=?, run_at=? WHERE status=? AND started_at<=?",
            (PENDING, now, RUNNING, now - timeout),
        )
        return cur.rowcount

    def get(self, job_id: int) -> Optional[Job]:
        r = self._conn().execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if r is None:
            return None
        d = dict(r)
        d["payload"], d["result"] = _load(d["payload"]), _load(d["result"])
        return Job(**d)

    def counts(self) -> dict:
        rows = self._conn().execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status")
        return {r["status"]: r["n"] for r in rows}
