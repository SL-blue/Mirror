"""
Mirror: the interface contract between UNDERSTANDING (belief) and INTERACTION (speech).

STATUS: DRAFT, not frozen yet. Once both people have reviewed it, change STATUS to FROZEN.
After that, any change needs both people to agree, and CONTRACT_VERSION goes up by one.

Rules this contract enforces (see CLAUDE.md, section 2):
- It passes facts about beliefs and history across. It never passes decisions.
  Nothing here says "say this", and no field records whether an item is visible.
  The disclosure layer works that out from the fields below.
- A user's reaction to a hypothesis is recorded as evidence. The understanding side weighs it;
  it never overwrites the belief.
- Every timestamp comes from the simulated clock (src/clock.py), never from datetime.now().

Lines marked "REVIEW:" are choices made in this draft for the two of you to confirm or change.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Annotated, Literal, Protocol, Union

from pydantic import BaseModel, ConfigDict, Field

CONTRACT_VERSION = 1  # still a draft; becomes 1 for real when frozen


class _Model(BaseModel):
    # Objects are immutable once they cross the boundary, and unknown fields are rejected.
    model_config = ConfigDict(frozen=True, extra="forbid")


# --------------------------------------------------------------------------- enums

class Confidence(int, Enum):
    """The discrete five-level anchored scale. Every hypothesis also needs a `basis` note.

    REVIEW: these labels are placeholders. Swap in your own anchor names and definitions
    from the schema design. The integer order (1 = weakest) is what code relies on.
    """
    SPECULATIVE = 1   # a single weak signal
    TENTATIVE = 2     # a few signals, other explanations still plausible
    MODERATE = 3      # recurring pattern across contexts
    STRONG = 4        # consistent pattern, few counter-signals
    ESTABLISHED = 5   # repeatedly confirmed, including by how the user reacts


class SensitivityTrajectory(str, Enum):
    # Stored and passed across, but the prototype does not use it yet.
    EASING = "easing"
    STABLE = "stable"
    INTENSIFYING = "intensifying"
    UNCLEAR = "unclear"


class LifecycleMode(str, Enum):
    # The prototype only builds TIME_BOUNDED and PERSISTENT.
    TIME_BOUNDED = "time-bounded"
    OPPORTUNITY_BOUNDED = "opportunity-bounded"
    PERSISTENT = "persistent"
    RECURRENT = "recurrent"


class ReactionKind(str, Enum):
    """A coarse label for how the user reacted when a hypothesis was raised.
    Always kept together with the user's own words, which are the actual evidence."""
    ACCEPTED = "accepted"
    PARTLY = "partly"            # accepted some of it, pushed back on some of it
    REJECTED = "rejected"
    DEFLECTED = "deflected"      # changed the subject, joked, avoided it
    IGNORED = "ignored"          # no engagement at all
    UNCLEAR = "unclear"


class ResponseMode(str, Enum):
    """The form of help the interaction side chose for a turn. Logged in each episode."""
    LISTEN = "listen"
    REFLECT = "reflect"
    ASK = "ask"
    OFFER_HYPOTHESIS = "offer_hypothesis"
    SUGGEST_ACTION = "suggest_action"
    PRACTICAL_HELP = "practical_help"
    REPAIR = "repair"
    CHECK_IN = "check_in"
    SAFETY = "safety"            # the crisis guardrail took over


# --------------------------------------------------------------------------- shared pieces

class Turn(_Model):
    role: Literal["user", "assistant"]
    text: str
    at: datetime


class Sensitivity(_Model):
    """EMOTIONAL sensitivity: how raising this topic tends to land for THIS user.
    It is a stable property of the topic for this person, not their mood right now.
    How it would land at this moment (contextual sensitivity) is NOT stored; the disclosure layer judges it.

    This is a separate concept from information privacy; see the `private` flag on items.
    An absent Sensitivity (None on an item) means the topic isn't tender.
    """
    description: str                 # what is sensitive about it, and why
    types: list[str] = Field(min_length=1)
    # REVIEW: types are free-text tags for now, e.g. "unresolved-emotional-territory", "self-image-touch".
    # Replace with an Enum once the list of kinds is fixed.
    trajectory: SensitivityTrajectory = SensitivityTrajectory.UNCLEAR  # stored, not used in the prototype


class RaiseRecord(_Model):
    """One occasion on which Mirror brought an item up, and how the user reacted."""
    raised_at: datetime
    conversation_id: str
    reaction: ReactionKind | None = None   # None = reaction not recorded yet
    user_words: str | None = None


# --------------------------------------------------------------------------- returned context

class HypothesisItem(_Model):
    """A Layer 2 interpretive item, as the interaction side sees it."""
    kind: Literal["hypothesis"] = "hypothesis"
    id: str
    statement: str
    type: str          # epistemological: what kind of claim this is. REVIEW: make this an Enum once the list is fixed
    category: str      # organizational: which area of life. REVIEW: make this an Enum once the list is fixed
    confidence: Confidence
    basis: str         # required: why Mirror holds this, at this confidence
    sensitivity: Sensitivity | None = None   # emotional sensitivity; None = not a tender topic
    private: bool = False                    # information sensitivity: keep out of study logs and screens others may see
    times_raised: list[RaiseRecord] = Field(default_factory=list)  # oldest first; empty = never raised
    agenda_ids: list[str] = Field(default_factory=list)
    updated_at: datetime


class SharedFact(_Model):
    """Shared context: plain facts for natural recall, with no interpretation attached
    (people, events, things the user said). They have no confidence scale.

    REVIEW: decided to return these in the same list as hypotheses, told apart by `kind`,
    rather than through a separate call, so the interaction side gets all of it in one call.
    """
    kind: Literal["fact"] = "fact"
    id: str
    subject: str        # e.g. "Mei (sister)", "thesis deadline"
    fact: str           # e.g. "Starting a new job in January"
    source_episode_id: str
    mentioned_at: datetime
    private: bool = False   # e.g. health details, or a third party's situation; handle with care in recall and logs


class EpisodeSnippet(_Model):
    """An excerpt of a past turn, returned by recall()."""
    kind: Literal["episode"] = "episode"
    episode_id: str
    conversation_id: str
    excerpt: str            # the relevant part, verbatim
    at: datetime


ContextItem = Annotated[Union[HypothesisItem, SharedFact], Field(discriminator="kind")]


class ConversationState(_Model):
    """What the interaction side sends when it asks for relevant context.

    REVIEW: sends the current message plus the last few turns, not a summary.
    (Summarizing first would break "summary after reasoning".)
    """
    participant_id: str
    conversation_id: str
    current_message: str
    recent_turns: list[Turn] = Field(default_factory=list, max_length=20)
    now: datetime


class RelevantContext(_Model):
    items: list[ContextItem]
    # REVIEW: with naive retrieval, understanding may return every item at or above
    # min_confidence and leave the selection to disclosure. This field says which happened.
    retrieval_note: str = ""


# --------------------------------------------------------------------------- recorded input

class Episode(_Model):
    """One conversation turn: what the user said and what Mirror answered.

    REVIEW: recorded once per turn, not once per message, which means fewer LLM calls.
    """
    id: str
    participant_id: str
    conversation_id: str
    turn_index: int
    user_text: str                       # "" when only Mirror spoke (a check-in opener): stored, never mined
    assistant_text: str
    response_mode: ResponseMode
    surfaced_item_ids: list[str] = Field(default_factory=list)  # items Mirror brought up this turn
    initiated_by: Literal["user", "mirror"] = "user"            # "mirror" = a proactive check-in
    at: datetime


class UserReaction(_Model):
    kind: ReactionKind
    user_words: str          # the user's own words, verbatim; this is the evidence
    conversation_id: str
    at: datetime
    labeled_by: Literal["llm", "user"] = "llm"  # "user" = the user clicked "this is wrong" in the beliefs view


# --------------------------------------------------------------------------- agenda

class AgendaItem(_Model):
    id: str
    description: str                 # e.g. "Ask how the job interview went"
    lifecycle_mode: LifecycleMode
    due_at: datetime | None = None   # earliest time to act
    expires_at: datetime | None = None   # TIME_BOUNDED items only
    review_at: datetime | None = None    # PERSISTENT items only
    linked_item_ids: list[str] = Field(default_factory=list)  # hypotheses or facts it follows up on
    created_at: datetime


# --------------------------------------------------------------------------- the interface

class UnderstandingAPI(Protocol):
    """Implemented by src/understanding (the real model) and by tests/fixtures (the stub).
    The interaction side depends ONLY on this Protocol.

    REVIEW: every call takes participant_id, because each participant has their own SQLite file.
    """

    def get_relevant_context(
        self, state: ConversationState, min_confidence: Confidence = Confidence.SPECULATIVE
    ) -> RelevantContext:
        """Return what Mirror knows that may matter right now. Must not decide what gets said."""
        ...

    def recall(self, participant_id: str, query: str, limit: int = 5) -> list[SharedFact | EpisodeSnippet]:
        """The reply-writing LLM's read-only lookup tool, for when the user refers to something the
        retrieved context missed ("remember what I said about my thesis?").
        Searches shared facts and past episodes ONLY. It must never return hypotheses:
        interpretations reach the reply-writer only through the director."""
        ...

    def record_observation(self, episode: Episode) -> None:
        """Log a finished turn. Understanding may extract facts and form or revise hypotheses.
        This may run in the background: callers must not wait on, or rely on, its effects in the same turn."""
        ...

    def record_response(self, participant_id: str, hypothesis_id: str, reaction: UserReaction) -> None:
        """Record how the user reacted to a hypothesis Mirror raised. It is evidence, not a verdict:
        the item may lose confidence and gain a basis note, but it is never deleted or overwritten."""
        ...

    def get_due_agenda(self, participant_id: str, now: datetime) -> list[AgendaItem]:
        """Agenda items that are due at `now` and haven't expired. `now` comes from the simulated clock."""
        ...

    def mark_agenda_done(self, participant_id: str, agenda_id: str) -> AgendaItem:
        """The interaction side addressed this agenda item (e.g. the check-in turn asked about it).
        A TIME_BOUNDED item is closed; a PERSISTENT item stays open and its review_at moves forward.
        Says nothing about how the user answered: that arrives as an Episode through record_observation.
        Added in the draft by agreement of A and B (PR review, 2026-12-06)."""
        ...
