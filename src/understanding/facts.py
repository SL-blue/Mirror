"""Shared-context extraction: plain facts from each episode, with no interpretation.

The LLM proposes facts (prompts/extract_facts.md); this code checks them and stores them.
A changed fact is a new row, and the old row's superseded_by points to it; the old row stays.
"""

from __future__ import annotations

import logging
import sqlite3
import uuid
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from src import db
from src.contract import Episode, ResponseMode, SharedFact
from src.llm import LLM

log = logging.getLogger(__name__)
PROMPT = "extract_facts"


# --------------------------------------------------------------------------- what the LLM returns

class ExtractedFact(BaseModel):
    subject: str = Field(min_length=1, description="Who or what the fact is about, e.g. 'Mei (sister)'")
    fact: str = Field(min_length=1, description="One short plain fact, in the user's wording where possible")
    private: bool = Field(description="Health details, a third party's situation, or identifying details")
    replaces_fact_id: str | None = Field(default=None, description="Id of an on-record fact this updates")


class FactExtraction(BaseModel):
    facts: list[ExtractedFact] = Field(default_factory=list)


# --------------------------------------------------------------------------- reading facts

def _from_row(row: sqlite3.Row) -> SharedFact:
    return SharedFact(id=row["id"], subject=row["subject"], fact=row["fact"],
                      source_episode_id=row["source_episode_id"],
                      mentioned_at=db.from_db_time(row["mentioned_at"]), private=bool(row["private"]))


def current_facts(conn: sqlite3.Connection) -> list[SharedFact]:
    """Facts that haven't been replaced, oldest first."""
    rows = conn.execute("SELECT * FROM shared_fact WHERE superseded_by IS NULL ORDER BY mentioned_at, rowid")
    return [_from_row(r) for r in rows]


def fact_history(conn: sqlite3.Connection, fact_id: str) -> list[SharedFact]:
    """A fact and every earlier version it replaced, newest first."""
    chain, current = [], fact_id
    while current:
        row = conn.execute("SELECT * FROM shared_fact WHERE id = ?", (current,)).fetchone()
        if row is None:
            break
        chain.append(_from_row(row))
        prev = conn.execute("SELECT id FROM shared_fact WHERE superseded_by = ?", (current,)).fetchone()
        current = prev["id"] if prev else None
    return chain


# --------------------------------------------------------------------------- extraction

def _message_date(conn: sqlite3.Connection, episode: Episode) -> str:
    tz = conn.execute("SELECT timezone FROM participant").fetchone()["timezone"]
    local = episode.at.astimezone(ZoneInfo(tz))
    return f"{local:%A, %B} {local.day}, {local:%Y}, {local:%H:%M} ({tz})"


def _render_known(facts: list[SharedFact]) -> str:
    return "\n".join(f"- {f.id} · {f.subject} · {f.fact}" for f in facts) or "(none yet)"


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def extract_facts(conn: sqlite3.Connection, episode: Episode, llm: LLM) -> list[SharedFact]:
    """Ask the LLM for facts in this episode, check them, store them. Returns the facts stored.

    Safety-mode turns are skipped: crisis content is not mined for anything (CLAUDE.md section 9).
    """
    if episode.response_mode == ResponseMode.SAFETY:
        return []

    known = current_facts(conn)
    result = llm.complete(PROMPT, {
        "message_date": _message_date(conn, episode),
        "known_facts": _render_known(known),
        "user_text": episode.user_text,
        "assistant_text": episode.assistant_text,
    }, FactExtraction)

    by_id = {f.id: f for f in known}
    seen = {(_norm(f.subject), _norm(f.fact)) for f in known}
    replaced: set[str] = set()
    stored: list[SharedFact] = []
    at = db.to_db_time(episode.at)

    with conn:
        for item in result.output.facts:
            key = (_norm(item.subject), _norm(item.fact))
            if key in seen:
                continue                                  # already on record, word for word
            old = by_id.get(item.replaces_fact_id) if item.replaces_fact_id else None
            if item.replaces_fact_id and (old is None or old.id in replaced):
                log.warning("%s %s: ignoring replaces_fact_id=%s (not a current fact)",
                            PROMPT, result.prompt_version, item.replaces_fact_id)
                old = None
            new = SharedFact(id=f"f_{uuid.uuid4().hex[:12]}", subject=item.subject.strip(), fact=item.fact.strip(),
                             source_episode_id=episode.id, mentioned_at=episode.at,
                             private=item.private or bool(old and old.private))   # privacy is never lost
            conn.execute("INSERT INTO shared_fact (id, subject, fact, source_episode_id, mentioned_at, private)"
                         " VALUES (?, ?, ?, ?, ?, ?)",
                         (new.id, new.subject, new.fact, new.source_episode_id, at, int(new.private)))
            if old is not None:
                conn.execute("UPDATE shared_fact SET superseded_by = ? WHERE id = ?", (new.id, old.id))
                replaced.add(old.id)
            seen.add(key)
            stored.append(new)
    return stored
