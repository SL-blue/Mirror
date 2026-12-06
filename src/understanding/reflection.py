"""Nightly reflection (D4, decision 0015): step back and review every active and retracted hypothesis.

    active    -> superseded   a sharper version replaces it (a new active item, or another active item)
    active    -> retracted    wrong, shown by counter-evidence beyond the user's say-so
    retracted -> active       new evidence dated after the retraction

This is the ONLY place an active item is retracted or a retracted one comes back. The LLM judges
(prompts/reflect.md); this code enforces the rules:
- "Beyond the user's say-so": a retraction needs at least one counter-evidence turn that is neither a turn
  where Mirror raised the item nor the person's reply right after it. Rejections already lowered confidence
  (feedback.py); on their own they never retract (U-008).
- A reactivation needs a turn the item never cited, dated after its retraction, and restarts at no more
  than TENTATIVE (REVIEW).
- A replacement is a new statement that has never been raised, so it is capped at MODERATE, like any new
  item (evaluation.NEW_ITEM_MAX_CONFIDENCE). It is NOT tied to the old item's confidence: reactions to the
  old wording lowered that, and they stay in the old item's history (REVIEW). It inherits the old item's
  sensitivity and private flag (a sharper statement doesn't make a tender topic less tender).
- Every change writes revision rows (trigger_kind = reflection, trigger_id = the run id).
- The LLM judged a snapshot. The writes happen in one BEGIN IMMEDIATE transaction that re-reads each item:
  one revised since the snapshot (e.g. a reaction arrived meanwhile) is skipped and reviewed next night.
- Raise history follows the lineage: a replacement's say-so turns include those of the items it replaced.
Afterwards the agenda is tidied: overdue time-bounded items expire, and persistent items that only
followed up on items no longer active are closed.

Run by hand in the prototype (`Understanding.reflect`); APScheduler can call the same function nightly.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import uuid
from dataclasses import dataclass, field
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from src import clock, db
from src.contract import Confidence, ResponseMode
from src.llm import LLM
from src.understanding import agenda, episodic, hypotheses
from src.understanding.evaluation import NEW_ITEM_MAX_CONFIDENCE
from src.understanding.hypotheses import Category, HypothesisType
from src.understanding.revision import apply_changes

log = logging.getLogger(__name__)
PROMPT = "reflect"
RECENT_EPISODES = 40
REACTIVATED_MAX_CONFIDENCE = Confidence.TENTATIVE


# --------------------------------------------------------------------------- what the LLM returns

class Replacement(BaseModel):
    statement: str
    type: HypothesisType
    category: Category
    confidence: Literal[1, 2, 3, 4, 5]


class ReflectionDecision(BaseModel):
    hypothesis_id: str
    action: Literal["keep", "supersede", "retract", "reactivate"]
    reason: str
    counter_evidence_ids: list[str] = Field(default_factory=list, description="retract: turns that show it's wrong")
    new_evidence_ids: list[str] = Field(default_factory=list, description="reactivate or supersede: supporting turns")
    replacement: Replacement | None = None
    superseded_by_id: str | None = None
    confidence: Literal[1, 2, 3, 4, 5] | None = Field(default=None, description="reactivate: the new confidence")


class ReflectionBatch(BaseModel):
    decisions: list[ReflectionDecision] = Field(default_factory=list)


@dataclass
class ReflectionOutcome:
    run_id: str = ""
    kept: list[str] = field(default_factory=list)
    superseded: dict[str, str] = field(default_factory=dict)         # old id -> new id
    retracted: list[str] = field(default_factory=list)
    reactivated: dict[str, int] = field(default_factory=dict)        # id -> confidence
    ignored: list[tuple[str, str]] = field(default_factory=list)     # (id, reason)
    agenda_expired: list[str] = field(default_factory=list)
    agenda_closed: list[str] = field(default_factory=list)
    prompt_version: str | None = None


# --------------------------------------------------------------------------- what the LLM sees

def _raises(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """hypothesis id -> the episodes where Mirror raised it."""
    out: dict[str, list[str]] = {}
    for r in conn.execute("SELECT s.value AS hid, e.id FROM episode e, json_each(e.surfaced_item_ids) s"
                          " ORDER BY e.at, e.turn_index"):
        out.setdefault(r["hid"], []).append(r["id"])
    return out


def say_so_turns(conn: sqlite3.Connection, hypothesis_id: str) -> set[str]:
    """Turns that only carry the person's say-so about an item: each turn that raised it, and the next turn
    in the same conversation (their reply)."""
    out: set[str] = set()
    raises = _raises(conn)
    for raised in [e for hid in hypotheses.lineage(conn, hypothesis_id) for e in raises.get(hid, [])]:
        ep = conn.execute("SELECT conversation_id, turn_index FROM episode WHERE id = ?", (raised,)).fetchone()
        out.add(raised)
        nxt = conn.execute("SELECT id FROM episode WHERE conversation_id = ? AND turn_index > ?"
                           " ORDER BY turn_index LIMIT 1", (ep["conversation_id"], ep["turn_index"])).fetchone()
        if nxt:
            out.add(nxt["id"])
    return out


def _render_active(conn: sqlite3.Connection, items: list[hypotheses.Hypothesis], tz: ZoneInfo) -> str:
    raises = _raises(conn)
    out = []
    for h in items:
        family = hypotheses.lineage(conn, h.id)       # its own history plus that of the items it replaced
        reacts = []
        for r in conn.execute(f"SELECT kind, user_words, episode_id, at FROM reaction WHERE hypothesis_id IN"
                              f" ({','.join('?' * len(family))}) ORDER BY at, rowid", family):
            when = db.from_db_time(r["at"]).astimezone(tz)
            where = f"raised in {r['episode_id']}" if r["episode_id"] else "beliefs view"
            reacts.append(f"{when:%a %b} {when.day}: {r['kind']} ({where}): \"{r['user_words']}\"")
        out.append(f"- {h.id} · {h.type} · {h.category} · confidence {h.confidence} · {h.statement}\n"
                   f"  basis: {h.basis}\n"
                   f"  cites: {', '.join(h.supporting_evidence) or 'none'}"
                   f"{'; against: ' + ', '.join(h.complicating_evidence) if h.complicating_evidence else ''}\n"
                   f"  raised in: {', '.join(e for i in family for e in raises.get(i, [])) or 'never'}"
                   f"{' (including as ' + ', '.join(family[1:]) + ', which it replaced)' if family[1:] else ''}\n"
                   f"  reactions: {'; '.join(reacts) or 'none'}")
    return "\n".join(out) or "(none)"


def _render_retracted(items: list[hypotheses.Hypothesis], tz: ZoneInfo) -> str:
    out = []
    for h in items:
        when = h.last_revised_at.astimezone(tz)
        out.append(f"- {h.id} · {h.statement}\n  retracted {when:%a %b} {when.day}, {when:%H:%M}; why: {h.basis}; "
                   f"cited: {', '.join(h.supporting_evidence + h.complicating_evidence) or 'none'}")
    return "\n".join(out) or "(none)"


def _render_turns(episodes, tz: ZoneInfo, raises: dict[str, list[str]]) -> str:
    raised_in: dict[str, list[str]] = {}
    for hid, eps in raises.items():
        for e in eps:
            raised_in.setdefault(e, []).append(hid)
    lines = []
    for e in episodes:
        local = e.at.astimezone(tz)
        mark = f" · raised {', '.join(raised_in[e.id])}" if e.id in raised_in else ""
        lines.append(f"- {e.id} · {local:%a %b} {local.day}, {local:%H:%M}{mark}\n"
                     f"  person: {e.user_text}\n  Mirror: {e.assistant_text}")
    return "\n".join(lines)


def _cites(text: str, ids: list[str]) -> bool:
    return any(re.search(rf"\b{re.escape(i)}\b", text) for i in ids)


# --------------------------------------------------------------------------- the job

def reflect(conn: sqlite3.Connection, llm: LLM) -> ReflectionOutcome:
    now = clock.now()
    run_id = f"refl_{uuid.uuid4().hex[:10]}"
    outcome = ReflectionOutcome(run_id=run_id)
    active = hypotheses.list_hypotheses(conn, "active")
    retracted = hypotheses.list_hypotheses(conn, "retracted")

    if active or retracted:
        tz_name = conn.execute("SELECT timezone FROM participant").fetchone()["timezone"]
        tz = ZoneInfo(tz_name)
        episodes = [e for e in episodic.list_episodes(conn) if e.response_mode != ResponseMode.SAFETY]
        cited = {i for h in active + retracted for i in h.supporting_evidence + h.complicating_evidence}
        recent = {e.id for e in episodes[-RECENT_EPISODES:]}
        shown = [e for e in episodes if e.id in cited or e.id in recent]
        shown_at = {e.id: e.at for e in shown}
        raises = _raises(conn)

        result = llm.complete(PROMPT, {
            "timezone": tz_name,
            "active": _render_active(conn, active, tz),
            "retracted": _render_retracted(retracted, tz),
            "turns": _render_turns(shown, tz, raises),
        }, ReflectionBatch)
        outcome.prompt_version = result.prompt_version
        note_base = f"{PROMPT} {result.prompt_version}, {run_id}"
        local = now.astimezone(tz)
        day = f"{local:%b} {local.day}"
        by_id = {h.id: h for h in active + retracted}
        decided: set[str] = set()

        def ignore(hid: str, reason: str) -> None:
            outcome.ignored.append((hid, reason))
            log.info("%s: ignored decision for %s: %s", note_base, hid, reason)

        with db.write_transaction(conn):
            for d in result.output.decisions:
                h = by_id.get(d.hypothesis_id)
                reason = d.reason.strip()
                if h is None:
                    ignore(d.hypothesis_id, "not an active or retracted hypothesis")
                    continue
                if h.id in decided:
                    ignore(h.id, "a second decision for the same item")
                    continue
                fresh = hypotheses.get_hypothesis(conn, h.id)  # under the write lock
                if (fresh.status, fresh.last_revised_at) != (h.status, h.last_revised_at):
                    ignore(h.id, "changed while reflection waited for the LLM; reviewed again next run")
                    decided.add(h.id)
                    continue
                if d.action == "keep":
                    outcome.kept.append(h.id)
                    decided.add(h.id)
                    continue
                if not reason:
                    ignore(h.id, "no reason given")
                    continue
                note = f"{note_base}: {reason}"

                if d.action == "retract":
                    if h.status != "active":
                        ignore(h.id, "only an active item can be retracted")
                        continue
                    say_so = say_so_turns(conn, h.id)
                    counter = [i for i in dict.fromkeys(d.counter_evidence_ids) if i in shown_at]
                    beyond = [i for i in counter if i not in say_so]
                    if not beyond:
                        ignore(h.id, "no counter-evidence beyond the user's say-so; it stays active")
                        continue
                    basis = f"{h.basis} {day}: retracted in reflection: {reason}"
                    if not _cites(basis, beyond):
                        basis += f" (Counter-evidence: {', '.join(beyond)}.)"
                    apply_changes(conn, h.id, now, {
                        "status": "retracted", "basis": basis,
                        "complicating_evidence": list(dict.fromkeys(h.complicating_evidence + counter))},
                        "reflection", run_id, note)
                    outcome.retracted.append(h.id)

                elif d.action == "reactivate":
                    if h.status != "retracted":
                        ignore(h.id, "only a retracted item can be reactivated")
                        continue
                    old = set(h.supporting_evidence + h.complicating_evidence)
                    new = [i for i in dict.fromkeys(d.new_evidence_ids)
                           if i in shown_at and i not in old and shown_at[i] > h.last_revised_at]
                    if not new:
                        ignore(h.id, "no new evidence dated after the retraction")
                        continue
                    confidence = min(d.confidence or 1, REACTIVATED_MAX_CONFIDENCE.value)
                    basis = (f"{h.basis} {day}: reactivated in reflection on new evidence: {reason}")
                    if not _cites(basis, new):
                        basis += f" (New evidence: {', '.join(new)}.)"
                    apply_changes(conn, h.id, now, {
                        "status": "active", "confidence": confidence, "basis": basis,
                        "supporting_evidence": h.supporting_evidence + new}, "reflection", run_id, note)
                    outcome.reactivated[h.id] = confidence

                elif d.action == "supersede":
                    if h.status != "active":
                        ignore(h.id, "only an active item can be superseded")
                        continue
                    target = (hypotheses.get_hypothesis(conn, d.superseded_by_id)
                              if d.superseded_by_id in by_id else None)
                    if d.superseded_by_id:
                        if target is None or target.status != "active" or target.id == h.id \
                                or target.id in outcome.superseded or target.id in outcome.retracted:
                            ignore(h.id, f"superseded_by_id {d.superseded_by_id} is not another active item")
                            continue
                        new_id = target.id
                    elif d.replacement and d.replacement.statement.strip():
                        statement = d.replacement.statement.strip()
                        taken = {hypotheses._norm(x.statement) for x in active}
                        if hypotheses._norm(statement) in taken:
                            ignore(h.id, "the replacement says the same as an existing item")
                            continue
                        new_id = _create_replacement(conn, h, d.replacement, statement, reason, day,
                                                     [i for i in d.new_evidence_ids if i in shown_at],
                                                     run_id, note_base, now)
                    else:
                        ignore(h.id, "supersede needs a replacement or superseded_by_id")
                        continue
                    apply_changes(conn, h.id, now, {
                        "status": "superseded", "superseded_by": new_id,
                        "basis": f"{h.basis} {day}: superseded by {new_id} in reflection: {reason}"},
                        "reflection", run_id, note)
                    outcome.superseded[h.id] = new_id
                decided.add(h.id)

    outcome.agenda_expired = agenda.expire_overdue(conn, now)
    outcome.agenda_closed = agenda.close_orphaned_persistent(conn, now)
    return outcome


def _create_replacement(conn: sqlite3.Connection, old: hypotheses.Hypothesis, rep: Replacement, statement: str,
                        reason: str, day: str, new_evidence: list[str], run_id: str, note_base: str, now) -> str:
    """A sharper version of `old`, born active, at most MODERATE (never raised yet); same sensitivity and privacy."""
    new_id = f"h_{uuid.uuid4().hex[:12]}"
    confidence = min(rep.confidence, NEW_ITEM_MAX_CONFIDENCE.value)
    support = list(dict.fromkeys(old.supporting_evidence + new_evidence))
    basis = f"{day}: refines {old.id} in reflection: {reason}"
    if not _cites(basis, support):
        basis += f" (Evidence: {', '.join(support)}.)"
    t = db.to_db_time(now)
    conn.execute(
        "INSERT INTO hypothesis (id, created_at, last_revised_at, type, category, content, confidence, basis,"
        " sensitivity, private, supporting_evidence, complicating_evidence, status)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')",
        (new_id, t, t, rep.type, rep.category, statement, confidence, basis,
         old.sensitivity.model_dump_json() if old.sensitivity else None, int(old.private),
         json.dumps(support), json.dumps(old.complicating_evidence)))
    conn.execute(
        "INSERT INTO revision (id, item_id, at, field, old, new, trigger_kind, trigger_id, note)"
        " VALUES (?, ?, ?, 'created', NULL, ?, 'reflection', ?, ?)",
        (f"rev_{uuid.uuid4().hex[:12]}", new_id, t, json.dumps({"status": "active", "confidence": confidence,
                                                                 "replaces": old.id}),
         run_id, f"{note_base}: replaces {old.id}" + (
             f" (confidence capped from {rep.confidence} to {confidence}: never raised yet)"
             if rep.confidence > confidence else "")))
    return new_id
