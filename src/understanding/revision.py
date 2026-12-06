"""Changing a hypothesis: one function that updates its fields AND writes a revision row per change.

Every change to a Layer 2 item goes through apply_changes(), so the revision log is complete:
one append-only row per changed field, holding the old and new values (a delta, not a snapshot).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime
from typing import Any, Literal

from src import db

TriggerKind = Literal["episode", "reaction", "evaluation", "reflection"]

# hypothesis fields that may change, and how each is stored in its column
_COLUMNS = {
    "status": "status",
    "confidence": "confidence",
    "basis": "basis",
    "supporting_evidence": "supporting_evidence",
    "complicating_evidence": "complicating_evidence",
    "superseded_by": "superseded_by",
}
_JSON_COLUMNS = {"supporting_evidence", "complicating_evidence"}


def write_revision(conn: sqlite3.Connection, item_id: str, at: datetime, field: str, old: Any, new: Any,
                   trigger_kind: TriggerKind, trigger_id: str | None, note: str | None) -> str:
    rev_id = f"rev_{uuid.uuid4().hex[:12]}"
    conn.execute(
        "INSERT INTO revision (id, item_id, at, field, old, new, trigger_kind, trigger_id, note)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (rev_id, item_id, db.to_db_time(at), field,
         None if old is None else json.dumps(old), None if new is None else json.dumps(new),
         trigger_kind, trigger_id, note))
    return rev_id


def apply_changes(conn: sqlite3.Connection, item_id: str, at: datetime, changes: dict[str, Any],
                  trigger_kind: TriggerKind, trigger_id: str | None, note: str | None) -> list[str]:
    """Update the given fields of one hypothesis, writing one revision row per field that really changed.

    All changes go in one UPDATE, so the table's CHECK constraints judge the item's final state
    (e.g. proposed -> active must come with a confidence and a basis in the same call).
    Returns the names of the fields that changed. The caller owns the transaction.
    """
    unknown = set(changes) - set(_COLUMNS)
    if unknown:
        raise ValueError(f"not a changeable hypothesis field: {sorted(unknown)}")
    row = conn.execute("SELECT * FROM hypothesis WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise LookupError(f"no hypothesis {item_id}")

    def current(field):
        value = row[_COLUMNS[field]]
        return json.loads(value) if field in _JSON_COLUMNS else value

    # one fixed order (status, confidence, basis, evidence...), so the log reads the same way every time
    changed = {f: changes[f] for f in _COLUMNS if f in changes and current(f) != changes[f]}
    if not changed:
        return []
    sets = ", ".join(f"{_COLUMNS[f]} = ?" for f in changed) + ", last_revised_at = ?"
    values = [json.dumps(v) if f in _JSON_COLUMNS else v for f, v in changed.items()]
    conn.execute(f"UPDATE hypothesis SET {sets} WHERE id = ?", (*values, db.to_db_time(at), item_id))
    for field, new in changed.items():
        write_revision(conn, item_id, at, field, current(field), new, trigger_kind, trigger_id, note)
    return list(changed)
