"""The agenda (D4): what Mirror intends to follow up on. Two lifecycle modes in the prototype.

    time-bounded   tied to an event: due from `due_at` (or at once), gone at `expires_at`.
                   Status open -> done (addressed) or open -> expired (the moment passed).
    persistent     ongoing, no end date: due whenever `review_at` has passed. Addressing it moves
                   `review_at` forward by `review_every_days`; it stays open. Reflection closes it
                   (expired) once every hypothesis it follows up on is no longer active.

Items are planned by the LLM (prompts/plan_agenda.md) after a turn that stored a new fact or activated a
hypothesis; this code checks the plan. Whether and how a due item is brought up is the interaction
side's decision: nothing here decides what gets said.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from src import clock, db
from src.contract import AgendaItem, Episode, LifecycleMode, ResponseMode
from src.llm import LLM
from src.understanding import facts, hypotheses

log = logging.getLogger(__name__)
PROMPT = "plan_agenda"
MAX_NEW_PER_EPISODE = 2
DEFAULT_REVIEW_EVERY_DAYS = 7


class UnknownAgendaItem(LookupError):
    pass


# --------------------------------------------------------------------------- what the LLM returns

class PlannedItem(BaseModel):
    description: str
    lifecycle_mode: Literal["time-bounded", "persistent"]
    due_at: datetime | None = Field(default=None, description="time-bounded: earliest time to follow up")
    expires_at: datetime | None = Field(default=None, description="time-bounded: when it no longer makes sense")
    review_every_days: int | None = Field(default=None, description="persistent: days between reviews, 1-30")
    linked_item_ids: list[str] = Field(default_factory=list)
    rationale: str = ""


class AgendaPlan(BaseModel):
    items: list[PlannedItem] = Field(default_factory=list)


@dataclass
class AgendaOutcome:
    created: list[AgendaItem] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)      # (description, reason)
    prompt_version: str | None = None


# --------------------------------------------------------------------------- reading

def _t(value: str | None) -> datetime | None:
    return db.from_db_time(value) if value else None


def _from_row(row: sqlite3.Row) -> AgendaItem:
    return AgendaItem(id=row["id"], description=row["description"], lifecycle_mode=row["lifecycle_mode"],
                      due_at=_t(row["due_at"]), expires_at=_t(row["expires_at"]), review_at=_t(row["review_at"]),
                      linked_item_ids=json.loads(row["linked_item_ids"]), created_at=_t(row["created_at"]))


def list_items(conn: sqlite3.Connection, *statuses: str) -> list[AgendaItem]:
    """Agenda items with the given statuses (all if none given), oldest first."""
    where = f" WHERE status IN ({','.join('?' * len(statuses))})" if statuses else ""
    return [_from_row(r) for r in conn.execute(f"SELECT * FROM agenda_item{where} ORDER BY created_at, rowid",
                                               statuses)]


def status_of(conn: sqlite3.Connection, agenda_id: str) -> str:
    row = conn.execute("SELECT status FROM agenda_item WHERE id = ?", (agenda_id,)).fetchone()
    if row is None:
        raise UnknownAgendaItem(f"no agenda item {agenda_id}")
    return row["status"]


def agenda_ids_by_item(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """For each linked hypothesis or fact id: the open agenda items that follow up on it."""
    out: dict[str, list[str]] = {}
    for a in list_items(conn, "open"):
        for linked in a.linked_item_ids:
            out.setdefault(linked, []).append(a.id)
    return out


# --------------------------------------------------------------------------- time passing

def expire_overdue(conn: sqlite3.Connection, now: datetime) -> list[str]:
    """Close time-bounded items whose moment has passed. Returns their ids."""
    at = db.to_db_time(now)
    ids = [r["id"] for r in conn.execute(
        "SELECT id FROM agenda_item WHERE status = 'open' AND lifecycle_mode = 'time-bounded' AND expires_at <= ?",
        (at,))]
    if ids:
        with conn:
            conn.executemany("UPDATE agenda_item SET status = 'expired', closed_at = ? WHERE id = ?",
                             [(at, i) for i in ids])
    return ids


def due_items(conn: sqlite3.Connection, now: datetime) -> list[AgendaItem]:
    """Open items Mirror may act on at `now`, earliest first. Expires overdue time-bounded items first."""
    expire_overdue(conn, now)
    at = db.to_db_time(now)
    rows = conn.execute(
        "SELECT * FROM agenda_item WHERE status = 'open' AND ("
        "  (lifecycle_mode = 'time-bounded' AND (due_at IS NULL OR due_at <= ?) AND expires_at > ?)"
        "  OR (lifecycle_mode = 'persistent' AND review_at <= ?))"
        " ORDER BY COALESCE(due_at, review_at, created_at), created_at, rowid", (at, at, at))
    return [_from_row(r) for r in rows]


def mark_done(conn: sqlite3.Connection, agenda_id: str, at: datetime | None = None) -> AgendaItem:
    """The interaction side addressed this item. A time-bounded item is closed (done); a persistent one
    stays open and its next review moves forward. Proposed to B as `mark_agenda_done` (docs/requests.md)."""
    at = at or clock.now()
    row = conn.execute("SELECT * FROM agenda_item WHERE id = ?", (agenda_id,)).fetchone()
    if row is None:
        raise UnknownAgendaItem(f"no agenda item {agenda_id}")
    if row["status"] != "open":
        raise ValueError(f"agenda item {agenda_id} is already {row['status']}")
    with conn:
        if row["lifecycle_mode"] == "persistent":
            days = row["review_every_days"] or DEFAULT_REVIEW_EVERY_DAYS
            conn.execute("UPDATE agenda_item SET review_at = ? WHERE id = ?",
                         (db.to_db_time(at + timedelta(days=days)), agenda_id))
        else:
            conn.execute("UPDATE agenda_item SET status = 'done', closed_at = ? WHERE id = ?",
                         (db.to_db_time(at), agenda_id))
    return _from_row(conn.execute("SELECT * FROM agenda_item WHERE id = ?", (agenda_id,)).fetchone())


def close_orphaned_persistent(conn: sqlite3.Connection, at: datetime) -> list[str]:
    """Reflection's agenda review: a persistent item following up only on hypotheses that are no longer
    active (retracted or superseded) has nothing left to follow up. Close it as expired."""
    active = {h.id for h in hypotheses.list_hypotheses(conn, "active")}
    closed = []
    for a in list_items(conn, "open"):
        if a.lifecycle_mode != LifecycleMode.PERSISTENT:
            continue
        linked_hyps = [i for i in a.linked_item_ids if i.startswith("h_")]
        others = [i for i in a.linked_item_ids if not i.startswith("h_")]
        if linked_hyps and not others and not any(i in active for i in linked_hyps):
            closed.append(a.id)
    if closed:
        with conn:
            conn.executemany("UPDATE agenda_item SET status = 'expired', closed_at = ? WHERE id = ?",
                             [(db.to_db_time(at), i) for i in closed])
    return closed


def add_item(conn: sqlite3.Connection, description: str, lifecycle_mode: str, linked_item_ids: list[str],
             at: datetime, due_at: datetime | None = None, expires_at: datetime | None = None,
             review_every_days: int | None = None) -> AgendaItem:
    """Store one agenda item (the caller owns the transaction). Persistent items are first due one period
    from now."""
    review_at = None
    if lifecycle_mode == "persistent":
        review_every_days = review_every_days or DEFAULT_REVIEW_EVERY_DAYS
        review_at = at + timedelta(days=review_every_days)
    item_id = f"ag_{uuid.uuid4().hex[:12]}"
    conn.execute(
        "INSERT INTO agenda_item (id, description, lifecycle_mode, due_at, expires_at, review_at, linked_item_ids,"
        " created_at, review_every_days) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (item_id, description, lifecycle_mode, due_at and db.to_db_time(due_at),
         expires_at and db.to_db_time(expires_at), review_at and db.to_db_time(review_at),
         json.dumps(linked_item_ids), db.to_db_time(at), review_every_days))
    return _from_row(conn.execute("SELECT * FROM agenda_item WHERE id = ?", (item_id,)).fetchone())


# --------------------------------------------------------------------------- planning

def _norm(text: str) -> str:
    return " ".join(text.casefold().strip(" .").split())


def plan_agenda(conn: sqlite3.Connection, episode: Episode, llm: LLM) -> AgendaOutcome:
    """Ask the LLM whether this turn gives Mirror something to follow up on; check and store it."""
    if episode.response_mode == ResponseMode.SAFETY:
        return AgendaOutcome()
    tz_name = conn.execute("SELECT timezone FROM participant").fetchone()["timezone"]
    tz = ZoneInfo(tz_name)
    now = clock.now()
    local = now.astimezone(tz)
    known_facts = facts.current_facts(conn)
    active = hypotheses.list_hypotheses(conn, "active")
    open_items = list_items(conn, "open")

    result = llm.complete(PROMPT, {
        "now": f"{local:%A, %B} {local.day}, {local:%Y}, {local:%H:%M} ({tz_name}, UTC{local:%z})",
        "episode_id": episode.id,
        "user_text": episode.user_text,
        "assistant_text": episode.assistant_text,
        "facts": "\n".join(f"- {f.id} · {f.subject} · {f.fact}" for f in known_facts) or "(none)",
        "hypotheses": "\n".join(f"- {h.id} · {h.statement}" for h in active) or "(none)",
        "open_agenda": "\n".join(f"- {a.id} · {a.description}" for a in open_items) or "(empty)",
    }, AgendaPlan)

    outcome = AgendaOutcome(prompt_version=result.prompt_version)
    linkable = {f.id for f in known_facts} | {h.id for h in active}
    taken = {_norm(a.description) for a in open_items}

    def skip(item: PlannedItem, reason: str) -> None:
        outcome.skipped.append((item.description, reason))
        log.info("%s %s: skipped %r: %s", PROMPT, result.prompt_version, item.description, reason)

    with conn:
        for item in result.output.items:
            description = item.description.strip()
            if len(outcome.created) >= MAX_NEW_PER_EPISODE:
                skip(item, f"more than {MAX_NEW_PER_EPISODE} new items in one turn")
                continue
            if not description:
                skip(item, "empty description")
                continue
            if _norm(description) in taken:
                skip(item, "already on the open agenda")
                continue
            linked = [i for i in dict.fromkeys(item.linked_item_ids) if i in linkable]
            if not linked:
                skip(item, "links to no current fact or active hypothesis")
                continue
            due_at = expires_at = None
            days = None
            if item.lifecycle_mode == "time-bounded":
                times = [t for t in (item.due_at, item.expires_at) if t is not None]
                if item.expires_at is None or any(t.tzinfo is None for t in times):
                    skip(item, "time-bounded needs an expires_at with a UTC offset")
                    continue
                expires_at = item.expires_at
                if expires_at <= now:
                    skip(item, "expires_at is already past")
                    continue
                due_at = item.due_at if item.due_at and item.due_at > now else None
                if due_at and due_at >= expires_at:
                    skip(item, "due_at is not before expires_at")
                    continue
            else:
                days = min(max(item.review_every_days or DEFAULT_REVIEW_EVERY_DAYS, 1), 30)
            outcome.created.append(add_item(conn, description, item.lifecycle_mode, linked, now,
                                            due_at, expires_at, days))
            taken.add(_norm(description))
    return outcome
