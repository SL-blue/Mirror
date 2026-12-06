"""Hypothesis generation (Layer 2): propose new hypotheses from recent episodes.

New items are stored with status = proposed and no confidence (decision 0015). The evaluation step
(a later task) moves them to active with a confidence and a basis, or retracts them.

The LLM proposes (prompts/generate_hypotheses.md); this code checks each proposal:
- its evidence must be real episode ids that the LLM was shown;
- a copy of a current hypothesis is dropped;
- one that resembles a retracted hypothesis is kept only with new evidence: an episode dated after
  the retraction that the retracted item didn't already weigh (decision 0015).
Why each item was proposed goes in a 'created' revision row, not in `basis`: basis explains a
confidence level, and a proposed item has none yet.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, get_args
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from src import clock, db
from src.contract import Episode, ResponseMode, Sensitivity
from src.llm import LLM
from src.understanding import episodic

log = logging.getLogger(__name__)
PROMPT = "generate_hypotheses"
MAX_NEW_PER_EPISODE = 2
RECENT_EPISODES = 20

# REVIEW (A): docs/schema.md leaves the type and category lists open. `context_fact` is left out on
# purpose: plain facts live in shared_fact, so a hypothesis type for them would mix two concepts.
HypothesisType = Literal["claim", "pattern", "tendency", "preference", "aversion", "aspiration", "value", "capability"]
Category = Literal["work", "study", "relationships", "health-habits", "routines", "self-view", "leisure", "other"]
SensitivityTag = Literal["unresolved-emotional-territory", "self-image-touch", "relationship-strain",
                         "failure-or-shame", "values-conflict"]
TYPES, CATEGORIES, SENSITIVITY_TAGS = get_args(HypothesisType), get_args(Category), get_args(SensitivityTag)


# --------------------------------------------------------------------------- what the LLM returns

class ProposedSensitivity(BaseModel):
    description: str = Field(description="One sentence on why this topic is tender for this person")
    types: list[SensitivityTag]


class ProposedHypothesis(BaseModel):
    statement: str
    type: HypothesisType
    category: Category
    supporting_episode_ids: list[str]
    complicating_episode_ids: list[str] = Field(default_factory=list)
    rationale: str
    sensitivity: ProposedSensitivity | None = None
    private: bool = False
    resembles_retracted_id: str | None = None


class HypothesisGeneration(BaseModel):
    hypotheses: list[ProposedHypothesis] = Field(default_factory=list)


# --------------------------------------------------------------------------- stored items

class Hypothesis(BaseModel):
    """A Layer 2 item as stored. (The contract's HypothesisItem is the active-only view for retrieval.)"""
    id: str
    statement: str
    type: str
    category: str
    status: Literal["proposed", "active", "superseded", "retracted"]
    confidence: int | None
    basis: str | None
    sensitivity: Sensitivity | None
    private: bool
    supporting_evidence: list[str]
    complicating_evidence: list[str]
    superseded_by: str | None
    created_at: datetime
    last_revised_at: datetime


def _from_row(row: sqlite3.Row) -> Hypothesis:
    return Hypothesis(
        id=row["id"], statement=row["content"], type=row["type"], category=row["category"], status=row["status"],
        confidence=row["confidence"], basis=row["basis"],
        sensitivity=Sensitivity.model_validate_json(row["sensitivity"]) if row["sensitivity"] else None,
        private=bool(row["private"]), supporting_evidence=json.loads(row["supporting_evidence"]),
        complicating_evidence=json.loads(row["complicating_evidence"]), superseded_by=row["superseded_by"],
        created_at=db.from_db_time(row["created_at"]), last_revised_at=db.from_db_time(row["last_revised_at"]))


def list_hypotheses(conn: sqlite3.Connection, *statuses: str) -> list[Hypothesis]:
    sql, params = "SELECT * FROM hypothesis", []
    if statuses:
        sql += f" WHERE status IN ({', '.join('?' * len(statuses))})"
        params = list(statuses)
    return [_from_row(r) for r in conn.execute(sql + " ORDER BY created_at, rowid", params)]


def get_hypothesis(conn: sqlite3.Connection, hypothesis_id: str) -> Hypothesis | None:
    row = conn.execute("SELECT * FROM hypothesis WHERE id = ?", (hypothesis_id,)).fetchone()
    return _from_row(row) if row else None


def lineage(conn: sqlite3.Connection, hypothesis_id: str) -> list[str]:
    """The item and every item it replaced, directly or through a chain of supersedes (newest first).
    Raise history follows the lineage, so a sharper replacement can't hide that the idea was just rejected."""
    out, todo = [], [hypothesis_id]
    while todo:
        hid = todo.pop(0)
        if hid in out:
            continue                       # a cycle can't be stored legally, but never loop on bad data
        out.append(hid)
        todo += [r["id"] for r in conn.execute("SELECT id FROM hypothesis WHERE superseded_by = ? ORDER BY rowid",
                                               (hid,))]
    return out


def revisions(conn: sqlite3.Connection, hypothesis_id: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM revision WHERE item_id = ? ORDER BY at, rowid", (hypothesis_id,)).fetchall()


# --------------------------------------------------------------------------- generation

@dataclass
class Skipped:
    statement: str
    reason: str


@dataclass
class GenerationOutcome:
    created: list[Hypothesis] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)
    prompt_version: str | None = None


def _norm(text: str) -> str:
    return " ".join(text.casefold().strip(" .").split())


def _render_turns(episodes: list[Episode], tz: ZoneInfo) -> str:
    lines = []
    for e in episodes:
        local = e.at.astimezone(tz)
        lines.append(f"- {e.id} · {local:%a %b} {local.day}, {local:%H:%M}\n"
                     f"  person: {e.user_text}\n  Mirror: {e.assistant_text}")
    return "\n".join(lines)


def _render_current(items: list[Hypothesis]) -> str:
    return "\n".join(f"- {h.id} · {h.type} · {h.category} · {h.statement}" for h in items) or "(none yet)"


def _render_retracted(items: list[Hypothesis], tz: ZoneInfo) -> str:
    out = []
    for h in items:
        when = h.last_revised_at.astimezone(tz)
        out.append(f"- {h.id} · {h.statement}\n  retracted {when:%a %b} {when.day}, {when:%H:%M}; "
                   f"why: {h.basis}; evidence it had: {', '.join(h.supporting_evidence + h.complicating_evidence) or 'none'}")
    return "\n".join(out) or "(none)"


def generate_hypotheses(conn: sqlite3.Connection, episode: Episode, llm: LLM) -> GenerationOutcome:
    """Propose hypotheses from the recent episodes ending with `episode`, check them, store them."""
    if episode.response_mode == ResponseMode.SAFETY:
        return GenerationOutcome()          # crisis content is never mined (CLAUDE.md section 9)

    tz_name = conn.execute("SELECT timezone FROM participant").fetchone()["timezone"]
    tz = ZoneInfo(tz_name)
    window = [e for e in episodic.list_episodes(conn) if e.response_mode != ResponseMode.SAFETY and e.at <= episode.at]
    window = window[-RECENT_EPISODES:]
    current = list_hypotheses(conn, "proposed", "active")
    retracted = list_hypotheses(conn, "retracted")

    result = llm.complete(PROMPT, {
        "timezone": tz_name,
        "current_hypotheses": _render_current(current),
        "retracted_hypotheses": _render_retracted(retracted, tz),
        "recent_turns": _render_turns(window, tz),
    }, HypothesisGeneration)

    outcome = GenerationOutcome(prompt_version=result.prompt_version)
    shown = {e.id: e for e in window}
    taken = {_norm(h.statement) for h in current}
    retracted_by_id = {h.id: h for h in retracted}
    retracted_by_text = {_norm(h.statement): h for h in retracted}
    now = clock.now()

    def skip(item: ProposedHypothesis, reason: str) -> None:
        outcome.skipped.append(Skipped(item.statement, reason))
        log.info("%s %s: skipped %r: %s", PROMPT, result.prompt_version, item.statement, reason)

    with conn:
        for item in result.output.hypotheses:
            if not item.statement.strip():
                skip(item, "empty statement")
                continue
            support = list(dict.fromkeys(i for i in item.supporting_episode_ids if i in shown))
            complicate = list(dict.fromkeys(i for i in item.complicating_episode_ids if i in shown and i not in support))
            if not support:
                skip(item, "no supporting evidence among the episodes shown")
                continue
            if _norm(item.statement) in taken:
                skip(item, "repeats a current hypothesis")
                continue

            old = retracted_by_id.get(item.resembles_retracted_id or "") or retracted_by_text.get(_norm(item.statement))
            note_extra = ""
            if old is not None:
                weighed = set(old.supporting_evidence) | set(old.complicating_evidence)
                fresh = [i for i in support if i not in weighed and shown[i].at > old.last_revised_at]
                if not fresh:
                    skip(item, f"resembles retracted {old.id} with no new evidence")
                    continue
                note_extra = f" Resembles retracted {old.id}; new evidence: {', '.join(fresh)}."

            if len(outcome.created) >= MAX_NEW_PER_EPISODE:
                skip(item, f"limit of {MAX_NEW_PER_EPISODE} new hypotheses per episode")
                continue

            sensitivity = None
            if item.sensitivity and item.sensitivity.types:
                sensitivity = Sensitivity(description=item.sensitivity.description,
                                          types=list(dict.fromkeys(item.sensitivity.types)))
            h = Hypothesis(id=f"h_{uuid.uuid4().hex[:12]}", statement=item.statement.strip(), type=item.type,
                           category=item.category, status="proposed", confidence=None, basis=None,
                           sensitivity=sensitivity, private=item.private, supporting_evidence=support,
                           complicating_evidence=complicate, superseded_by=None, created_at=now, last_revised_at=now)
            conn.execute(
                "INSERT INTO hypothesis (id, created_at, last_revised_at, type, category, content, confidence, basis,"
                " sensitivity, private, supporting_evidence, complicating_evidence, status)"
                " VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, 'proposed')",
                (h.id, db.to_db_time(now), db.to_db_time(now), h.type, h.category, h.statement,
                 h.sensitivity.model_dump_json() if h.sensitivity else None, int(h.private),
                 json.dumps(support), json.dumps(complicate)))
            conn.execute(
                "INSERT INTO revision (id, item_id, at, field, old, new, trigger_kind, trigger_id, note)"
                " VALUES (?, ?, ?, 'created', NULL, ?, 'episode', ?, ?)",
                (f"rev_{uuid.uuid4().hex[:12]}", h.id, db.to_db_time(now), json.dumps({"status": "proposed"}),
                 episode.id, f"{PROMPT} {result.prompt_version}: {item.rationale.strip()}{note_extra}"))
            taken.add(_norm(h.statement))
            outcome.created.append(h)
    return outcome
