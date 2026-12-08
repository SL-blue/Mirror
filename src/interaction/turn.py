"""One user turn, end to end: handle_turn(). Person B.

The order (docs/missions/B-interaction.md, Phase 2; CLAUDE.md section 4):
  0. safety check (HR-1)                      -> crisis: SAFETY mode, steps 1-3 skipped, nothing raised
  1. get_relevant_context + get_due_agenda, then the hard-rule filters (HR-3 to HR-7)
  2. the director (prompts/director.md), then enforce_decision (HR-2, HR-8); on any director failure: REFLECT
  3. the reaction to last turn's raise -> record_response, in the background, with retries
  4. the voice (prompts/voice.md via converse; the recall tool only if the director set use_recall);
     HR-10 checked on the built prompt
  5. one transaction: the conversation_turn row, exactly one director_log row, interaction_state
  6. the Episode -> record_observation, in the background (and mark_agenda_done for addressed agenda items)

Talks to the understanding side only through UnderstandingAPI. Every time comes from src.clock (latencies are
durations, measured with time.monotonic).
"""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from pydantic import ValidationError

from src import clock
from src.contract import (ConversationState, Episode, HypothesisItem, ResponseMode, SharedFact, Turn,
                          UnderstandingAPI, UserReaction)
from src.interaction import background as bg
from src.interaction import director_prompt, safety, store
from src.study import ratings
from src.interaction.director_schema import DirectorDecision, HoldNote, RaiseInstruction
from src.interaction.hard_rules import FilterResult, enforce_decision, filter_candidates, next_repair_block
from src.interaction import safety_resources
from src.interaction.store import DirectorLogRow, LastRaised, TurnRow
from src.interaction.voice_prompt import (PROMPT_NAME as VOICE, RECALL_TOOL, build_voice_variables,
                                          find_hr10_leaks, recall_for_voice)
from src.llm import LLM, LLMError, load_prompt

log = logging.getLogger(__name__)

HISTORY_TURNS = 10                         # REVIEW: turns of this conversation the director and the voice see
MAX_MESSAGE_CHARS = 4000                   # REVIEW
RESPONSE_RETRY_DELAYS = (0.2, 0.5, 1.0, 2.0)   # seconds between the 5 attempts of record_response
CONVERSATION_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
APOLOGY_REPLY = "Sorry, I couldn't put a reply together just now. Could you say that again?"   # REVIEW

# Modes the director may not choose for a turn the user started (code turns them into REFLECT).
_NOT_FOR_USER_TURNS = {ResponseMode.CHECK_IN, ResponseMode.SAFETY}


class HR10Violation(RuntimeError):
    """The code-built voice prompt still leaked held or internal content after the fallback. A bug."""


@dataclass
class TurnDeps:
    understanding: UnderstandingAPI
    safety_llm: LLM
    director_llm: LLM
    voice_llm: LLM
    data_dir: str | Path | None = None
    background: bg.Background = field(default_factory=bg.shared)
    sleep: Callable[[float], None] = time.sleep
    registry_path: str | Path | None = None   # the study registry (default: MIRROR_REGISTRY_PATH or data/)
    require_consent: bool = False             # the app sets True: the scheduler skips anyone without consent
    rng: Callable[[], float] = random.random  # the 1-in-5 rating sample (src/study/ratings.py); tests fix it


@dataclass(frozen=True)
class TurnResult:
    reply: str
    conversation_id: str
    episode_id: str
    turn_index: int
    response_mode: ResponseMode
    raised_item_id: str | None
    rating_asked: str | None = None     # 'raised' | 'random' | None: the page shows the rating question


_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def turn_lock(participant_id: str) -> threading.Lock:
    """One turn at a time per participant in this process (the UNIQUE indexes are the backstop). Check-ins and
    nightly reflection take the same lock (src/interaction/checkins.py, scheduler.py)."""
    with _locks_guard:
        return _locks.setdefault(participant_id, threading.Lock())


def new_conversation_id() -> str:
    return f"c_{uuid.uuid4().hex[:16]}"


def handle_turn(participant_id: str, conversation_id: str, user_message: str, deps: TurnDeps) -> TurnResult:
    """Answer one user message. Raises ValueError for an empty or too long message or a bad conversation id,
    and LookupError for an unknown participant."""
    if not user_message or not user_message.strip():
        raise ValueError("the message is empty")
    if len(user_message) > MAX_MESSAGE_CHARS:
        raise ValueError(f"the message is longer than {MAX_MESSAGE_CHARS} characters")
    if not CONVERSATION_ID.match(conversation_id):
        raise ValueError(f"not a conversation id: {conversation_id!r}")
    with turn_lock(participant_id):
        conn = store.open_participant(participant_id, deps.data_dir)
        try:
            return _Turn(conn, participant_id, conversation_id, user_message, deps).run()
        finally:
            conn.close()


class _Turn:
    def __init__(self, conn, participant_id: str, conversation_id: str, message: str, deps: TurnDeps):
        self.conn, self.pid, self.cid, self.message, self.deps = conn, participant_id, conversation_id, message, deps
        self.problems: list[str] = []
        self.models: dict[str, str] = {}
        self.recall_calls: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ the steps

    def run(self) -> TurnResult:
        now = clock.now()
        prefs = store.get_preferences(self.conn, self.pid)
        state = store.get_state(self.conn, self.pid)
        history = store.recent_turns(self.conn, self.cid, HISTORY_TURNS)
        turn_index = store.next_turn_index(self.conn, self.cid)
        episode_id = f"ep_{uuid.uuid4().hex[:16]}"

        # 0. safety (HR-1)
        check = safety.check(self.deps.safety_llm, [(t.user_text, t.assistant_text) for t in history], self.message)
        if check.problem:
            self.problems.append(check.problem)
        if check.model:
            self.models["safety"] = check.model
        # Fail closed (decision 0024): if the check itself failed, treat the turn as a SAFETY turn. Nothing is
        # retrieved or raised, and a fixed reply says plainly that Mirror couldn't read the message, with the
        # resources (safety_resources.check_failed_reply); the voice isn't asked to answer what it can't judge.
        fail_closed = check.problem is not None
        crisis = check.crisis or fail_closed

        context_hyps: list[HypothesisItem] = []
        result = FilterResult([], [])
        decision: DirectorDecision | None = None
        fallback = False
        director_version: str | None = None
        latency_director: int | None = None
        due_ids: set[str] = set()

        if not crisis:
            # 1. retrieve, then the hard rules
            ctx = self.deps.understanding.get_relevant_context(ConversationState(
                participant_id=self.pid, conversation_id=self.cid, current_message=self.message,
                recent_turns=_contract_turns(history), now=now))
            context_hyps = [i for i in ctx.items if isinstance(i, HypothesisItem)]
            due = self.deps.understanding.get_due_agenda(self.pid, now)
            due_ids = {a.id for a in due}
            result = filter_candidates(ctx.items, prefs, state, now)
            last_raised = self._last_raised(state, context_hyps)

            # 2. the director
            variables = director_prompt.build_director_variables(
                prefs, history, self.message, last_raised, result.hypotheses, result.facts, due, now,
                store.participant_timezone(self.conn))
            started = time.monotonic()
            try:
                out = self.deps.director_llm.complete(director_prompt.PROMPT_NAME, variables, DirectorDecision)
                decision, director_version = out.output, out.prompt_version
                self.models["director"] = out.model
            except (LLMError, ValidationError) as e:
                log.error("director failed: %s", type(e).__name__)
                self.problems.append(f"director failed, fell back to reflect: {type(e).__name__}: {e}"[:300])
                decision = _fallback_decision(result)
                director_version = load_prompt(director_prompt.PROMPT_NAME).version
                fallback = True
            latency_director = int((time.monotonic() - started) * 1000)
            enforced = enforce_decision(decision, result, prefs,
                                        last_raised.id if last_raised is not None else None, due_ids)
            decision, fallback = enforced.decision, fallback or enforced.fallback_applied
            self.problems += enforced.problems
            decision = self._post_checks(decision)

            # 3. the reaction to last turn's raise
            if decision.reaction_to_last_raise is not None and decision.response_mode != ResponseMode.SAFETY:
                decision = self._record_reaction(decision, now)

        mode = ResponseMode.SAFETY if crisis else decision.response_mode
        raise_ = None
        if decision is not None and decision.raise_items:
            instr = decision.raise_items[0]
            raise_ = (instr, next(h for h in result.hypotheses if h.id == instr.item_id))
        facts = [f for f in result.facts if decision is not None and f.id in decision.facts_to_use]

        # 4. the voice
        started = time.monotonic()
        use_recall = decision is not None and decision.use_recall and mode != ResponseMode.SAFETY
        if fail_closed:
            reply, raise_, voice_version = safety_resources.check_failed_reply(), None, None
            self.problems.append("safety check failed: fail closed, fixed reply with resources (decision 0024)")
        else:
            reply, mode, raise_, voice_version = self._voice(mode, prefs, history, facts, raise_, context_hyps,
                                                             use_recall)
        latency_voice = int((time.monotonic() - started) * 1000)
        raised_id = raise_[0].item_id if raise_ is not None else None

        # 5. store the turn: conversation_turn, exactly one director_log row, interaction_state
        turn = TurnRow(self.cid, turn_index, episode_id, self.message, reply, mode.value, "user", clock.now())
        log_row = DirectorLogRow(
            participant_id=self.pid, episode_id=episode_id, turn_index=turn_index, safety_step0=crisis,
            candidates_before=[h.id for h in context_hyps] + [f.id for f in result.facts],
            filtered=[f.as_log() for f in result.filtered],
            candidates_after=[h.id for h in result.hypotheses] + [f.id for f in result.facts],
            decision=decision.model_dump(mode="json") if decision is not None else None,
            validation_problems=self.problems, fallback_applied=fallback, recall_calls=self.recall_calls,
            director_prompt_version=director_version, voice_prompt_version=voice_version, models=self.models,
            latency_ms_director=latency_director, latency_ms_voice=latency_voice,
            rating_asked=ratings.should_ask(mode, raised_id, self.deps.rng,
                                          random_asked=ratings.random_asked_in(self.conn, self.cid)),
            safety_check_failed=fail_closed)
        store.commit_turn(
            self.conn, self.pid, turn, log_row,
            last_raised=LastRaised(raised_id, episode_id, turn_index) if raised_id else None,
            repair_block_turns_left=next_repair_block(state.repair_block_turns_left, mode, user_turn=True),
            current_conversation_id=self.cid)

        # 6. the episode, in the background
        episode = Episode(id=episode_id, participant_id=self.pid, conversation_id=self.cid, turn_index=turn_index,
                          user_text=self.message, assistant_text=reply, response_mode=mode,
                          surfaced_item_ids=[raised_id] if raised_id else [], initiated_by="user", at=turn.at)
        self.deps.background.submit(self.deps.understanding.record_observation, episode, key=self.pid)
        if decision is not None and mode != ResponseMode.SAFETY:
            for agenda_id in decision.agenda_addressed:
                self.deps.background.submit(self.deps.understanding.mark_agenda_done, self.pid, agenda_id, key=self.pid)
        return TurnResult(reply, self.cid, episode_id, turn_index, mode, raised_id, log_row.rating_asked)

    # ------------------------------------------------------------------ helpers

    def _last_raised(self, state: store.InteractionState, context_hyps: Sequence[HypothesisItem]
                     ) -> HypothesisItem | None:
        """The item raised in the previous turn, if that turn was in this conversation and the item is still
        active. Looked up in the unfiltered context, because HR-4 usually filters it."""
        lr = state.last_raised
        if lr is None or store.conversation_of(self.conn, lr.episode_id) != self.cid:
            return None
        return next((h for h in context_hyps if h.id == lr.item_id), None)

    def _post_checks(self, decision: DirectorDecision) -> DirectorDecision:
        """Rules for a user turn that enforce_decision doesn't know about:
        - safety_concern (the director's HR-1 backup): SAFETY mode, the raise dropped, no reaction recorded;
        - check_in or safety chosen as a mode for a user turn: REFLECT (offer_hypothesis if it raises)."""
        data = decision.model_dump()
        if decision.safety_concern:
            data["held"] += [HoldNote(item_id=r.item_id, reason="dropped by code: safety concern (HR-1)").model_dump()
                             for r in decision.raise_items]
            data.update(response_mode=ResponseMode.SAFETY, raise_items=[], reaction_to_last_raise=None,
                        agenda_addressed=[])
            self.problems.append("director flagged a safety concern: SAFETY mode (HR-1)")
        elif decision.response_mode in _NOT_FOR_USER_TURNS:
            # A raise keeps its mode's meaning (offer_hypothesis); anything else becomes REFLECT.
            fallback = ResponseMode.OFFER_HYPOTHESIS if decision.raise_items else ResponseMode.REFLECT
            self.problems.append(f"mode {decision.response_mode.value} is not for a user turn; used {fallback.value}")
            data.update(response_mode=fallback)
        else:
            return decision
        return DirectorDecision.model_validate(data)

    def _record_reaction(self, decision: DirectorDecision, now) -> DirectorDecision:
        """Send the labeled reaction to the understanding side, in the background. The user's words must be
        verbatim: if the director's quote isn't in the message, the whole message is used instead."""
        seen = decision.reaction_to_last_raise
        words = seen.user_words.strip()
        if not words or words not in self.message:
            self.problems.append("reaction user_words were not a verbatim quote; used the whole message")
            words = self.message
            decision = decision.model_copy(update={"reaction_to_last_raise": seen.model_copy(
                update={"user_words": words})})
        reaction = UserReaction(kind=seen.kind, user_words=words, conversation_id=self.cid, at=now, labeled_by="llm")
        self.deps.background.submit(record_response_with_retries, self.deps.understanding, self.pid,
                                    seen.hypothesis_id, reaction, self.deps.sleep, key=self.pid)
        return decision

    def _voice(self, mode: ResponseMode, prefs, history: Sequence[TurnRow], facts: list[SharedFact],
               raise_: tuple[RaiseInstruction, HypothesisItem] | None, context_hyps: Sequence[HypothesisItem],
               use_recall: bool = False):
        """Build the voice prompt, check HR-10, call the voice. Returns (reply, mode, raise_, prompt version).
        On an HR-10 leak the prompt is rebuilt once with no raise and no facts in REFLECT (SAFETY stays SAFETY);
        a second leak raises HR10Violation. On a voice failure a fixed reply is sent and the raise is dropped."""
        prompt = load_prompt(VOICE)
        variables = None
        for attempt in (1, 2):
            raised_id = raise_[0].item_id if raise_ is not None else None
            held = [h for h in context_hyps if h.id != raised_id]
            variables = build_voice_variables(mode, prefs, self.message, facts, raise_,
                                              safety_resources=safety_resources.voice_instruction() if mode == ResponseMode.SAFETY else None,
                                              recall_offered=use_recall,
                                              their_words=[t.user_text for t in history if t.user_text] + [self.message],
                                              earlier_idea_in_history=_raised_in(history))
            # The user's own message is part of the conversation, not code-built text: it is left out of the
            # check (they may write "STRONG", or say something close to a held idea themselves).
            leaks = find_hr10_leaks(*prompt.render({**variables, "current_message": ""}), held)
            if not leaks:
                break
            log.error("HR-10 leak in the voice prompt: %s", leaks)
            self.problems += [f"HR-10: {p}" for p in leaks]
            if attempt == 2:
                raise HR10Violation("; ".join(leaks))
            raise_, facts = None, []
            if mode != ResponseMode.SAFETY:
                mode = ResponseMode.REFLECT
        held = [h for h in context_hyps if raise_ is None or h.id != raise_[0].item_id]
        # The recall tool only when the director said the person refers to something from before (use_recall).
        tools = [RECALL_TOOL] if use_recall else None
        try:
            out = self.deps.voice_llm.converse(VOICE, variables, _messages(history), tools,
                                               self._recall_handler(held) if tools else None)
        except LLMError as e:
            log.error("voice failed: %s", type(e).__name__)
            self.problems.append(f"voice failed, sent a fixed reply: {type(e).__name__}: {e}"[:300])
            if mode == ResponseMode.SAFETY:
                return safety_resources.fallback_reply(), mode, None, prompt.version
            return APOLOGY_REPLY, (ResponseMode.REFLECT if raise_ is not None else mode), None, prompt.version
        self.models["voice"] = out.model
        return out.text, mode, raise_, out.prompt_version

    def _recall_handler(self, held: Sequence[HypothesisItem]):
        def handler(name: str, tool_input: dict[str, Any]) -> Any:
            if name != RECALL_TOOL["name"]:
                raise ValueError(f"unknown tool {name}")
            query = str(tool_input.get("query", "")).strip()[:200]
            shown, ids = recall_for_voice(self.deps.understanding.recall(self.pid, query))
            kept, kept_ids = [], []
            for item, item_id in zip(shown, ids):
                leaks = find_hr10_leaks(json.dumps(item), "", held)
                if leaks:
                    self.problems += [f"HR-10 (recall result dropped): {p}" for p in leaks]
                    continue
                kept.append(item)
                kept_ids.append(item_id)
            self.recall_calls.append({"query": query, "returned_ids": kept_ids})
            return kept
        return handler


# --------------------------------------------------------------------------- module helpers

def record_response_with_retries(api: UnderstandingAPI, participant_id: str, hypothesis_id: str,
                                 reaction: UserReaction, sleep: Callable[[float], None] = time.sleep) -> bool:
    """record_response, retried while the raising turn isn't stored yet (A's RaiseNotFound, a LookupError):
    record_observation of the previous turn may still be running. After the last attempt the failure is logged;
    the words are still in that turn's director_log.decision."""
    for delay in (*RESPONSE_RETRY_DELAYS, None):
        try:
            api.record_response(participant_id, hypothesis_id, reaction)
            return True
        except LookupError as e:
            if delay is None:
                log.error("record_response for %s gave up after %d attempts: %s", hypothesis_id,
                          len(RESPONSE_RETRY_DELAYS) + 1, e)
                return False
            sleep(delay)
    return False


def _fallback_decision(result: FilterResult) -> DirectorDecision:
    """What the turn uses when the director fails: REFLECT, nothing raised, every candidate held (HR-8)."""
    return DirectorDecision(
        response_mode=ResponseMode.REFLECT, mode_reason="fallback: the director call failed",
        held=[HoldNote(item_id=h.id, reason="the director call failed; nothing raised (HR-8)")
              for h in result.hypotheses])


def _contract_turns(history: Sequence[TurnRow]) -> list[Turn]:
    turns: list[Turn] = []
    for t in history:
        if t.user_text is not None:
            turns.append(Turn(role="user", text=t.user_text, at=t.at))
        turns.append(Turn(role="assistant", text=t.assistant_text, at=t.at))
    return turns[-20:]                      # ConversationState allows at most 20


def _raised_in(history: Sequence[TurnRow]) -> bool:
    """Whether a turn in the history the voice sees raised an idea (EARLIER_IDEA_LINE, E-078). Once the raising
    turn scrolls out of HISTORY_TURNS, so does the remark, and the line goes with it. (With HISTORY_TURNS = 10,
    every Mirror reply in `history` survives _contract_turns' cap of 20 messages.)"""
    return any(t.response_mode == ResponseMode.OFFER_HYPOTHESIS.value for t in history)


def _messages(history: Sequence[TurnRow]) -> list[dict[str, str]]:
    return [{"role": t.role, "content": t.text} for t in _contract_turns(history)]
