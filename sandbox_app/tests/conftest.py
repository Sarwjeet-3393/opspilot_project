import sqlite3

import pytest

from app.db import apply_migrations


@pytest.fixture()
def db_path(tmp_path):
    path = tmp_path / "test.db"
    conn = sqlite3.connect(str(path))
    apply_migrations(conn)
    conn.execute("INSERT INTO branches (id, name) VALUES (1, 'Mumbai'), (2, 'Pune')")
    conn.execute("INSERT INTO loans VALUES ('L1', 1, 'C1', 500000), ('L2', 2, 'C2', 300000)")
    conn.commit()
    conn.close()
    return path


@pytest.fixture()
def conn(db_path):
    connection = sqlite3.connect(str(db_path))
    yield connection
    connection.close()
