"""Opening a participant's SQLite file and applying migrations.

Shared by both halves: one participant = one file, holding both sides' tables
(each side writes its own migrations, decision 0016). Neither side reads the other's
tables; this module only creates them.

Migrations are numbered SQL files in migrations/ (0001_*.sql, 0002_*.sql, ...), applied in
order, each in its own transaction, and recorded in schema_migrations. Never edit a migration
that has been merged; add a new one.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from src import clock

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


def to_db_time(at: datetime) -> str:
    """The one way timestamps are written: UTC ISO-8601 text, so text comparison = time order."""
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return at.astimezone(timezone.utc).isoformat(timespec="microseconds")


def from_db_time(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _migration_files(migrations_dir: Path) -> list[tuple[int, Path]]:
    found: list[tuple[int, Path]] = []
    for path in sorted(migrations_dir.glob("*.sql")):
        m = _NAME.match(path.name)
        if not m:
            raise ValueError(f"migration file name must look like 0001_short_name.sql: {path.name}")
        found.append((int(m.group(1)), path))
    versions = [v for v, _ in found]
    if len(versions) != len(set(versions)):
        raise ValueError(f"two migrations share a number in {migrations_dir}; renumber one")
    return found


def apply_migrations(conn: sqlite3.Connection, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply every migration not yet recorded in this file. Returns the names applied."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    conn.commit()
    done = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
    applied: list[str] = []
    for version, path in _migration_files(migrations_dir):
        if version in done:
            continue
        sql = path.read_text(encoding="utf-8")
        name = path.name.replace("'", "''")
        at = to_db_time(clock.now())
        try:
            # executescript commits first, then runs the script; BEGIN/COMMIT make it all-or-nothing.
            conn.executescript(
                f"BEGIN;\n{sql}\n;"
                f"INSERT INTO schema_migrations (version, name, applied_at) VALUES ({version}, '{name}', '{at}');\n"
                "COMMIT;"
            )
        except sqlite3.Error:
            if conn.in_transaction:
                conn.rollback()
            raise
        applied.append(path.name)
    return applied


BUSY_TIMEOUT_MS = 10_000


def connect(path: str | Path) -> sqlite3.Connection:
    """Open a SQLite file with foreign keys on and rows readable by column name.

    Both sides share each participant's file (PR review, B), so:
    - WAL journal mode: readers never block the writer and the writer never blocks readers. It is stored
      in the file, so setting it on every open is a cheap no-op after the first. It adds <file>-wal and
      <file>-shm next to the database; delete_participant removes them too.
    - busy_timeout: a writer that finds the write lock taken waits up to 10 s instead of failing at once.
    """
    conn = sqlite3.connect(str(path), timeout=BUSY_TIMEOUT_MS / 1000)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def write_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """BEGIN IMMEDIATE ... COMMIT (rollback on error).

    Takes SQLite's write lock at the start, so no other connection or process can write between what this
    transaction reads and what it writes. Read-then-write code re-reads the rows it changes INSIDE this
    block: never write from a copy read before it (e.g. before waiting on an LLM call). A second writer
    waits for the connection's busy timeout (Python's default is 5 seconds).
    """
    if conn.in_transaction:
        raise RuntimeError("write_transaction: a transaction is already open on this connection")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def open_participant_db(path: str | Path, migrations_dir: Path = MIGRATIONS_DIR) -> sqlite3.Connection:
    """Open (creating if needed) one participant's file and bring its schema up to date."""
    conn = connect(path)
    apply_migrations(conn, migrations_dir)
    return conn
