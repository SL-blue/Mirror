"""The beliefs view: what Mirror believes about the person, and "this is wrong" (decision 0021). Person B.

Showing a belief is a disclosure, so:
- everyday_view (the web page): an active belief is shown only if the rules about *what* may be said allow it:
  HR-5's floors through hard_rules.confidence_floor (nothing SPECULATIVE; tender items only at MODERATE or above;
  with interpretations=light nothing below MODERATE), and with interpretations=none (HR-6) nothing, with a note.
  Timing rules (HR-3, HR-4, HR-7) don't apply to a list the person opens themselves.
- full_view (the exit interview, with the researcher present; `python -m src.api.dev beliefs <id> --full`):
  every active belief.
- Both: never a `private` belief; only the statement and how sure Mirror is, in words. Never the basis, the
  sensitivity, ids in text or enum labels.

The contract has no call that lists beliefs, so active_beliefs() reads get_relevant_context, which returns every
active belief while retrieval is naive (docs/requests.md asks A for a list_beliefs call; only that function
changes).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from src.contract import Confidence, ConversationState, HypothesisItem, ReactionKind, UnderstandingAPI, UserReaction
from src.interaction.hard_rules import confidence_floor
from src.interaction.store import Preferences

CONVERSATION_ID = "beliefs-view"          # the conversation id a "this is wrong" click is recorded under
MAX_WORDS_CHARS = 1000

HOW_SURE = {   # REVIEW: wording
    Confidence.SPECULATIVE: "a hunch",
    Confidence.TENTATIVE: "a tentative guess",
    Confidence.MODERATE: "fairly sure",
    Confidence.STRONG: "quite sure",
    Confidence.ESTABLISHED: "sure",
}
NO_INTERPRETATIONS_NOTE = ("You asked Mirror not to share what it notices about you, so nothing is shown here. "
                           "You can change that in Settings.")


@dataclass(frozen=True)
class BeliefView:
    id: str
    statement: str
    how_sure: str


@dataclass(frozen=True)
class BeliefsPage:
    beliefs: list[BeliefView]
    note: str | None = None


def active_beliefs(api: UnderstandingAPI, participant_id: str, now: datetime) -> list[HypothesisItem]:
    """Every active belief, through the contract (see the module docstring)."""
    ctx = api.get_relevant_context(ConversationState(
        participant_id=participant_id, conversation_id=CONVERSATION_ID,
        current_message="(the person opened the list of what Mirror believes about them)", now=now))
    return [i for i in ctx.items if isinstance(i, HypothesisItem)]


def _view(item: HypothesisItem) -> BeliefView:
    return BeliefView(item.id, item.statement, HOW_SURE[item.confidence])


def everyday_view(api: UnderstandingAPI, participant_id: str, prefs: Preferences, now: datetime) -> BeliefsPage:
    if prefs.interpretations == "none":
        return BeliefsPage([], NO_INTERPRETATIONS_NOTE)
    shown = [h for h in active_beliefs(api, participant_id, now)
             if not h.private and h.confidence >= confidence_floor(h, prefs)]
    return BeliefsPage([_view(h) for h in shown])


def full_view(api: UnderstandingAPI, participant_id: str, now: datetime) -> list[BeliefView]:
    """For the exit interview only, with the researcher present. Still never a private belief."""
    return [_view(h) for h in active_beliefs(api, participant_id, now) if not h.private]


def mark_wrong(api: UnderstandingAPI, participant_id: str, prefs: Preferences, belief_id: str, words: str,
               now: datetime) -> None:
    """The person clicked "this is wrong" on a belief the everyday view shows. Recorded as evidence
    (record_response, labeled_by="user", their words verbatim or empty); the belief is never removed here.
    Raises LookupError for a belief the view isn't showing."""
    if belief_id not in {b.id for b in everyday_view(api, participant_id, prefs, now).beliefs}:
        raise LookupError(f"not a belief the view shows: {belief_id}")
    words = (words or "").strip()
    if len(words) > MAX_WORDS_CHARS:
        raise ValueError(f"longer than {MAX_WORDS_CHARS} characters")
    api.record_response(participant_id, belief_id, UserReaction(
        kind=ReactionKind.REJECTED, user_words=words, conversation_id=CONVERSATION_ID, at=now, labeled_by="user"))
