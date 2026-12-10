"""Hash-chained audit log in SQLite.

Each row stores the SHA-256 of (previous hash + row content). Editing or deleting
any row breaks every hash after it, which verify() detects.

A chain alone cannot show that the newest rows were deleted (the shorter chain is
still valid). So the log also writes checkpoints, "id hash time" lines appended to a
separate file every `checkpoint_every` events and whenever checkpoint() is called.
check() verifies the chain and that every checkpoint still matches. In Phase 2 the
checkpoints should also go off the Gate machine (syslog or a remote log), because
someone who can edit both files could still truncate both.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import time
from pathlib import Path

GENESIS = "0" * 64
log = logging.getLogger("gate.audit")

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL    NOT NULL,
    client    TEXT    NOT NULL,
    kind      TEXT    NOT NULL,     -- read | write | unknown | alarm | approval
    function  INTEGER,
    tag       TEXT,
    value     TEXT,
    decision  TEXT    NOT NULL,     -- allowed | blocked | info
    check_    TEXT,                 -- type | rule | model | approval
    rule_id   TEXT,
    reason    TEXT,
    prev_hash TEXT    NOT NULL,
    hash      TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS tag_state (
    tag   TEXT PRIMARY KEY,
    value INTEGER,
    ts    REAL
);
"""

FIELDS = ("ts", "client", "kind", "function", "tag", "value", "decision", "check_", "rule_id", "reason")


def _digest(prev: str, row: dict) -> str:
    body = json.dumps([row[f] for f in FIELDS], separators=(",", ":"), default=str)
    return hashlib.sha256((prev + body).encode()).hexdigest()


class AuditLog:
    def __init__(self, path: str | Path, checkpoint_path: str | Path | None = None,
                 checkpoint_every: int = 50):
        path = Path(path)
        if checkpoint_path is None and str(path) != ":memory:":
            checkpoint_path = path.with_suffix(".checkpoints")
        self.checkpoint_path = Path(checkpoint_path) if checkpoint_path else None
        self.checkpoint_every = checkpoint_every
        self._since_checkpoint = 0
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), timeout=5)
        if str(path) != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")   # the dashboard reads while the Gate writes
        self.db.executescript(SCHEMA)
        row = self.db.execute("SELECT id, hash FROM events ORDER BY id DESC LIMIT 1").fetchone()
        self.last_id, self.last_hash = (row[0], row[1]) if row else (0, GENESIS)

    def record(self, client: str, kind: str, decision: str, *, function: int | None = None,
               tag: str | None = None, value=None, check: str = "", rule_id: str = "",
               reason: str = "") -> str:
        row = {"ts": round(time.time(), 6), "client": client, "kind": kind, "function": function,
               "tag": tag, "value": None if value is None else str(value), "decision": decision,
               "check_": check, "rule_id": rule_id, "reason": reason}
        h = _digest(self.last_hash, row)
        cur = self.db.execute(
            f"INSERT INTO events ({','.join(FIELDS)}, prev_hash, hash) VALUES ({','.join('?' * len(FIELDS))}, ?, ?)",
            [row[f] for f in FIELDS] + [self.last_hash, h])
        self.db.commit()
        self.last_hash, self.last_id = h, cur.lastrowid
        self._since_checkpoint += 1
        if self._since_checkpoint >= self.checkpoint_every:
            self.checkpoint()
        return h

    def checkpoint(self, force: bool = False) -> None:
        """Append the newest (id, hash) to the checkpoint file and the Gate's log
        (only if there are new events, unless force)."""
        if not self.checkpoint_path or self.last_id == 0 or (self._since_checkpoint == 0 and not force):
            return
        line = json.dumps({"id": self.last_id, "hash": self.last_hash, "ts": round(time.time(), 3)})
        with open(self.checkpoint_path, "a") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
        log.info("audit checkpoint %s", line)
        self._since_checkpoint = 0

    def update_state(self, state: dict[str, int]) -> None:
        now = time.time()
        self.db.executemany("INSERT OR REPLACE INTO tag_state VALUES (?, ?, ?)",
                            [(k, v, now) for k, v in state.items()])
        self.db.commit()

    def verify(self) -> tuple[bool, int | None]:
        """Return (ok, first_bad_id)."""
        prev = GENESIS
        cols = ",".join(FIELDS)
        for rid, *vals, prev_hash, h in self.db.execute(
                f"SELECT id, {cols}, prev_hash, hash FROM events ORDER BY id"):
            row = dict(zip(FIELDS, vals))
            if prev_hash != prev or _digest(prev, row) != h:
                return False, rid
            prev = h
        return True, None

    def check(self) -> tuple[bool, str]:
        """Verify the chain and every checkpoint. Returns (ok, message)."""
        ok, bad = self.verify()
        if not ok:
            return False, f"hash chain broken at event id {bad} (a row was edited or deleted)"
        n = 0
        if self.checkpoint_path and self.checkpoint_path.exists():
            for line in self.checkpoint_path.read_text().splitlines():
                if not line.strip():
                    continue
                try:
                    cp = json.loads(line)
                except json.JSONDecodeError:
                    return False, f"unreadable checkpoint line: {line[:60]}"
                row = self.db.execute("SELECT hash FROM events WHERE id=?", (cp["id"],)).fetchone()
                if row is None:
                    return False, (f"checkpoint says event {cp['id']} existed, but the log now ends at "
                                   f"{self.last_id}: the newest rows were deleted")
                if row[0] != cp["hash"]:
                    return False, f"event {cp['id']} does not match its checkpoint: the log was rewritten"
                n += 1
        return True, f"chain OK through event {self.last_id}; {n} checkpoint(s) match"

    def close(self) -> None:
        self.checkpoint()
        self.db.close()
