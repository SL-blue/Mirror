"""Feedback as evidence: record_response() stores how the user reacted to a raised hypothesis, in their
own words, and weighs it. A reaction is evidence, never a verdict (CLAUDE.md principle 5, decision 0015):

    rejected    confidence -1 (never below 1); the basis records their words. Status never changes.
    accepted    confidence +1; the basis records their words. ESTABLISHED (5) needs at least two acceptances.
    partly      the basis records their words; confidence unchanged (mixed evidence).        REVIEW (A)
    deflected   recorded only: it says more about the topic's sensitivity than about the claim.
    ignored     recorded only.
    unclear     recorded only.

The hypothesis is never deleted and its status never changes here: only reflection retracts.
No LLM is involved. Every change writes revision rows with trigger_kind = reaction.
"""

from __future__ import annotations

import logging
import sqlite3
import uuid
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from src import clock, db
from src.contract import Confidence, ReactionKind, UserReaction
from src.understanding import hypotheses
from src.understanding.revision import apply_changes

log = logging.getLogger(__name__)

ESTABLISHED_MIN_ACCEPTANCES = 2     # REVIEW (A): "repeatedly confirmed" (docs/confidence-and-sensitivity.md)


class RaiseNotFound(LookupError):
    """No stored episode in this conversation raised this hypothesis (yet).

    record_observation may still be running in the background for the turn that raised it.
    The caller should retry later; the user's words must not be dropped."""


class ReactionRejected(ValueError):
    pass


@dataclass
class ResponseOutcome:
    reaction_id: str | None          # None when this exact reaction was already stored (a retry)
    episode_id: str | None
    confidence_before: int | None
    confidence_after: int | None
    duplicate: bool = False


def _raising_episode(conn: sqlite3.Connection, hypothesis_id: str, reaction: UserReaction) -> str | None:
    """The latest episode in the reaction's conversation, at or before it, that raised this hypothesis."""
    row = conn.execute(
        "SELECT e.id FROM episode e, json_each(e.surfaced_item_ids) s"
        " WHERE e.conversation_id = ? AND s.value = ? AND e.at <= ?"
        " ORDER BY e.at DESC, e.turn_index DESC LIMIT 1",
        (reaction.conversation_id, hypothesis_id, db.to_db_time(reaction.at))).fetchone()
    return row["id"] if row else None


def _acceptances(conn: sqlite3.Connection, hypothesis_id: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM reaction WHERE hypothesis_id = ? AND kind = 'accepted'",
                        (hypothesis_id,)).fetchone()[0]


def _basis_line(conn: sqlite3.Connection, reaction: UserReaction, episode_id: str | None,
                before: int, after: int) -> str:
    tz = ZoneInfo(conn.execute("SELECT timezone FROM participant").fetchone()["timezone"])
    local = reaction.at.astimezone(tz)
    where = f"when raised ({episode_id})" if episode_id else "from the beliefs view"
    verb = {"rejected": "rejected it", "accepted": "accepted it", "partly": "partly accepted it"}[reaction.kind.value]
    level = f"; confidence {before} -> {after}" if before != after else (
        "; confidence already at the lowest level" if reaction.kind == ReactionKind.REJECTED else "")
    end = "" if not level and reaction.user_words.rstrip()[-1:] in (".", "!", "?") else "."
    return f'{local:%b} {local.day}: user {verb} {where}: "{reaction.user_words}"{level}{end}'


def record_response(conn: sqlite3.Connection, hypothesis_id: str, reaction: UserReaction) -> ResponseOutcome:
    if reaction.at.tzinfo is None:
        raise ReactionRejected("reaction has a naive timestamp")
    if reaction.at > clock.now():
        raise ReactionRejected(f"reaction is dated {reaction.at.isoformat()}, after the simulated now; was the clock advanced?")
    # Everything from reading the item to writing it happens under SQLite's write lock, so a concurrent
    # evaluation, reflection or reaction can't slip in between (and nothing is written from a stale copy).
    with db.write_transaction(conn):
        return _record(conn, hypothesis_id, reaction)


def _record(conn: sqlite3.Connection, hypothesis_id: str, reaction: UserReaction) -> ResponseOutcome:
    h = hypotheses.get_hypothesis(conn, hypothesis_id)
    if h is None:
        raise LookupError(f"no hypothesis {hypothesis_id}")
    at = db.to_db_time(reaction.at)
    dup = conn.execute(
        "SELECT id, episode_id FROM reaction WHERE hypothesis_id = ? AND conversation_id = ? AND kind = ?"
        " AND user_words = ? AND labeled_by = ? AND at = ?",
        (hypothesis_id, reaction.conversation_id, reaction.kind.value, reaction.user_words,
         reaction.labeled_by, at)).fetchone()
    if dup:
        return ResponseOutcome(None, dup["episode_id"], h.confidence, h.confidence, duplicate=True)

    episode_id = _raising_episode(conn, hypothesis_id, reaction)
    if episode_id is None and reaction.labeled_by == "llm":
        raise RaiseNotFound(f"no episode in conversation {reaction.conversation_id} raised {hypothesis_id} "
                            f"by {reaction.at.isoformat()}; retry once record_observation has stored that turn")

    reaction_id = f"rx_{uuid.uuid4().hex[:12]}"
    before = h.confidence
    after = before
    conn.execute(
        "INSERT INTO reaction (id, hypothesis_id, episode_id, conversation_id, kind, user_words, labeled_by, at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (reaction_id, hypothesis_id, episode_id, reaction.conversation_id, reaction.kind.value,
         reaction.user_words, reaction.labeled_by, at))

    weighs = reaction.kind in (ReactionKind.REJECTED, ReactionKind.ACCEPTED, ReactionKind.PARTLY)
    if not weighs:
        return ResponseOutcome(reaction_id, episode_id, before, after)
    if h.status != "active" or before is None:
        log.info("reaction %s to %s (%s) recorded; nothing weighed because it isn't active",
                 reaction_id, hypothesis_id, h.status)
        return ResponseOutcome(reaction_id, episode_id, before, after)

    if reaction.kind == ReactionKind.REJECTED:
        after = max(Confidence.SPECULATIVE.value, before - 1)
    elif reaction.kind == ReactionKind.ACCEPTED:
        after = min(Confidence.ESTABLISHED.value, before + 1)
        if after == Confidence.ESTABLISHED.value and _acceptances(conn, hypothesis_id) < ESTABLISHED_MIN_ACCEPTANCES:
            after = Confidence.STRONG.value        # this reaction is already counted above

    line = _basis_line(conn, reaction, episode_id, before, after)
    apply_changes(conn, hypothesis_id, clock.now(), {"confidence": after, "basis": f"{h.basis} {line}"},
                  "reaction", reaction_id, f"user {reaction.kind.value} ({reaction.labeled_by} label)")
    return ResponseOutcome(reaction_id, episode_id, before, after)
