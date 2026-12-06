"""A fixture-backed stub of the understanding side: an in-memory UnderstandingAPI (src/contract.py).

The interaction side develops and tests against this, so the two halves can be built separately (CLAUDE.md
section 4). It loads one persona from tests/fixtures/personas/<P>.json.

What it copies from the real Understanding (and tests/contract/ checks both behave the same at the contract):
- get_relevant_context: ACTIVE hypotheses at or above min_confidence, highest first, then current facts,
  newest first. No disclosure filtering. times_raised is built from episodes' surfaced_item_ids plus the
  reaction labeled for each raise; a beliefs-view reaction (labeled_by="user") is not a raise.
- recall: facts and the user's own words in non-safety episodes, by word overlap. Never hypotheses.
- record_response: a llm-labeled reaction with no raising episode in that conversation raises LookupError
  (the real side raises feedback.RaiseNotFound, a LookupError). Rejected -1, accepted +1 (approximately the
  real rules); the item is never removed.
- get_due_agenda / mark_agenda_done: the real lifecycle rules for time-bounded and persistent items.

What it does NOT do: form or revise beliefs from episodes (record_observation only stores the episode).
Tests that need a different belief call set_item() or add_raise().
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from src import clock
from src.contract import (AgendaItem, Confidence, ConversationState, Episode, EpisodeSnippet, HypothesisItem,
                          RaiseRecord, ReactionKind, RelevantContext, ResponseMode, SharedFact, UserReaction)

PERSONAS_DIR = Path(__file__).resolve().parent / "personas"
DEFAULT_REVIEW_EVERY_DAYS = 7
RETRIEVAL_NOTE = "stub: every active hypothesis at or above min_confidence and every current fact (fixtures)"


class StubUnknownParticipant(LookupError):
    pass


class StubRaiseNotFound(LookupError):
    pass


def load_persona(name: str) -> dict[str, Any]:
    """The raw fixture for P1, P2 or P3."""
    return json.loads((PERSONAS_DIR / f"{name}.json").read_text(encoding="utf-8"))


def _t(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


@dataclass
class _Hyp:
    id: str
    statement: str
    type: str
    category: str
    confidence: int | None
    basis: str | None
    sensitivity: dict | None
    private: bool
    status: str
    updated_at: datetime


@dataclass
class _Agenda:
    item: AgendaItem
    status: str = "open"
    review_every_days: int | None = None


@dataclass
class _Reaction:
    hypothesis_id: str
    episode_id: str | None
    reaction: UserReaction


@dataclass
class StubUnderstanding:
    """One persona's understanding side, in memory. Implements UnderstandingAPI."""
    persona: str
    participant_id: str = ""
    timezone: str = ""
    hypotheses: dict[str, _Hyp] = field(default_factory=dict)
    facts: list[SharedFact] = field(default_factory=list)
    agenda: dict[str, _Agenda] = field(default_factory=dict)
    episodes: list[Episode] = field(default_factory=list)
    reactions: list[_Reaction] = field(default_factory=list)

    @classmethod
    def from_persona(cls, name: str) -> "StubUnderstanding":
        raw = load_persona(name)
        stub = cls(persona=raw["persona"], participant_id=raw["participant_id"], timezone=raw["timezone"])
        for h in raw["hypotheses"]:
            stub.hypotheses[h["id"]] = _Hyp(
                h["id"], h["statement"], h["type"], h["category"], h["confidence"], h["basis"], h["sensitivity"],
                h["private"], h["status"], _t(h["updated_at"]))
        stub.facts = [SharedFact(id=f["id"], subject=f["subject"], fact=f["fact"],
                                 source_episode_id=f["source_episode_id"], mentioned_at=_t(f["mentioned_at"]),
                                 private=f["private"]) for f in raw["facts"]]
        for a in raw["agenda"]:
            item = AgendaItem(id=a["id"], description=a["description"], lifecycle_mode=a["lifecycle_mode"],
                              due_at=_t(a["due_at"]), expires_at=_t(a["expires_at"]), review_at=_t(a["review_at"]),
                              linked_item_ids=a["linked_item_ids"], created_at=_t(a["created_at"]))
            stub.agenda[a["id"]] = _Agenda(item, review_every_days=a.get("review_every_days"))
        for e in raw["episodes"]:
            stub.episodes.append(Episode(participant_id=stub.participant_id, surfaced_item_ids=[], **e))
        return stub

    # ------------------------------------------------------------------ helpers for tests (not the contract)

    def _check(self, participant_id: str) -> None:
        if participant_id != self.participant_id:
            raise StubUnknownParticipant(f"the {self.persona} stub holds {self.participant_id}, not {participant_id}")

    def set_item(self, item_id: str, **changes: Any) -> None:
        """Change a hypothesis for a test case, e.g. set_item("h_x", confidence=2, sensitivity=None)."""
        h = self.hypotheses[item_id]
        for k, v in changes.items():
            if not hasattr(h, k):
                raise AttributeError(k)
            setattr(h, k, int(v) if k == "confidence" and v is not None else v)

    def add_raise(self, item_id: str, at: datetime, reaction: ReactionKind | None = None,
                  user_words: str = "", conversation_id: str | None = None) -> str:
        """Record a turn that raised `item_id` at `at` (and, optionally, the next turn's reaction to it),
        through the same calls the interaction side makes. Returns the episode id."""
        conv = conversation_id or f"c_raise_{len(self.episodes)}"
        ep_id = f"ep_raise_{len(self.episodes)}"
        self.record_observation(Episode(
            id=ep_id, participant_id=self.participant_id, conversation_id=conv, turn_index=0,
            user_text="(a turn where Mirror raised an idea)", assistant_text="(Mirror raised it)",
            response_mode=ResponseMode.OFFER_HYPOTHESIS, surfaced_item_ids=[item_id], at=at))
        if reaction is not None:
            self.record_response(self.participant_id, item_id, UserReaction(
                kind=reaction, user_words=user_words or f"({reaction.value})", conversation_id=conv,
                at=at + timedelta(minutes=1)))
        return ep_id

    # ------------------------------------------------------------------ UnderstandingAPI

    def _times_raised(self, item_id: str) -> list[RaiseRecord]:
        out = []
        for e in sorted(self.episodes, key=lambda e: (e.at, e.turn_index)):
            if item_id not in e.surfaced_item_ids:
                continue
            labeled = [r for r in self.reactions if r.episode_id == e.id and r.hypothesis_id == item_id]
            last = labeled[-1].reaction if labeled else None
            out.append(RaiseRecord(raised_at=e.at, conversation_id=e.conversation_id,
                                   reaction=last.kind if last else None, user_words=last.user_words if last else None))
        return out

    def _item(self, h: _Hyp) -> HypothesisItem:
        return HypothesisItem(
            id=h.id, statement=h.statement, type=h.type, category=h.category, confidence=Confidence(h.confidence),
            basis=h.basis, sensitivity=h.sensitivity, private=h.private, times_raised=self._times_raised(h.id),
            agenda_ids=[a.item.id for a in self.agenda.values() if a.status == "open" and h.id in a.item.linked_item_ids],
            updated_at=h.updated_at)

    def get_relevant_context(self, state: ConversationState,
                             min_confidence: Confidence = Confidence.SPECULATIVE) -> RelevantContext:
        self._check(state.participant_id)
        active = [h for h in self.hypotheses.values() if h.status == "active" and h.confidence >= int(min_confidence)]
        active.sort(key=lambda h: (-h.confidence, -h.updated_at.timestamp()))
        facts = sorted(self.facts, key=lambda f: f.mentioned_at, reverse=True)
        return RelevantContext(items=[self._item(h) for h in active] + facts, retrieval_note=RETRIEVAL_NOTE)

    def recall(self, participant_id: str, query: str, limit: int = 5) -> list[SharedFact | EpisodeSnippet]:
        self._check(participant_id)
        terms = _words(query)
        if not terms or limit < 1:
            return []
        scored: list[tuple[int, float, SharedFact | EpisodeSnippet]] = []
        for f in self.facts:
            if score := len(_words(f"{f.subject} {f.fact}") & terms):
                scored.append((score, f.mentioned_at.timestamp(), f))
        for e in self.episodes:
            if e.response_mode != ResponseMode.SAFETY and (score := len(_words(e.user_text) & terms)):
                scored.append((score, e.at.timestamp(), EpisodeSnippet(
                    episode_id=e.id, conversation_id=e.conversation_id, excerpt=e.user_text, at=e.at)))
        scored.sort(key=lambda s: (-s[0], -s[1]))
        return [item for _, _, item in scored[:limit]]

    def record_observation(self, episode: Episode) -> None:
        self._check(episode.participant_id)
        if any(e.id == episode.id for e in self.episodes):
            return                                    # a retry of a stored turn
        self.episodes.append(episode)

    def record_response(self, participant_id: str, hypothesis_id: str, reaction: UserReaction) -> None:
        self._check(participant_id)
        if hypothesis_id not in self.hypotheses:
            raise LookupError(f"no hypothesis {hypothesis_id}")
        raising = [e for e in self.episodes if e.conversation_id == reaction.conversation_id
                   and hypothesis_id in e.surfaced_item_ids and e.at <= reaction.at]
        episode_id = max(raising, key=lambda e: (e.at, e.turn_index)).id if raising else None
        if episode_id is None and reaction.labeled_by == "llm":
            raise StubRaiseNotFound(f"no episode in {reaction.conversation_id} raised {hypothesis_id} yet")
        if any(r.hypothesis_id == hypothesis_id and r.reaction == reaction for r in self.reactions):
            return                                    # an identical reaction sent twice is stored once
        self.reactions.append(_Reaction(hypothesis_id, episode_id, reaction))
        h = self.hypotheses[hypothesis_id]
        if h.status != "active":
            return
        if reaction.kind == ReactionKind.REJECTED:
            h.confidence = max(1, h.confidence - 1)
        elif reaction.kind == ReactionKind.ACCEPTED:
            h.confidence = min(4, h.confidence + 1)  # the real side needs 2 acceptances for ESTABLISHED
        if reaction.kind in (ReactionKind.REJECTED, ReactionKind.ACCEPTED, ReactionKind.PARTLY):
            h.basis = f"{h.basis} User {reaction.kind.value}: \"{reaction.user_words}\""
        h.updated_at = reaction.at

    def get_due_agenda(self, participant_id: str, now: datetime) -> list[AgendaItem]:
        self._check(participant_id)
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware (use src.clock.now())")
        due = []
        for a in self.agenda.values():
            it = a.item
            if a.status != "open":
                continue
            if it.lifecycle_mode.value == "time-bounded":
                if it.expires_at <= now:
                    a.status = "expired"
                elif it.due_at is None or it.due_at <= now:
                    due.append(it)
            elif it.lifecycle_mode.value == "persistent" and it.review_at <= now:
                due.append(it)
        return sorted(due, key=lambda i: (i.due_at or i.review_at or i.created_at, i.created_at))

    def mark_agenda_done(self, participant_id: str, agenda_id: str) -> AgendaItem:
        self._check(participant_id)
        if agenda_id not in self.agenda:
            raise LookupError(f"no agenda item {agenda_id}")
        a = self.agenda[agenda_id]
        if a.status != "open":
            raise ValueError(f"agenda item {agenda_id} is already {a.status}")
        if a.item.lifecycle_mode.value == "persistent":
            days = a.review_every_days or DEFAULT_REVIEW_EVERY_DAYS
            a.item = a.item.model_copy(update={"review_at": clock.now() + timedelta(days=days)})
        else:
            a.status = "done"
        return a.item


_STOP = {"the", "a", "an", "and", "or", "i", "my", "me", "you", "your", "what", "did", "do", "about", "to", "of",
         "is", "it", "in", "on", "at", "for", "that", "this", "tell", "told", "said", "remember", "again"}


def _words(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in _STOP and len(w) > 1}
