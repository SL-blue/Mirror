"""The understanding side's implementation of UnderstandingAPI (src/contract.py).

The interaction side depends only on the Protocol; this class is what it will get at integration.
Each call opens the participant's own file, does its work, and closes it, so calls are safe to
run from background threads.

Concurrency (PR review, Lan): the pipeline steps that wait on Claude (record_observation's steps 2-5 and
reflect) take a per-participant lock, so two runs for the same person never overlap in this process;
delete_participant takes it too. Saving the episode happens BEFORE the lock, so a turn is stored at once
even while an earlier turn is still being analysed (record_response needs it). record_response never
waits on the lock. The lock only covers one process: every read-then-write also happens inside a
BEGIN IMMEDIATE transaction that re-reads what it changes (src/db.py write_transaction), which covers
several processes too.

Built: every UnderstandingAPI method (including mark_agenda_done, added to the contract after the PR
review), plus two that are not in the contract: reflect (the nightly job, triggered by hand in the
prototype) and export_participant / delete_participant (for B's consent and withdraw flow).
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from pathlib import Path

from src.contract import (AgendaItem, Confidence, ConversationState, Episode, EpisodeSnippet,
                          RelevantContext, ResponseMode, SharedFact, UserReaction)
from src.llm import LLM, ClaudeLLM
from src.understanding import agenda, episodic, evaluation, facts, feedback, hypotheses, reflection, retrieval, store

log = logging.getLogger(__name__)

_locks: dict[Path, threading.Lock] = {}
_locks_guard = threading.Lock()


def participant_lock(participant_id: str, data_dir: str | Path | None = None) -> threading.Lock:
    """One lock per participant file, shared by every Understanding instance in this process."""
    key = store.participant_path(participant_id, data_dir).resolve()
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


class Understanding:
    def __init__(self, data_dir: str | Path | None = None, llm: LLM | None = None):
        self.data_dir = data_dir
        self._llm = llm

    @property
    def llm(self) -> LLM:
        if self._llm is None:          # created on first use, so nothing needs credentials until then
            self._llm = ClaudeLLM()
        return self._llm

    # ------------------------------------------------------------------ recorded input

    def record_observation(self, episode: Episode) -> None:
        """Log a finished turn, then build on it: summary-after-reasoning order (CLAUDE.md principle 4).

        1. Save the episode (always first, so an LLM failure never loses the raw record).
        2. Extract shared facts from it.
        3. Propose hypotheses from the recent episodes (status = proposed, no confidence; decision 0015).
        4. Evaluate every proposed hypothesis: active with a confidence, or retracted.
        5. Plan follow-ups (agenda), only if this turn stored a fact or activated a hypothesis.
        Steps 2-5 are skipped for safety-mode turns, for repeats, and for turns with no user message (a check-in
        opener: only Mirror spoke, and Mirror's words are never evidence); each one's failure is logged
        without stopping the others.
        Callers must not rely on any of this within the same turn (see the contract).
        """
        conn = store.open_participant(episode.participant_id, self.data_dir)
        try:
            if not episodic.save_episode(conn, episode):
                return                     # a retry of a stored turn: already processed
        finally:
            conn.close()
        if episode.response_mode == ResponseMode.SAFETY:
            return                         # crisis content is never mined (CLAUDE.md section 9)
        if not episode.user_text.strip():
            return                         # e.g. a check-in opener: nothing the person said, so nothing to mine
        with participant_lock(episode.participant_id, self.data_dir):
            self._analyse(episode)

    def _analyse(self, episode: Episode) -> None:
        """Steps 2-5 of record_observation. The caller holds the participant's lock."""
        try:
            conn = store.open_participant(episode.participant_id, self.data_dir)
        except store.UnknownParticipant:
            return                         # deleted while this turn waited for the lock
        try:
            news = []                      # did this turn add anything worth following up?
            steps = (("fact extraction", lambda: news.append(bool(facts.extract_facts(conn, episode, self.llm)))),
                     ("hypothesis generation", lambda: hypotheses.generate_hypotheses(conn, episode, self.llm)),
                     ("evaluation", lambda: news.append(bool(
                         evaluation.evaluate_proposed(conn, self.llm, trigger=episode.id).activated))),
                     ("agenda planning", lambda: any(news) and agenda.plan_agenda(conn, episode, self.llm)))
            for name, step in steps:
                try:
                    step()
                except Exception:          # the episode is stored; a failed step must not break the turn
                    log.exception("%s failed for episode %s", name, episode.id)
        finally:
            conn.close()

    def record_response(self, participant_id: str, hypothesis_id: str, reaction: UserReaction) -> None:
        """Store the user's reaction to a raised hypothesis, in their words, and weigh it as evidence.
        Never deletes the hypothesis or changes its status (see src/understanding/feedback.py).
        Raises feedback.RaiseNotFound if the turn that raised it isn't stored yet: retry later."""
        conn = store.open_participant(participant_id, self.data_dir)
        try:
            feedback.record_response(conn, hypothesis_id, reaction)
        finally:
            conn.close()

    # ------------------------------------------------------------------ reads

    def get_relevant_context(self, state: ConversationState,
                             min_confidence: Confidence = Confidence.SPECULATIVE) -> RelevantContext:
        """Active hypotheses (with raise history) and current facts. Decides nothing about what is said."""
        conn = store.open_participant(state.participant_id, self.data_dir)
        try:
            return retrieval.relevant_context(conn, state, min_confidence)
        finally:
            conn.close()

    def recall(self, participant_id: str, query: str, limit: int = 5) -> list[SharedFact | EpisodeSnippet]:
        """The voice's lookup: facts and the user's past words. Never hypotheses."""
        conn = store.open_participant(participant_id, self.data_dir)
        try:
            return retrieval.recall(conn, query, limit)
        finally:
            conn.close()

    def get_due_agenda(self, participant_id: str, now: datetime) -> list[AgendaItem]:
        """Open agenda items due at `now` (time-bounded: between due_at and expires_at; persistent: review_at
        passed). Time-bounded items whose expires_at has passed are closed as expired on the way."""
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware (use src.clock.now())")
        conn = store.open_participant(participant_id, self.data_dir)
        try:
            return agenda.due_items(conn, now)
        finally:
            conn.close()

    def mark_agenda_done(self, participant_id: str, agenda_id: str) -> AgendaItem:
        """The chat side addressed an agenda item. Time-bounded: closed as done. Persistent: stays open,
        next review moves forward. Proposed for the contract (docs/requests.md)."""
        conn = store.open_participant(participant_id, self.data_dir)
        try:
            return agenda.mark_done(conn, agenda_id)
        finally:
            conn.close()

    # ------------------------------------------------------------------ not in the contract

    def reflect(self, participant_id: str) -> "reflection.ReflectionOutcome":
        """The nightly reflection job (src/understanding/reflection.py). Run by hand in the prototype.
        Waits for any analysis of this participant's turns to finish first (the participant lock)."""
        with participant_lock(participant_id, self.data_dir):
            conn = store.open_participant(participant_id, self.data_dir)
            try:
                return reflection.reflect(conn, self.llm)
            finally:
                conn.close()

    def export_participant(self, participant_id: str, destination: str | Path) -> Path:
        """Copy everything stored for this participant into one SQLite file at `destination`."""
        return store.export_participant(participant_id, destination, self.data_dir)

    def delete_participant(self, participant_id: str) -> list[Path]:
        """Delete this participant's file. Raises if it is still there afterwards. Returns the paths removed."""
        with participant_lock(participant_id, self.data_dir):   # never mid-analysis
            return store.delete_participant(participant_id, self.data_dir)
