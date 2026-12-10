"""Approval queue in SQLite: the contract between the Gate and any approval front-end.

The Gate (QueueApprover) inserts a `pending` row and waits. Any front-end (the CLI in
gate/approval/cli.py, the Telegram bot T3.2, the dashboard T3.1) lists pending rows and
calls decide(). The Gate sees the new status and continues. No answer before `expires`
means deny: the Gate marks the row `expired`.

Table `approvals` (data/approvals.sqlite by default):
    id          INTEGER  request number
    created     REAL     unix time the Gate asked
    expires     REAL     unix time after which the answer no longer counts
    client      TEXT     who sent the command (ip:port or opcua:ip:port)
    changes     TEXT     JSON {tag: value} the command wants to write
    current     TEXT     JSON {tag: value} plant state when asked
    prediction  TEXT     what the process model expects if it goes ahead
    status      TEXT     pending | approved | denied | expired
    decided_by  TEXT     who answered (CLI user, Telegram user id, ...)
    decided_at  REAL
    note        TEXT

Security: anyone who can write this file can approve. Keep data/ readable only by the
Gate's user (the Gate sets 0600 on the file) and have every front-end check who is
answering (the Telegram bot must accept only allow-listed user ids). The Gate also
re-checks rules and the model on fresh plant state after an approval.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from gate.approval.base import ApprovalRequest

log = logging.getLogger("gate.approval")

SCHEMA = """
CREATE TABLE IF NOT EXISTS approvals (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created    REAL NOT NULL,
    expires    REAL NOT NULL,
    client     TEXT NOT NULL,
    changes    TEXT NOT NULL,
    current    TEXT NOT NULL,
    prediction TEXT NOT NULL DEFAULT '',
    status     TEXT NOT NULL DEFAULT 'pending',
    decided_by TEXT,
    decided_at REAL,
    note       TEXT
);
CREATE INDEX IF NOT EXISTS approvals_status ON approvals(status);
"""


@dataclass
class Approval:
    id: int
    created: float
    expires: float
    client: str
    changes: dict
    current: dict
    prediction: str
    status: str
    decided_by: str | None
    decided_at: float | None
    note: str | None


class ApprovalQueue:
    def __init__(self, path: str | Path):
        path = Path(path)
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                path.touch(mode=0o600)
        self.path = path
        self.db = sqlite3.connect(str(path), timeout=5, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def submit(self, req: ApprovalRequest, timeout: float) -> int:
        now = time.time()
        cur = self.db.execute(
            "INSERT INTO approvals (created, expires, client, changes, current, prediction) "
            "VALUES (?,?,?,?,?,?)",
            (now, now + timeout, req.client, json.dumps(req.changes), json.dumps(req.current), req.prediction))
        return cur.lastrowid

    def get(self, rid: int) -> Approval | None:
        row = self.db.execute("SELECT * FROM approvals WHERE id=?", (rid,)).fetchone()
        return _row(row) if row else None

    def pending(self) -> list[Approval]:
        rows = self.db.execute("SELECT * FROM approvals WHERE status='pending' AND expires > ? ORDER BY id",
                               (time.time(),)).fetchall()
        return [_row(r) for r in rows]

    def recent(self, limit: int = 20) -> list[Approval]:
        return [_row(r) for r in self.db.execute("SELECT * FROM approvals ORDER BY id DESC LIMIT ?", (limit,))]

    def decide(self, rid: int, approve: bool, by: str, note: str = "") -> bool:
        """Answer a request. False if it is unknown, already answered or expired."""
        cur = self.db.execute(
            "UPDATE approvals SET status=?, decided_by=?, decided_at=?, note=? "
            "WHERE id=? AND status='pending' AND expires > ?",
            ("approved" if approve else "denied", by, time.time(), note, rid, time.time()))
        return cur.rowcount == 1

    def expire(self, rid: int) -> None:
        self.db.execute("UPDATE approvals SET status='expired', decided_at=? WHERE id=? AND status='pending'",
                        (time.time(), rid))

    def close(self) -> None:
        self.db.close()


def _row(r) -> Approval:
    return Approval(r[0], r[1], r[2], r[3], json.loads(r[4]), json.loads(r[5]), r[6], r[7], r[8], r[9], r[10])


class QueueApprover:
    """Approver that waits for an answer in the approvals table."""

    def __init__(self, queue: ApprovalQueue, timeout: float = 60.0, poll_s: float = 0.25):
        self.queue, self.timeout, self.poll_s = queue, timeout, poll_s

    async def request(self, req: ApprovalRequest) -> bool:
        rid = self.queue.submit(req, self.timeout)
        log.warning("approval #%d needed: %s from %s (%s)", rid, req.changes, req.client, req.prediction)
        try:
            while True:
                a = self.queue.get(rid)
                if a.status != "pending":
                    log.warning("approval #%d %s by %s", rid, a.status, a.decided_by)
                    return a.status == "approved"
                if time.time() >= a.expires:
                    self.queue.expire(rid)
                    return False
                await asyncio.sleep(self.poll_s)
        except asyncio.CancelledError:      # outer timeout in approval.base.ask()
            self.queue.expire(rid)
            raise

