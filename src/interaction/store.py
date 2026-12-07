"""Reads and writes for the interaction tables only (migrations 0004 to 0006). Person B.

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


def participant_timezone(conn: sqlite3.Connection) -> str:
    """The participant's IANA time zone, from the shared `participant` table (one row per file; A writes it,
    both sides read it). Needed for the director's local times and for HR-9."""
    row = conn.execute("SELECT timezone FROM participant").fetchone()
    if row is None:
        raise LookupError("this participant file has no participant row")
    return row[0]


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


def _apply_state(conn: sqlite3.Connection, participant_id: str, last_raised: Any, repair_block_turns_left: Any,
                 last_checkin_at: Any, current_conversation_id: Any) -> InteractionState:
    """The body of update_state. The caller holds a write transaction."""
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


def update_state(conn: sqlite3.Connection, participant_id: str, *, last_raised: LastRaised | None = _UNSET,
                 repair_block_turns_left: int = _UNSET, last_checkin_at: datetime | None = _UNSET,
                 current_conversation_id: str | None = _UNSET) -> InteractionState:
    """Change only the fields given (pass None to clear a nullable one). Re-reads inside the write lock."""
    with db.write_transaction(conn):
        return _apply_state(conn, participant_id, last_raised, repair_block_turns_left, last_checkin_at,
                            current_conversation_id)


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
    rating_asked: str | None = None                                   # 'raised' | 'random' | None (0008)
    safety_check_failed: bool = False                                 # SAFETY only because the check failed (0009)


def _insert_director_log(conn: sqlite3.Connection, row: DirectorLogRow) -> str:
    log_id = _id("dl")
    conn.execute(
        "INSERT INTO director_log (id, participant_id, episode_id, turn_index, at, safety_step0,"
        " candidates_before, filtered, candidates_after, decision, validation_problems, fallback_applied,"
        " recall_calls, director_prompt_version, voice_prompt_version, models, latency_ms_director,"
        " latency_ms_voice, rating_asked, safety_check_failed)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (log_id, row.participant_id, row.episode_id, row.turn_index, db.to_db_time(clock.now()),
         int(row.safety_step0), json.dumps(row.candidates_before), json.dumps(row.filtered),
         json.dumps(row.candidates_after), json.dumps(row.decision) if row.decision is not None else None,
         json.dumps(row.validation_problems), int(row.fallback_applied), json.dumps(row.recall_calls),
         row.director_prompt_version, row.voice_prompt_version, json.dumps(row.models),
         row.latency_ms_director, row.latency_ms_voice, row.rating_asked, int(row.safety_check_failed)))
    return log_id


def write_director_log(conn: sqlite3.Connection, row: DirectorLogRow) -> str:
    """Append the turn's row. A second row for the same episode is refused (exactly one per turn)."""
    with db.write_transaction(conn):
        return _insert_director_log(conn, row)


def get_director_log(conn: sqlite3.Connection, episode_id: str) -> dict[str, Any] | None:
    """One turn's director_log row with its JSON columns decoded, or None."""
    row = conn.execute("SELECT * FROM director_log WHERE episode_id = ?", (episode_id,)).fetchone()
    if row is None:
        return None
    out = dict(row)
    for col in ("candidates_before", "filtered", "candidates_after", "decision", "validation_problems",
                "recall_calls", "models"):
        out[col] = json.loads(out[col]) if out[col] is not None else None
    for col in ("safety_step0", "fallback_applied", "safety_check_failed"):
        out[col] = bool(out[col])
    return out


# --------------------------------------------------------------------------- conversation_turn (migration 0005)

@dataclass(frozen=True)
class TurnRow:
    """One turn of a conversation, as the interaction side records it."""
    conversation_id: str
    turn_index: int
    episode_id: str
    user_text: str | None
    assistant_text: str
    response_mode: str
    initiated_by: Literal["user", "mirror"] = "user"
    at: datetime | None = None          # set from the clock when written


def recent_turns(conn: sqlite3.Connection, conversation_id: str, limit: int = 10) -> list[TurnRow]:
    """The last `limit` turns of a conversation, oldest first."""
    rows = conn.execute(
        "SELECT * FROM conversation_turn WHERE conversation_id = ? ORDER BY turn_index DESC LIMIT ?",
        (conversation_id, limit)).fetchall()
    return [TurnRow(r["conversation_id"], r["turn_index"], r["episode_id"], r["user_text"], r["assistant_text"],
                    r["response_mode"], r["initiated_by"], db.from_db_time(r["at"])) for r in reversed(rows)]


def next_turn_index(conn: sqlite3.Connection, conversation_id: str) -> int:
    row = conn.execute("SELECT MAX(turn_index) FROM conversation_turn WHERE conversation_id = ?",
                       (conversation_id,)).fetchone()
    return 0 if row[0] is None else row[0] + 1


def conversation_of(conn: sqlite3.Connection, episode_id: str) -> str | None:
    """The conversation a turn belongs to, or None if this side never recorded it."""
    row = conn.execute("SELECT conversation_id FROM conversation_turn WHERE episode_id = ?", (episode_id,)).fetchone()
    return row[0] if row else None


def commit_turn(conn: sqlite3.Connection, participant_id: str, turn: TurnRow, log: DirectorLogRow,
                checkin: "SentCheckin | None" = None, **state_changes: Any) -> InteractionState:
    """Write a finished turn in ONE transaction: its conversation_turn row, its director_log row and the
    interaction_state changes (keyword arguments as for update_state). Either all of it is stored or none.

    A check-in opener (initiated_by="mirror") passes its `checkin` row, written as `sent` in the same transaction.
    A user turn in a conversation a check-in started sets that check-in's user_replied_at, the first time."""
    if log.episode_id != turn.episode_id or log.turn_index != turn.turn_index:
        raise ValueError("the director_log row and the turn must describe the same episode")
    if checkin is not None and turn.initiated_by != "mirror":
        raise ValueError("a check-in row goes only with a turn Mirror started")
    unknown = set(state_changes) - {"last_raised", "repair_block_turns_left", "last_checkin_at",
                                    "current_conversation_id"}
    if unknown:
        raise TypeError(f"unknown interaction_state fields: {sorted(unknown)}")
    at = turn.at or clock.now()
    with db.write_transaction(conn):
        conn.execute(
            "INSERT INTO conversation_turn (id, participant_id, conversation_id, turn_index, episode_id, user_text,"
            " assistant_text, response_mode, initiated_by, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (_id("ct"), participant_id, turn.conversation_id, turn.turn_index, turn.episode_id, turn.user_text,
             turn.assistant_text, turn.response_mode, turn.initiated_by, db.to_db_time(at)))
        _insert_director_log(conn, log)
        if checkin is not None:
            conn.execute(
                "INSERT INTO checkin (id, participant_id, agenda_id, due_at, status, sent_at, conversation_id, at)"
                " VALUES (?, ?, ?, ?, 'sent', ?, ?, ?)",
                (_id("ci"), participant_id, checkin.agenda_id,
                 db.to_db_time(checkin.due_at) if checkin.due_at else None, db.to_db_time(at),
                 turn.conversation_id, db.to_db_time(at)))
        elif turn.initiated_by == "user":
            conn.execute("UPDATE checkin SET user_replied_at = ? WHERE conversation_id = ? AND status = 'sent'"
                         " AND user_replied_at IS NULL", (db.to_db_time(at), turn.conversation_id))
        return _apply_state(conn, participant_id, state_changes.get("last_raised", _UNSET),
                            state_changes.get("repair_block_turns_left", _UNSET),
                            state_changes.get("last_checkin_at", _UNSET),
                            state_changes.get("current_conversation_id", _UNSET))


def last_turn_at(conn: sqlite3.Connection, *, initiated_by: str | None = None,
                 response_mode: str | None = None) -> datetime | None:
    """When the latest turn (optionally only those the user started, or in one mode) was stored, or None."""
    sql, args = "SELECT MAX(at) FROM conversation_turn WHERE 1 = 1", []
    if initiated_by is not None:
        sql += " AND initiated_by = ?"
        args.append(initiated_by)
    if response_mode is not None:
        sql += " AND response_mode = ?"
        args.append(response_mode)
    row = conn.execute(sql, args).fetchone()
    return db.from_db_time(row[0]) if row[0] else None


def last_crisis_turn_at(conn: sqlite3.Connection) -> datetime | None:
    """When the latest SAFETY turn that was a real crisis signal was stored, or None. A turn that is SAFETY only
    because the safety check failed (fail closed, migration 0009) doesn't count: it says nothing about the person."""
    row = conn.execute(
        "SELECT MAX(t.at) FROM conversation_turn t JOIN director_log d ON d.episode_id = t.episode_id"
        " WHERE t.response_mode = 'safety' AND d.safety_check_failed = 0").fetchone()
    return db.from_db_time(row[0]) if row[0] else None


# --------------------------------------------------------------------------- checkin (migrations 0004, 0006)

@dataclass(frozen=True)
class SentCheckin:
    """The checkin row written with a check-in opener (commit_turn)."""
    agenda_id: str
    due_at: datetime | None


@dataclass(frozen=True)
class PendingCheckin:
    conversation_id: str
    sent_at: datetime
    opener: str


def sent_checkins_since(conn: sqlite3.Connection, since: datetime) -> int:
    """How many check-ins were sent at or after `since` (for HR-9's daily limit: since local midnight)."""
    return conn.execute("SELECT COUNT(*) FROM checkin WHERE status = 'sent' AND sent_at >= ?",
                        (db.to_db_time(since),)).fetchone()[0]


def log_checkin_skip(conn: sqlite3.Connection, participant_id: str, agenda_id: str, due_at: datetime | None,
                     status: str, since: datetime, at: datetime | None = None) -> bool:
    """Log a skipped check-in, unless the same item was already skipped for the same reason at or after `since`
    (the start of the local day): one row per item, status and day (decision 0022). Returns whether it wrote."""
    if status == "sent":
        raise ValueError("a sent check-in is written with its turn (commit_turn)")
    with db.write_transaction(conn):
        if conn.execute("SELECT 1 FROM checkin WHERE agenda_id = ? AND status = ? AND at >= ?",
                        (agenda_id, status, db.to_db_time(since))).fetchone():
            return False
        conn.execute("INSERT INTO checkin (id, participant_id, agenda_id, due_at, status, at) VALUES (?, ?, ?, ?, ?, ?)",
                     (_id("ci"), participant_id, agenda_id, db.to_db_time(due_at) if due_at else None, status,
                      db.to_db_time(at or clock.now())))
    return True


def checkin_rows(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every checkin row, oldest first (for tests, evals and the study export)."""
    return [dict(r) for r in conn.execute("SELECT * FROM checkin ORDER BY at, rowid")]


def pending_checkins(conn: sqlite3.Connection, since: datetime) -> list[PendingCheckin]:
    """Check-ins sent at or after `since` that the person hasn't answered yet, newest first, with the opener."""
    rows = conn.execute(
        "SELECT c.conversation_id, c.sent_at, t.assistant_text FROM checkin c"
        " JOIN conversation_turn t ON t.conversation_id = c.conversation_id AND t.turn_index = 0"
        " WHERE c.status = 'sent' AND c.user_replied_at IS NULL AND c.sent_at >= ? ORDER BY c.sent_at DESC",
        (db.to_db_time(since),)).fetchall()
    return [PendingCheckin(r[0], db.from_db_time(r[1]), r[2]) for r in rows]


# --------------------------------------------------------------------------- nightly reflection (migration 0006)

def last_reflection_at(conn: sqlite3.Connection, participant_id: str) -> datetime | None:
    row = conn.execute("SELECT last_reflection_at FROM interaction_state WHERE participant_id = ?",
                       (participant_id,)).fetchone()
    return db.from_db_time(row[0]) if row and row[0] else None


def set_last_reflection_at(conn: sqlite3.Connection, participant_id: str, at: datetime) -> None:
    with db.write_transaction(conn):
        conn.execute("INSERT INTO interaction_state (participant_id, last_reflection_at) VALUES (?, ?)"
                     " ON CONFLICT (participant_id) DO UPDATE SET last_reflection_at = excluded.last_reflection_at",
                     (participant_id, db.to_db_time(at)))
