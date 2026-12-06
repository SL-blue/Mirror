"""Retrieval: what the interaction side reads each turn. Deliberately naive (CLAUDE.md section 5).

get_relevant_context:
    every ACTIVE hypothesis at or above min_confidence (with its raise history, including the raises of any
    item it superseded, so a reworded idea still shows a recent rejection to HR-3), plus every current
    shared fact. It decides nothing about what gets said: no filtering for sensitivity, recent rejections
    or timing. Those are the disclosure layer's rules, and they need the full metadata returned here.

recall:
    the voice's lookup tool. Searches current shared facts and the user's own words in past episodes,
    by simple word overlap. It never reads the hypothesis table, so it cannot return a hypothesis.
    Safety-mode episodes are never returned.
"""

from __future__ import annotations

import json
import re
import sqlite3

from src import db
from src.contract import (Confidence, ConversationState, EpisodeSnippet, HypothesisItem, RaiseRecord,
                          RelevantContext, ResponseMode, SharedFact)
from src.understanding import agenda, facts, hypotheses

RETRIEVAL_NOTE = ("naive: every active hypothesis at or above min_confidence and every current shared fact; "
                  "nothing is filtered for disclosure")


# --------------------------------------------------------------------------- get_relevant_context

def _times_raised(conn: sqlite3.Connection) -> dict[str, list[RaiseRecord]]:
    """For each hypothesis id: one RaiseRecord per episode that surfaced it, oldest first, with the reaction
    labeled for that episode (the latest one, if several). Beliefs-view reactions are not raises."""
    rows = conn.execute(
        "SELECT s.value AS item_id, e.id AS episode_id, e.conversation_id, e.at,"
        "       (SELECT r.kind FROM reaction r WHERE r.episode_id = e.id AND r.hypothesis_id = s.value"
        "        ORDER BY r.at DESC, r.rowid DESC LIMIT 1) AS kind,"
        "       (SELECT r.user_words FROM reaction r WHERE r.episode_id = e.id AND r.hypothesis_id = s.value"
        "        ORDER BY r.at DESC, r.rowid DESC LIMIT 1) AS user_words"
        " FROM episode e, json_each(e.surfaced_item_ids) s"
        " ORDER BY e.at, e.turn_index")
    out: dict[str, list[RaiseRecord]] = {}
    for r in rows:
        out.setdefault(r["item_id"], []).append(RaiseRecord(
            raised_at=db.from_db_time(r["at"]), conversation_id=r["conversation_id"],
            reaction=r["kind"], user_words=r["user_words"]))
    return out


def relevant_context(conn: sqlite3.Connection, state: ConversationState,
                     min_confidence: Confidence = Confidence.SPECULATIVE) -> RelevantContext:
    raised = _times_raised(conn)
    follow_ups = agenda.agenda_ids_by_item(conn)
    items: list = []
    active = [h for h in hypotheses.list_hypotheses(conn, "active") if h.confidence >= int(min_confidence)]
    active.sort(key=lambda h: (-h.confidence, -h.last_revised_at.timestamp()))
    for h in active:
        items.append(HypothesisItem(
            id=h.id, statement=h.statement, type=h.type, category=h.category, confidence=Confidence(h.confidence),
            basis=h.basis, sensitivity=h.sensitivity, private=h.private,
            times_raised=sorted((r for hid in hypotheses.lineage(conn, h.id) for r in raised.get(hid, [])),
                                key=lambda r: r.raised_at),       # includes raises of the items it replaced
            agenda_ids=follow_ups.get(h.id, []), updated_at=h.last_revised_at))   # open agenda items only
    items.extend(sorted(facts.current_facts(conn), key=lambda f: f.mentioned_at, reverse=True))
    return RelevantContext(items=items, retrieval_note=RETRIEVAL_NOTE)


# --------------------------------------------------------------------------- recall

_STOP = set("""a about after again all also am an and any are as at be been but by can could did do does for from
had has have he her him his how i i'd i'm if in is it it's its just like me my of on or our said say she so
some tell than that the their them then there these they this to told up us was we were what when where which
who why will with would you your remember mentioned talked thing things""".split())
_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")


def _stems(text: str) -> set[str]:
    out = set()
    for w in _WORD.findall(text.lower()):
        w = re.sub(r"'s$", "", w)
        if w in _STOP or len(w) < 3:
            continue
        out.add(w[:5] if len(w) > 5 else w)        # "meeting"/"meetings" -> "meeti"
    return out


def _excerpt(text: str, terms: set[str], max_chars: int = 300) -> str:
    """The sentences of the user's own words that contain a query term, verbatim."""
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    hits = [s for s in sentences if _stems(s) & terms] or sentences
    excerpt = " ".join(hits)
    return excerpt if len(excerpt) <= max_chars else excerpt[:max_chars - 1].rstrip() + "…"


def recall(conn: sqlite3.Connection, query: str, limit: int = 5) -> list[SharedFact | EpisodeSnippet]:
    terms = _stems(query)
    if not terms or limit < 1:
        return []
    scored: list[tuple[int, float, SharedFact | EpisodeSnippet]] = []
    for f in facts.current_facts(conn):
        score = len(_stems(f"{f.subject} {f.fact}") & terms)
        if score:
            scored.append((score, f.mentioned_at.timestamp(), f))
    rows = conn.execute("SELECT id, conversation_id, user_text, at FROM episode WHERE response_mode <> ?",
                        (ResponseMode.SAFETY.value,))
    for r in rows:
        score = len(_stems(r["user_text"]) & terms)
        if score:
            at = db.from_db_time(r["at"])
            scored.append((score, at.timestamp(), EpisodeSnippet(
                episode_id=r["id"], conversation_id=r["conversation_id"],
                excerpt=_excerpt(r["user_text"], terms), at=at)))
    scored.sort(key=lambda s: (-s[0], -s[1]))
    return [item for _, _, item in scored[:limit]]
