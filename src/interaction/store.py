"""Reads and writes for the interaction tables only (migration 0004). Person B.

Never touches the understanding tables: everything that crosses goes through the contract (decision 0016).
Every read-then-write happens inside db.write_transaction (BEGIN IMMEDIATE), because the understanding
side writes to the same file from background threads. Every timestamp comes from src.clock.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from src import clock, db
from src.interaction import policy_config as cfg
from src.understanding import store as participant_files   # file paths only; no understanding table is read

Interpretations = Literal["none", "light", "normal"]
Directness = Literal["gentle", "direct"]
Checkins = Literal["on", "off"]

_ALLOWED = {"interpretations": {"none", "light", "normal"},
            "directness": {"gentle", "direct"},
            "checkins": {"on", "off"}}


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def open_participant(participant_id: str, data_dir: str | Path | None = None) -> sqlite3.Connection:
    """Open an existing participant's file (migrated). Raises UnknownParticipant (a LookupError) if there is none."""
    return participant_files.open_participant(participant_id, data_dir)


# --------------------------------------------------------------------------- preferences

@dataclass(frozen=True)
class Preferences:
    interpretations: Interpretations = cfg.DEFAULT_INTERPRETATIONS
    directness: Directness = cfg.DEFAULT_DIRECTNESS
    checkins: Checkins = cfg.DEFAULT_CHECKINS


def get_preferences(conn: sqlite3.Connection, participant_id: str) -> Preferences:
    """The stored preferences, or the defaults if the user never set any."""
    row = conn.execute("SELECT interpretations, directness, checkins FROM preferences WHERE participant_id = ?",
                       (participant_id,)).fetchone()
    return Preferences(**dict(row)) if row else Preferences()


def set_preferences(conn: sqlite3.Connection, participant_id: str, **changes: str) -> Preferences:
    """Change one or more preferences. Only the user does this (the settings page).
    Each field that actually changes writes a preference_change row; the first save logs every field."""
    for name, value in changes.items():
        if name not in _ALLOWED or value not in _ALLOWED[name]:
            raise ValueError(f"not a preference value: {name}={value!r}")
    now = db.to_db_time(clock.now())
    with db.write_transaction(conn):
        row = conn.execute("SELECT interpretations, directness, checkins FROM preferences WHERE participant_id = ?",
                           (participant_id,)).fetchone()
        old = dict(row) if row else None
        new = replace(Preferences(**old) if old else Preferences(), **changes)
        for name, value in asdict(new).items():
            before = old[name] if old else None
            if before != value:
                conn.execute("INSERT INTO preference_change (id, participant_id, field, old, new, at)"
                             " VALUES (?, ?, ?, ?, ?, ?)", (_id("pc"), participant_id, name, before, value, now))
        conn.execute("INSERT INTO preferences (participant_id, interpretations, directness, checkins, updated_at)"
                     " VALUES (?, ?, ?, ?, ?) ON CONFLICT (participant_id) DO UPDATE SET"
                     " interpretations = excluded.interpretations, directness = excluded.directness,"
                     " checkins = excluded.checkins, updated_at = excluded.updated_at",
                     (participant_id, new.interpretations, new.directness, new.checkins, now))
    return new


# --------------------------------------------------------------------------- interaction_state

@dataclass(frozen=True)
class LastRaised:
    item_id: str
    episode_id: str
    turn_index: int


@dataclass(frozen=True)
class InteractionState:
    last_raised: LastRaised | None = None
    repair_block_turns_left: int = 0                  # HR-7, see hard_rules.next_repair_block
    last_checkin_at: datetime | None = None
    current_conversation_id: str | None = None


def get_state(conn: sqlite3.Connection, participant_id: str) -> InteractionState:
    row = conn.execute("SELECT * FROM interaction_state WHERE participant_id = ?", (participant_id,)).fetchone()
    if row is None:
        return InteractionState()
    return InteractionState(
        last_raised=LastRaised(**json.loads(row["last_raised"])) if row["last_raised"] else None,
        repair_block_turns_left=row["repair_block_turns_left"],
        last_checkin_at=db.from_db_time(row["last_checkin_at"]) if row["last_checkin_at"] else None,
        current_conversation_id=row["current_conversation_id"])


_UNSET: Any = object()


def update_state(conn: sqlite3.Connection, participant_id: str, *, last_raised: LastRaised | None = _UNSET,
                 repair_block_turns_left: int = _UNSET, last_checkin_at: datetime | None = _UNSET,
                 current_conversation_id: str | None = _UNSET) -> InteractionState:
    """Change only the fields given (pass None to clear a nullable one). Re-reads inside the write lock."""
    with db.write_transaction(conn):
        current = get_state(conn, participant_id)
        new = InteractionState(
            last_raised=current.last_raised if last_raised is _UNSET else last_raised,
            repair_block_turns_left=(current.repair_block_turns_left if repair_block_turns_left is _UNSET
                                     else repair_block_turns_left),
            last_checkin_at=current.last_checkin_at if last_checkin_at is _UNSET else last_checkin_at,
            current_conversation_id=(current.current_conversation_id if current_conversation_id is _UNSET
                                     else current_conversation_id))
        conn.execute(
            "INSERT INTO interaction_state (participant_id, last_raised, repair_block_turns_left, last_checkin_at,"
            " current_conversation_id) VALUES (?, ?, ?, ?, ?) ON CONFLICT (participant_id) DO UPDATE SET"
            " last_raised = excluded.last_raised, repair_block_turns_left = excluded.repair_block_turns_left,"
            " last_checkin_at = excluded.last_checkin_at, current_conversation_id = excluded.current_conversation_id",
            (participant_id, json.dumps(asdict(new.last_raised)) if new.last_raised else None, new.repair_block_turns_left,
             db.to_db_time(new.last_checkin_at) if new.last_checkin_at else None, new.current_conversation_id))
    return new


# --------------------------------------------------------------------------- director_log

@dataclass(frozen=True)
class DirectorLogRow:
    """One row per turn. Ids only, never statement text (docs/schema.md)."""
    participant_id: str
    episode_id: str
    turn_index: int
    safety_step0: bool
    candidates_before: list[str] = field(default_factory=list)
    filtered: list[dict[str, str]] = field(default_factory=list)       # [{id, rule}]
    candidates_after: list[str] = field(default_factory=list)
    decision: dict[str, Any] | None = None                            # DirectorDecision.model_dump(mode="json")
    validation_problems: list[str] = field(default_factory=list)
    fallback_applied: bool = False
    recall_calls: list[dict[str, Any]] = field(default_factory=list)  # [{query, returned_ids}]
    director_prompt_version: str | None = None
    voice_prompt_version: str | None = None
    models: dict[str, str] = field(default_factory=dict)
    latency_ms_director: int | None = None
    latency_ms_voice: int | None = None


def write_director_log(conn: sqlite3.Connection, row: DirectorLogRow) -> str:
    """Append the turn's row. A second row for the same episode is refused (exactly one per turn)."""
    log_id = _id("dl")
    with db.write_transaction(conn):
        conn.execute(
            "INSERT INTO director_log (id, participant_id, episode_id, turn_index, at, safety_step0,"
            " candidates_before, filtered, candidates_after, decision, validation_problems, fallback_applied,"
            " recall_calls, director_prompt_version, voice_prompt_version, models, latency_ms_director,"
            " latency_ms_voice) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (log_id, row.participant_id, row.episode_id, row.turn_index, db.to_db_time(clock.now()),
             int(row.safety_step0), json.dumps(row.candidates_before), json.dumps(row.filtered),
             json.dumps(row.candidates_after), json.dumps(row.decision) if row.decision is not None else None,
             json.dumps(row.validation_problems), int(row.fallback_applied), json.dumps(row.recall_calls),
             row.director_prompt_version, row.voice_prompt_version, json.dumps(row.models),
             row.latency_ms_director, row.latency_ms_voice))
    return log_id
