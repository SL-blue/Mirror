"""
Mirror: the director's per-turn decision. This lives inside the interaction side and is NOT part of the contract.
File: src/interaction/director_schema.py

The director is the belief-aware LLM call. It sees the candidate items with all their metadata and decides
what the reply-writer (the "voice") may use. The voice never sees this object. It sees only a prompt that
code renders from it (see render_raise_guidance).

Lines marked "REVIEW:" are draft choices.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.contract import Confidence, HypothesisItem, ReactionKind, ResponseMode


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RaiseInstruction(_Model):
    item_id: str
    framing: Literal["wonder", "observe", "name"]
    # wonder  = a tentative question ("I wonder whether…")
    # observe = point to the pattern and let the user interpret it ("I've noticed that…")
    # name    = state the interpretation directly, still open to correction
    angle: str = Field(max_length=300)  # how it connects to what the user just said


class HoldNote(_Model):
    """Why an item was held back. Logged for the study; never shown to the voice."""
    item_id: str
    reason: str = Field(max_length=200)


class ObservedReaction(_Model):
    """The user's reaction to an item raised in the PREVIOUS turn. Code turns this into record_response()."""
    hypothesis_id: str
    kind: ReactionKind
    user_words: str  # verbatim quote from the user's message


class DirectorDecision(_Model):
    response_mode: ResponseMode
    mode_reason: str = Field(max_length=300)
    raise_items: list[RaiseInstruction] = Field(default_factory=list, max_length=1)
    # REVIEW: at most ONE item raised per turn in the prototype
    held: list[HoldNote] = Field(default_factory=list)
    facts_to_use: list[str] = Field(default_factory=list)       # SharedFact ids the voice should have in mind
    agenda_addressed: list[str] = Field(default_factory=list)   # agenda ids this turn takes care of
    reaction_to_last_raise: ObservedReaction | None = None
    safety_concern: bool = False  # backup to step 0; if true, code switches to SAFETY mode

    @model_validator(mode="after")
    def _mode_matches_raise(self) -> "DirectorDecision":
        if self.raise_items and self.response_mode != ResponseMode.OFFER_HYPOTHESIS:
            raise ValueError("raise_items requires response_mode=offer_hypothesis")
        return self


def validate_against_candidates(
    decision: DirectorDecision, hypothesis_ids: set[str], fact_ids: set[str], excluded_ids: set[str]
) -> list[str]:
    """Checks the director can't break, done in code after the LLM returns.
    Returns a list of problems; if any are found, drop the raise and fall back to the mode REFLECT."""
    problems = []
    for r in decision.raise_items:
        if r.item_id not in hypothesis_ids:
            problems.append(f"raise of unknown or non-hypothesis id {r.item_id}")
        if r.item_id in excluded_ids:
            problems.append(f"raise of rule-excluded id {r.item_id}")
    for fid in decision.facts_to_use:
        if fid not in fact_ids:
            problems.append(f"unknown fact id {fid}")
    return problems


# --------------------------------------------------------------------------- rendering for the voice
# Structure becomes plain language here. The voice never sees enums, ids or held items.

HEDGE = {  # REVIEW: tune these together with your confidence anchors
    Confidence.SPECULATIVE: "This is only a faint hunch. Offer it lightly, as a question, and let it go easily.",
    Confidence.TENTATIVE: "You're unsure. Wonder aloud and invite them to correct you.",
    Confidence.MODERATE: "You've seen this a few times. You can name what you noticed, but ask whether it fits.",
    Confidence.STRONG: "You've seen this consistently. You can say it plainly, while staying open to being wrong.",
    Confidence.ESTABLISHED: "This is well established between you. You can refer to it directly.",
}

FRAMING = {
    "wonder": "Raise it as a gentle question.",
    "observe": "Describe what you've noticed and let them interpret it.",
    "name": "Say what you think is going on, and ask whether that's right.",
}


_ID_TOKEN = re.compile(r"\b(?:ep|h|f|ag|rx|rev|refl|c|p)_[A-Za-z0-9_-]+")
_EMPTY_PARENS = re.compile(r"\s*\(\s*(?:[,;]\s*)*\)")


def scrub_ids(text: str) -> str:
    """Remove internal ids (e.g. "(ep_14, ep_19)") from text the voice will see. The basis cites episodes by id."""
    return re.sub(r"\s{2,}", " ", _EMPTY_PARENS.sub("", _ID_TOKEN.sub("", text))).strip()


def render_raise_guidance(instr: RaiseInstruction, item: HypothesisItem) -> str:
    lines = [
        f"You may bring up this idea: {item.statement}",
        f"Why you think so (use only if they ask): {scrub_ids(item.basis)}",
        f"How it connects to now: {scrub_ids(instr.angle)}",
        HEDGE[item.confidence],
        FRAMING[instr.framing],
    ]
    if item.sensitivity:
        lines.append(f"This is a tender topic for them ({scrub_ids(item.sensitivity.description)}). "
                     "Be gentle, and drop it if they pull back.")
    return "\n".join(lines)
