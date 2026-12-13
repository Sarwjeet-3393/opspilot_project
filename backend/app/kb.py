"""Knowledge base: full-text retrieval over active docs, temporal superseding, human corrections."""
from __future__ import annotations

import json
import uuid
from typing import Optional

from .config import KB_SEED
from .events import EventStore, _fts_terms


class KnowledgeBase:
    def __init__(self, store: EventStore):
        self.store = store
        self.conn = store.conn
        self.lock = store._lock

    def seed_if_empty(self) -> None:
        if self.conn.execute("SELECT COUNT(*) FROM knowledge_docs").fetchone()[0]:
            return
        for doc in json.loads(KB_SEED.read_text(encoding="utf-8")):
            self.add(doc["doc_type"], doc["title"], doc["content"], key=doc.get("key"), metadata=doc.get("metadata", {}))

    def add(self, doc_type: str, title: str, content: str, key: Optional[str] = None, metadata: Optional[dict] = None) -> str:
        """Insert a document. A new active doc with the same key supersedes the previous one."""
        doc_id = f"KB-{uuid.uuid4().hex[:8]}"
        with self.lock:
            if key:
                for (old_id,) in self.conn.execute(
                    "SELECT id FROM knowledge_docs WHERE key = ? AND doc_type = ? AND is_active = 1", (key, doc_type)
                ).fetchall():
                    self.conn.execute("UPDATE knowledge_docs SET is_active = 0, superseded_by = ? WHERE id = ?", (doc_id, old_id))
            self.conn.execute(
                "INSERT INTO knowledge_docs (id, doc_type, key, title, content, metadata, is_active, created_at) VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
                (doc_id, doc_type, key, title, content, json.dumps(metadata or {}), self.store._now()),
            )
            self.conn.execute("INSERT INTO kb_fts (doc_id, title, content) VALUES (?, ?, ?)", (doc_id, title, content))
        return doc_id

    def search(self, query: str, limit: int = 5, include_inactive: bool = False, doc_types: Optional[list] = None) -> list[dict]:
        terms = _fts_terms(query)
        if not terms:
            return []
        sql = (
            "SELECT d.id, d.doc_type, d.key, d.title, d.content, d.metadata, d.is_active, d.superseded_by, bm25(kb_fts) AS score "
            "FROM kb_fts JOIN knowledge_docs d ON d.id = kb_fts.doc_id WHERE kb_fts MATCH ?"
        )
        params: list = [" OR ".join(terms)]
        if not include_inactive:
            sql += " AND d.is_active = 1"
        if doc_types:
            sql += f" AND d.doc_type IN ({','.join('?' * len(doc_types))})"
            params.extend(doc_types)
        sql += " ORDER BY CASE d.doc_type WHEN 'human_correction' THEN 0 ELSE 1 END, score LIMIT ?"
        params.append(limit)
        with self.lock:
            rows = self.conn.execute(sql, params).fetchall()
        return [
            {"id": r[0], "doc_type": r[1], "key": r[2], "title": r[3], "content": r[4], "metadata": json.loads(r[5]),
             "is_active": bool(r[6]), "superseded_by": r[7], "score": round(r[8], 3)}
            for r in rows
        ]

    def get(self, doc_id: str) -> Optional[dict]:
        row = self.conn.execute("SELECT id, doc_type, key, title, content, metadata, is_active FROM knowledge_docs WHERE id = ?", (doc_id,)).fetchone()
        if not row:
            return None
        return {"id": row[0], "doc_type": row[1], "key": row[2], "title": row[3], "content": row[4], "metadata": json.loads(row[5]), "is_active": bool(row[6])}

    def all(self) -> list[dict]:
        rows = self.conn.execute("SELECT id, doc_type, key, title, is_active, superseded_by, created_at FROM knowledge_docs ORDER BY created_at").fetchall()
        return [dict(zip(["id", "doc_type", "key", "title", "is_active", "superseded_by", "created_at"], r)) for r in rows]

    def corrections_for(self, text: str, limit: int = 3) -> list[dict]:
        return self.search(text, limit=limit, doc_types=["human_correction"])
