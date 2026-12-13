"""Append-only event store. A case's state is always fold(events)."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

GLOBAL = "__global__"
SCHEMA = Path(__file__).resolve().parent / "db" / "schema.sql"


@dataclass(frozen=True)
class Event:
    rowid: int
    id: str
    case_id: str
    seq: int
    type: str
    actor_id: str
    actor_role: str
    payload: dict = field(hash=False)
    created_at: str

    def to_dict(self) -> dict:
        return {
            "rowid": self.rowid, "id": self.id, "case_id": self.case_id, "seq": self.seq, "type": self.type,
            "actor_id": self.actor_id, "actor_role": self.actor_role, "payload": self.payload, "created_at": self.created_at,
        }


class EventStore:
    def __init__(self, path: Path, now: Callable[[], str]):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._now = now
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA.read_text(encoding="utf-8"))
        self._listeners: list[Callable[[Event], None]] = []

    def set_clock(self, now: Callable[[], str]) -> None:
        self._now = now

    def subscribe(self, listener: Callable[[Event], None]) -> None:
        self._listeners.append(listener)

    # ---- cases -------------------------------------------------------------
    def create_case(self, title: str) -> str:
        with self._lock:
            count = self.conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
            case_id = f"CASE-{count + 1:03d}"
            self.conn.execute("INSERT INTO cases (id, title, created_at) VALUES (?, ?, ?)", (case_id, title, self._now()))
            return case_id

    def case_ids(self) -> list[str]:
        return [row[0] for row in self.conn.execute("SELECT id FROM cases ORDER BY created_at, id")]

    def case_exists(self, case_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM cases WHERE id = ?", (case_id,)).fetchone() is not None

    # ---- events ------------------------------------------------------------
    def append(self, case_id: str, type: str, payload: Optional[dict] = None, actor_id: str = "opspilot",
               actor_role: str = "system") -> Event:
        payload = payload or {}
        with self._lock:
            seq = self.conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM events WHERE case_id = ?", (case_id,)).fetchone()[0]
            event_id = uuid.uuid4().hex
            created_at = self._now()
            cursor = self.conn.execute(
                "INSERT INTO events (id, case_id, seq, type, actor_id, actor_role, payload, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (event_id, case_id, seq, type, actor_id, actor_role, json.dumps(payload, default=str), created_at),
            )
            event = Event(cursor.lastrowid, event_id, case_id, seq, type, actor_id, actor_role, payload, created_at)
        for listener in self._listeners:
            listener(event)
        return event

    def events(self, case_id: Optional[str] = None, after_rowid: int = 0, types: Optional[list[str]] = None) -> list[Event]:
        sql = "SELECT * FROM events WHERE rowid > ?"
        params: list[Any] = [after_rowid]
        if case_id is not None:
            sql += " AND case_id = ?"
            params.append(case_id)
        if types:
            sql += f" AND type IN ({','.join('?' * len(types))})"
            params.extend(types)
        sql += " ORDER BY rowid"
        with self._lock:
            rows = self.conn.execute(sql, params).fetchall()
        return [self._row(row) for row in rows]

    @staticmethod
    def _row(row: sqlite3.Row) -> Event:
        return Event(row["rowid"], row["id"], row["case_id"], row["seq"], row["type"], row["actor_id"], row["actor_role"],
                     json.loads(row["payload"]), row["created_at"])

    # ---- case full-text index (used for duplicate detection) -----------------
    def index_case_text(self, case_id: str, text: str) -> None:
        with self._lock:
            self.conn.execute("INSERT INTO case_fts (case_id, text) VALUES (?, ?)", (case_id, text))

    def search_cases(self, query: str, limit: int = 5) -> list[tuple[str, float]]:
        terms = _fts_terms(query)
        if not terms:
            return []
        with self._lock:
            rows = self.conn.execute(
                "SELECT case_id, bm25(case_fts) AS score FROM case_fts WHERE case_fts MATCH ? ORDER BY score LIMIT ?",
                (" OR ".join(terms), limit),
            ).fetchall()
        return [(row[0], row[1]) for row in rows]


STOPWORDS = set("the a an is are was were be to of and or for in on at with this that it its our we our you your "
                "please can could should would not no but from by as do does did have has had i me my they them".split())


def _fts_terms(text: str) -> list[str]:
    words = ["".join(ch for ch in token if ch.isalnum()) for token in text.lower().split()]
    return [f'"{word}"' for word in words if len(word) > 2 and word not in STOPWORDS][:24]
