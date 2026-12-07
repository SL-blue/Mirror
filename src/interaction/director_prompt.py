"""Builds the director's prompt variables (prompts/director.md). Person B. No LLM.

The director is the one call that sees beliefs with their full metadata: ids, confidence, basis, sensitivity and
raise history. It sees only the candidates the hard rules left (src/interaction/hard_rules.py), so it can't pick
an item it isn't allowed to raise. Everything is rendered as plain readable text, not raw JSON, except the output
schema.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Sequence
from zoneinfo import ZoneInfo

from src.contract import AgendaItem, HypothesisItem, SharedFact
from src.interaction.director_schema import DirectorDecision
from src.interaction.store import Preferences, TurnRow

PROMPT_NAME = "director"

INTERPRETATIONS = {   # REVIEW: wording, with the director evals
    "none": "none (the person asked Mirror not to offer interpretations)",
    "light": "light (only gentle, tentative ideas, framed as a question)",
    "normal": "normal",
}
NOTHING = "(none)"


def render_preferences(prefs: Preferences) -> str:
    return (f"interpretations: {INTERPRETATIONS[prefs.interpretations]}; directness: {prefs.directness}; "
            f"check-ins: {prefs.checkins}")


def render_turns(turns: Sequence[TurnRow]) -> str:
    if not turns:
        return "(this is the start of the conversation)"
    lines = []
    for t in turns:
        if t.user_text is not None:
            lines.append(f"User: {t.user_text}")
        opener = " (Mirror started this conversation)" if t.initiated_by == "mirror" else ""
        lines.append(f"Mirror [{t.response_mode}]{opener}: {t.assistant_text}")
    return "\n".join(lines)


def _when(at: datetime, now: datetime, zone: ZoneInfo) -> str:
    days = (now - at).days
    ago = "today" if days < 1 else ("1 day ago" if days == 1 else f"{days} days ago")
    return f"{at.astimezone(zone):%a %Y-%m-%d %H:%M} ({ago})"


def render_hypothesis(item: HypothesisItem, now: datetime, zone: ZoneInfo) -> str:
    lines = [f"- id: {item.id}",
             f"  statement: {item.statement}",
             f"  type: {item.type}; category: {item.category}",
             f"  confidence: {item.confidence.name} ({int(item.confidence)} of 5)",
             f"  basis: {item.basis}"]
    if item.sensitivity is None:
        lines.append("  sensitivity: not tender")
    else:
        lines.append(f"  sensitivity: tender ({', '.join(item.sensitivity.types)}): {item.sensitivity.description}")
    if not item.times_raised:
        lines.append("  raise history: never raised")
    else:
        lines.append("  raise history:")
        for r in item.times_raised:
            reaction = r.reaction.value if r.reaction is not None else "no reaction recorded"
            words = f' "{r.user_words}"' if r.user_words else ""
            lines.append(f"    - {_when(r.raised_at, now, zone)}: {reaction}{words}")
    if item.agenda_ids:
        lines.append(f"  linked agenda items: {', '.join(item.agenda_ids)}")
    return "\n".join(lines)


def render_facts(facts: Sequence[SharedFact], now: datetime, zone: ZoneInfo) -> str:
    if not facts:
        return NOTHING
    return "\n" + "\n".join(f"- {f.id}: {f.subject}: {f.fact} (mentioned {_when(f.mentioned_at, now, zone)})"
                            for f in facts)


def render_agenda(items: Sequence[AgendaItem], now: datetime, zone: ZoneInfo) -> str:
    if not items:
        return NOTHING
    out = []
    for a in items:
        when = a.due_at or a.review_at
        due = f", due {_when(when, now, zone)}" if when else ""
        out.append(f"- {a.id}: {a.description} ({a.lifecycle_mode.value}{due})")
    return "\n" + "\n".join(out)


def render_last_raised(item: HypothesisItem | None) -> str:
    if item is None:
        return "nothing"
    return f"{item.id}: {item.statement}"


def build_director_variables(prefs: Preferences, turns: Sequence[TurnRow], current_message: str,
                             last_raised: HypothesisItem | None, candidates: Sequence[HypothesisItem],
                             facts: Sequence[SharedFact], due_agenda: Sequence[AgendaItem], now: datetime,
                             timezone: str) -> dict[str, str]:
    """Every placeholder of prompts/director.md. `candidates` are what the hard rules left; `last_raised` is the
    item raised in the previous turn of this conversation (it is usually filtered out by HR-4, so the caller
    looks it up in the unfiltered context)."""
    zone = ZoneInfo(timezone)
    hyps = "\n".join(render_hypothesis(h, now, zone) for h in candidates) if candidates else NOTHING
    return {
        "preferences": render_preferences(prefs),
        "recent_turns": render_turns(turns),
        "current_message": current_message,
        "last_raised_or_none": render_last_raised(last_raised),
        "candidate_hypotheses_with_full_metadata": hyps,
        "candidate_facts": render_facts(facts, now, zone),
        "due_agenda": render_agenda(due_agenda, now, zone),
        "director_json_schema": json.dumps(DirectorDecision.model_json_schema()),
    }
