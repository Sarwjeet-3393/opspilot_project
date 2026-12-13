-- OpsPilot store (SQLite). The case log is append-only; every other view is derived from it.
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS cases (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    rowid INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    case_id TEXT NOT NULL,          -- '__global__' for clock and chaos events
    seq INTEGER NOT NULL,
    type TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    payload TEXT NOT NULL,          -- JSON
    created_at TEXT NOT NULL,       -- scenario clock time, ISO-8601 UTC
    UNIQUE (case_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_events_case ON events(case_id, seq);
CREATE INDEX IF NOT EXISTS idx_events_type ON events(type);

CREATE TRIGGER IF NOT EXISTS events_append_only_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_append_only_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;

-- Knowledge base with temporal superseding and full-text search.
CREATE TABLE IF NOT EXISTS knowledge_docs (
    id TEXT PRIMARY KEY,
    doc_type TEXT NOT NULL,         -- business_rule | product_doc | resolved_bug | prd | human_correction
    key TEXT,                       -- stable identity used for superseding
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    metadata TEXT NOT NULL DEFAULT '{}',
    is_active INTEGER NOT NULL DEFAULT 1,
    superseded_by TEXT,
    created_at TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(doc_id UNINDEXED, title, content, tokenize = 'porter');
CREATE VIRTUAL TABLE IF NOT EXISTS case_fts USING fts5(case_id UNINDEXED, text, tokenize = 'porter');
