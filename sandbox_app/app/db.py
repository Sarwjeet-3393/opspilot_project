import sqlite3
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = REPO_ROOT / "data" / "sandbox.db"
MIGRATIONS = REPO_ROOT / "migrations"


def connect(path=None, **kwargs) -> sqlite3.Connection:
    return sqlite3.connect(str(path or DEFAULT_DB), **kwargs)


def apply_migrations(conn: sqlite3.Connection) -> None:
    for migration in sorted(MIGRATIONS.glob("*.sql")):
        conn.executescript(migration.read_text(encoding="utf-8"))
    conn.commit()
