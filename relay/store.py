"""SQLite job queue with transactional claims and lease-token fencing."""

import hashlib
import json
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import ROUTE_VERSIONS

STATUSES = ("queued", "running", "done", "needs_review")


class IdempotencyConflict(Exception):
    """The idempotency key already belongs to another request."""


@dataclass(frozen=True)
class Claim:
    id: str
    text: str
    attempt: int
    token: str
    route_version: str


@dataclass(frozen=True)
class Event:
    kind: str
    provider: str | None = None
    elapsed_ms: float | None = None
    reason: str | None = None


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS tickets (
                    id TEXT PRIMARY KEY,
                    idem_digest TEXT NOT NULL UNIQUE,
                    input_digest TEXT NOT NULL,
                    text TEXT,
                    route_version TEXT NOT NULL,
                    status TEXT NOT NULL
                        CHECK(status IN ('queued', 'running', 'done', 'needs_review')),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    available_at REAL NOT NULL,
                    lease_until REAL,
                    lease_token TEXT,
                    result TEXT,
                    reason TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ticket_claim_idx
                    ON tickets(status, available_at, lease_until, created_at);
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY,
                    ticket_id TEXT NOT NULL REFERENCES tickets(id),
                    kind TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    provider TEXT,
                    elapsed_ms REAL,
                    reason TEXT,
                    at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS event_ticket_idx ON events(ticket_id, sequence);
                CREATE TABLE IF NOT EXISTS route_changes (
                    sequence INTEGER PRIMARY KEY,
                    route_version TEXT NOT NULL,
                    source TEXT NOT NULL CHECK(source IN ('promotion', 'rollback')),
                    report_sha256 TEXT,
                    at REAL NOT NULL
                );
                """
            )

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, isolation_level=None, timeout=5.0)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.rollback()
                raise
            else:
                db.commit()

    @staticmethod
    def _record(
        db: sqlite3.Connection, ticket_id: str, attempt: int, event: Event, now: float
    ) -> None:
        db.execute(
            """INSERT INTO events(ticket_id,kind,attempt,provider,elapsed_ms,reason,at)
               VALUES (?,?,?,?,?,?,?)""",
            (ticket_id, event.kind, attempt, event.provider, event.elapsed_ms, event.reason, now),
        )

    @staticmethod
    def _public(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "status": row["status"],
            "attempts": row["attempts"],
            "route_version": row["route_version"],
            "result": json.loads(row["result"]) if row["result"] else None,
            "reason": row["reason"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _active_route(db: sqlite3.Connection, default: str) -> dict[str, Any]:
        row = db.execute(
            """SELECT route_version,source,report_sha256,at FROM route_changes
               ORDER BY sequence DESC LIMIT 1"""
        ).fetchone()
        return dict(row) if row else {
            "route_version": default, "source": "configured_default", "report_sha256": None, "at": None
        }

    def active_route(self, default: str) -> dict[str, Any]:
        with self.connect() as db:
            return self._active_route(db, default)

    def update_route(self, route_version: str, source: str, report_sha256: str | None) -> dict[str, Any]:
        if route_version not in ROUTE_VERSIONS:
            raise ValueError("Unknown route version")
        with self.write() as db:
            now = time.time()
            db.execute(
                "INSERT INTO route_changes(route_version,source,report_sha256,at) VALUES (?,?,?,?)",
                (route_version, source, report_sha256, now),
            )
            return self._active_route(db, route_version)

    def submit(self, key: str, text: str, route_version: str = "stable-v1") -> dict[str, Any]:
        key_hash = hashlib.sha256(key.encode()).hexdigest()
        text_hash = hashlib.sha256(text.encode()).hexdigest()
        with self.write() as db:
            now = time.time()
            row = db.execute("SELECT * FROM tickets WHERE idem_digest = ?", (key_hash,)).fetchone()
            if row:
                if row["input_digest"] != text_hash:
                    raise IdempotencyConflict
                return self._public(row)
            effective_route = self._active_route(db, route_version)["route_version"]
            ticket_id = str(uuid.uuid4())
            db.execute(
                """INSERT INTO tickets(id,idem_digest,input_digest,text,route_version,status,
                   available_at,created_at,updated_at) VALUES (?,?,?,?,?,'queued',?,?,?)""",
                (ticket_id, key_hash, text_hash, text, effective_route, now, now, now),
            )
            self._record(db, ticket_id, 0, Event("queued"), now)
            return self._public(db.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone())

    def get(self, ticket_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
            return self._public(row) if row else None

    def events(self, ticket_id: str) -> list[dict[str, Any]] | None:
        with self.connect() as db:
            if not db.execute("SELECT 1 FROM tickets WHERE id=?", (ticket_id,)).fetchone():
                return None
            return [
                dict(row)
                for row in db.execute(
                    """SELECT e.kind,e.attempt,e.provider,e.elapsed_ms,e.reason,e.at,t.route_version
                       FROM events e JOIN tickets t ON e.ticket_id=t.id
                       WHERE e.ticket_id=? ORDER BY e.sequence""",
                    (ticket_id,),
                )
            ]

    def metrics(self) -> dict[str, dict[str, int]]:
        with self.connect() as db:
            db.execute("BEGIN")
            tickets = dict(db.execute("SELECT status,count(*) FROM tickets GROUP BY status"))
            events = dict(db.execute("SELECT kind,count(*) FROM events GROUP BY kind"))
        return {"tickets": {status: tickets.get(status, 0) for status in STATUSES}, "events": events}

    def claim(self, lease_seconds: float, max_attempts: int) -> Claim | None:
        with self.write() as db:
            now = time.time()
            # A worker may die during its last attempt. Sweep at most one batch, keeping
            # terminalization atomic with the trace and not reviving fenced work.
            expired = db.execute(
                """SELECT id,attempts FROM tickets WHERE attempts>=? AND
                   ((status='running' AND lease_until<=?) OR (status='queued' AND available_at<=?))
                   ORDER BY updated_at LIMIT 100""",
                (max_attempts, now, now),
            ).fetchall()
            for row in expired:
                db.execute(
                    """UPDATE tickets SET status='needs_review',reason='attempts_exhausted',
                       lease_until=NULL,lease_token=NULL,text=NULL,updated_at=? WHERE id=?""",
                    (now, row["id"]),
                )
                self._record(
                    db, row["id"], row["attempts"],
                    Event("needs_review", reason="attempts_exhausted"), now,
                )

            row = db.execute(
                """SELECT id,text,status,attempts,route_version FROM tickets WHERE attempts<? AND
                   ((status='queued' AND available_at<=?) OR (status='running' AND lease_until<=?))
                   ORDER BY created_at,id LIMIT 1""",
                (max_attempts, now, now),
            ).fetchone()
            if not row:
                return None
            token = uuid.uuid4().hex
            attempt = row["attempts"] + 1
            if row["status"] == "running":
                self._record(db, row["id"], row["attempts"], Event("lease_expired"), now)
            db.execute(
                """UPDATE tickets SET status='running',attempts=?,lease_until=?,lease_token=?,
                   updated_at=? WHERE id=?""",
                (attempt, now + lease_seconds, token, now, row["id"]),
            )
            self._record(db, row["id"], attempt, Event("claimed"), now)
            return Claim(row["id"], row["text"], attempt, token, row["route_version"])

    def complete(
        self,
        claim: Claim,
        status: str,
        events: list[Event],
        *,
        result: dict[str, Any] | None = None,
        reason: str | None = None,
        retry_after: float = 0.0,
    ) -> bool:
        if status not in {"queued", "done", "needs_review"}:
            raise ValueError("Invalid completion status")
        with self.write() as db:
            now = time.time()
            changed = db.execute(
                """UPDATE tickets SET status=?,available_at=?,lease_token=NULL,lease_until=NULL,
                   result=?,reason=?,updated_at=?,text=CASE WHEN ?='queued' THEN text ELSE NULL END
                   WHERE id=? AND status='running' AND lease_token=? AND lease_until>?""",
                (
                    status, now + retry_after, json.dumps(result) if result else None, reason,
                    now, status, claim.id, claim.token, now,
                ),
            ).rowcount
            if not changed:
                return False
            for event in events:
                self._record(db, claim.id, claim.attempt, event, now)
            kind = "retry_scheduled" if status == "queued" else status
            self._record(db, claim.id, claim.attempt, Event(kind, reason=reason), now)
            return True
