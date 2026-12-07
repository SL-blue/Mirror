"""The study registry: who consented, who withdrew, and when their data was deleted (Person B).

It lives in its own SQLite file (data/registry.sqlite by default; MIRROR_REGISTRY_PATH overrides it),
outside every participant file, because withdrawing deletes the participant's file and the deletion
itself must still be on record. It holds no study content: no messages, beliefs or ratings.

Schema: migrations/registry/ (applied here, never by the participant migration runner).
Every timestamp comes from src.clock.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from src import clock, db, settings

MIGRATIONS_DIR = db.MIGRATIONS_DIR / "registry"
DEFAULT_PATH = Path("data") / "registry.sqlite"


class RegistryError(ValueError):
    pass


@dataclass(frozen=True)
class RegistryRow:
    participant_id: str
    consent_version: str
    consented_at: datetime
    withdrawn_at: datetime | None
    data_deleted_at: datetime | None
    export_made_at: datetime | None = None


def registry_path(override: str | Path | None = None) -> Path:
    return Path(override or settings.get("MIRROR_REGISTRY_PATH") or DEFAULT_PATH)


def open_registry(path: str | Path | None = None) -> sqlite3.Connection:
    """Open (creating if needed) the registry file and bring its schema up to date."""
    p = registry_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = db.connect(p)
    db.apply_migrations(conn, MIGRATIONS_DIR)
    return conn


def _row(r: sqlite3.Row | None) -> RegistryRow | None:
    if r is None:
        return None
    t = lambda v: db.from_db_time(v) if v else None
    return RegistryRow(r["participant_id"], r["consent_version"], t(r["consented_at"]),
                       t(r["withdrawn_at"]), t(r["data_deleted_at"]), t(r["export_made_at"]))


def get(conn: sqlite3.Connection, participant_id: str) -> RegistryRow | None:
    return _row(conn.execute("SELECT * FROM registry WHERE participant_id = ?", (participant_id,)).fetchone())


def record_consent(conn: sqlite3.Connection, participant_id: str, consent_version: str) -> RegistryRow:
    """A participant accepted the consent text. Refuses a second consent for the same id."""
    with db.write_transaction(conn):
        if conn.execute("SELECT 1 FROM registry WHERE participant_id = ?", (participant_id,)).fetchone():
            raise RegistryError(f"{participant_id} is already in the registry")
        conn.execute("INSERT INTO registry (participant_id, consent_version, consented_at) VALUES (?, ?, ?)",
                     (participant_id, consent_version, db.to_db_time(clock.now())))
    return get(conn, participant_id)


def record_withdrawal(conn: sqlite3.Connection, participant_id: str) -> RegistryRow:
    """The participant withdrew. Idempotent: a second call keeps the first time."""
    with db.write_transaction(conn):
        row = _row(conn.execute("SELECT * FROM registry WHERE participant_id = ?", (participant_id,)).fetchone())
        if row is None:
            raise RegistryError(f"{participant_id} never consented")
        if row.withdrawn_at is None:
            conn.execute("UPDATE registry SET withdrawn_at = ? WHERE participant_id = ?",
                         (db.to_db_time(clock.now()), participant_id))
    return get(conn, participant_id)


def record_deletion(conn: sqlite3.Connection, participant_id: str) -> RegistryRow:
    """The participant's file was deleted and confirmed gone. Requires a withdrawal first. Idempotent."""
    with db.write_transaction(conn):
        row = _row(conn.execute("SELECT * FROM registry WHERE participant_id = ?", (participant_id,)).fetchone())
        if row is None or row.withdrawn_at is None:
            raise RegistryError(f"{participant_id} must withdraw before their data is deleted")
        if row.data_deleted_at is None:
            conn.execute("UPDATE registry SET data_deleted_at = ? WHERE participant_id = ?",
                         (db.to_db_time(clock.now()), participant_id))
    return get(conn, participant_id)


def record_export(conn: sqlite3.Connection, participant_id: str) -> RegistryRow:
    """A readable copy was written outside the participant's file (decision 0025). Keeps the latest time."""
    with db.write_transaction(conn):
        if conn.execute("SELECT 1 FROM registry WHERE participant_id = ?", (participant_id,)).fetchone() is None:
            raise RegistryError(f"{participant_id} never consented")
        conn.execute("UPDATE registry SET export_made_at = ? WHERE participant_id = ?",
                     (db.to_db_time(clock.now()), participant_id))
    return get(conn, participant_id)
