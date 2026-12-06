"""The evaluation step (decision 0015): every `proposed` hypothesis becomes `active` or `retracted`.

    proposed -> active      with a confidence (1-5) and a basis
    proposed -> retracted   with a basis saying why

The LLM judges (prompts/evaluate_hypotheses.md); this code enforces the rules:
- Only `proposed` items are touched. `active -> retracted` belongs to reflection alone.
- A newly activated item is capped at MODERATE (3). STRONG needs the user to have engaged with the item
  and ESTABLISHED needs their confirmation (docs/confidence-and-sensitivity.md); a proposed item has never
  been raised, so neither is possible yet.
- The basis must cite evidence: if it names no episode id, the evidence ids are appended.
- Every changed field writes a revision row (trigger_kind = evaluation).
- The LLM call happens outside any transaction. The writes happen in one BEGIN IMMEDIATE transaction that
  re-reads each item first: an item that is no longer `proposed` (another run got there first) is left alone.
An item the LLM leaves out stays proposed and is evaluated next time.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from src import clock, db
from src.contract import Confidence, ResponseMode
from src.llm import LLM
from src.understanding import episodic, hypotheses
from src.understanding.revision import apply_changes

log = logging.getLogger(__name__)
PROMPT = "evaluate_hypotheses"
NEW_ITEM_MAX_CONFIDENCE = Confidence.MODERATE
RECENT_EPISODES = hypotheses.RECENT_EPISODES


# --------------------------------------------------------------------------- what the LLM returns

class Evaluation(BaseModel):
    hypothesis_id: str
    decision: Literal["activate", "retract"]
    confidence: Literal[1, 2, 3, 4, 5] | None = Field(default=None, description="Required for activate; null for retract")
    basis: str
    complicating_episode_ids: list[str] = Field(default_factory=list)


class EvaluationBatch(BaseModel):
    evaluations: list[Evaluation] = Field(default_factory=list)


# --------------------------------------------------------------------------- outcome (for tests, evals, the demo)

@dataclass
class EvaluationOutcome:
    activated: dict[str, int] = field(default_factory=dict)          # id -> confidence stored
    retracted: list[str] = field(default_factory=list)
    capped: dict[str, tuple[int, int]] = field(default_factory=dict)  # id -> (asked, stored)
    ignored: list[tuple[str, str]] = field(default_factory=list)      # (id, reason)
    still_proposed: list[str] = field(default_factory=list)
    prompt_version: str | None = None


# --------------------------------------------------------------------------- rendering

_CREATED_NOTE = re.compile(r"^\S+ v[\d.]+: ")


def _rationale(conn: sqlite3.Connection, h: hypotheses.Hypothesis) -> str:
    created = next((r for r in hypotheses.revisions(conn, h.id) if r["field"] == "created"), None)
    return _CREATED_NOTE.sub("", created["note"]) if created and created["note"] else "(none recorded)"


def _render_proposed(conn: sqlite3.Connection, items: list[hypotheses.Hypothesis]) -> str:
    out = []
    for h in items:
        tender = f"\n  tender topic: {h.sensitivity.description}" if h.sensitivity else ""
        against = f"; points against it: {', '.join(h.complicating_evidence)}" if h.complicating_evidence else ""
        out.append(f"- {h.id} · {h.type} · {h.category} · {h.statement}\n"
                   f"  cites: {', '.join(h.supporting_evidence)}{against}\n"
                   f"  proposer's rationale: {_rationale(conn, h)}{tender}")
    return "\n".join(out)


# --------------------------------------------------------------------------- the step

def evaluate_proposed(conn: sqlite3.Connection, llm: LLM, trigger: str | None = None) -> EvaluationOutcome:
    """Evaluate every proposed hypothesis. `trigger` (e.g. the episode id that prompted the run) goes
    in the revision notes. No LLM call is made when nothing is proposed."""
    pending = hypotheses.list_hypotheses(conn, "proposed")
    if not pending:
        return EvaluationOutcome()

    tz_name = conn.execute("SELECT timezone FROM participant").fetchone()["timezone"]
    episodes = [e for e in episodic.list_episodes(conn) if e.response_mode != ResponseMode.SAFETY]
    cited = {i for h in pending for i in h.supporting_evidence + h.complicating_evidence}
    recent = {e.id for e in episodes[-RECENT_EPISODES:]}
    shown = [e for e in episodes if e.id in cited or e.id in recent]
    shown_ids = {e.id for e in shown}

    result = llm.complete(PROMPT, {
        "timezone": tz_name,
        "proposed_hypotheses": _render_proposed(conn, pending),
        "turns": hypotheses._render_turns(shown, ZoneInfo(tz_name)),
    }, EvaluationBatch)

    outcome = EvaluationOutcome(prompt_version=result.prompt_version)
    by_id = {h.id: h for h in pending}
    decided: set[str] = set()
    now = clock.now()
    note_base = f"{PROMPT} {result.prompt_version}" + (f", after {trigger}" if trigger else "")

    def ignore(hid: str, reason: str) -> None:
        outcome.ignored.append((hid, reason))
        log.info("%s: ignored decision for %s: %s", note_base, hid, reason)

    with db.write_transaction(conn):
        for ev in result.output.evaluations:
            h = by_id.get(ev.hypothesis_id)
            if h is None:
                ignore(ev.hypothesis_id, "not a proposed hypothesis (only reflection can retract an active one)")
                continue
            if h.id in decided:
                ignore(h.id, "a second decision for the same item")
                continue
            h = hypotheses.get_hypothesis(conn, h.id)          # fresh, under the write lock
            if h.status != "proposed":
                ignore(h.id, f"already {h.status}: another run evaluated it while this one waited")
                decided.add(h.id)
                continue
            basis = ev.basis.strip()
            if not basis:
                ignore(h.id, "empty basis")
                continue
            if ev.decision == "activate" and ev.confidence is None:
                ignore(h.id, "activate without a confidence")
                continue

            against = [i for i in ev.complicating_episode_ids if i in shown_ids and i not in h.supporting_evidence]
            complicating = list(dict.fromkeys(h.complicating_evidence + against))
            evidence = h.supporting_evidence + complicating
            if not any(re.search(rf"\b{re.escape(i)}\b", basis) for i in evidence):
                basis = f"{basis} (Evidence: {', '.join(evidence)}.)"

            note = note_base
            changes: dict = {"basis": basis, "complicating_evidence": complicating}
            if ev.decision == "activate":
                confidence = min(ev.confidence, NEW_ITEM_MAX_CONFIDENCE.value)
                if confidence != ev.confidence:
                    outcome.capped[h.id] = (ev.confidence, confidence)
                    note += (f"; confidence capped from {ev.confidence} to {confidence}: "
                             f"never raised, so STRONG and ESTABLISHED aren't possible yet")
                changes.update(status="active", confidence=confidence)
                outcome.activated[h.id] = confidence
            else:
                changes.update(status="retracted")
                outcome.retracted.append(h.id)
            apply_changes(conn, h.id, now, changes, "evaluation", None, note)
            decided.add(h.id)

    outcome.still_proposed = [hid for hid in by_id if hid not in decided]
    for hid in outcome.still_proposed:
        log.info("%s: no decision for %s; it stays proposed", note_base, hid)
    return outcome
