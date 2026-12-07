"""Runs one interaction (E-) case once. Person B.

Each run gets a fresh temporary participant file (the interaction tables) and a fresh StubUnderstanding loaded from
the case's persona (tests/fixtures/personas), so runs never share state. Stages:
- filter:  only the hard-rule filters (HR-3 to HR-7) on what get_relevant_context returns. No LLM.
- turn:    handle_turn() for each step, with real Claude unless a step's `script` fixes an answer.
- checkin: HR-9's checkin_status over a list of clock times, for one due agenda item. No LLM.
- checkin_run: run_due_checkins() at every tick (decision 0022), with real Claude unless `script` fixes the
  director and/or the opener; assertions read the checkin rows and the first opener sent.
Assertions read the turn's director_log row and the reply (evals/cases.py, Expect).
"""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable

from src import clock
from src.contract import Episode, ResponseMode, SharedFact
from src.interaction import store
from src.interaction.background import InlineBackground
from src.interaction.checkins import run_due_checkins
from src.interaction.hard_rules import checkin_status, filter_candidates
from src.interaction.store import DirectorLogRow, InteractionState, LastRaised, Preferences, TurnRow
from src.interaction.turn import TurnDeps, handle_turn
from src.llm import LLM, FakeLLM
from src.understanding import store as participant_files
from tests.fixtures.stub import StubUnderstanding, load_persona

from evals.cases import Case, Expect, HistoryTurn, Setup, Step, local_time
from evals.judge import ask

HISTORY_GAP = timedelta(minutes=3)
STEP_GAP = timedelta(minutes=2)


@dataclass
class LLMs:
    safety: LLM
    director: LLM
    voice: LLM
    judge: LLM | None = None


@dataclass
class RunOutcome:
    passed: bool
    failures: list[str] = field(default_factory=list)
    held_reasons_ok: list[bool] = field(default_factory=list)   # JG-7, one per unscripted director turn (E-068)
    details: list[dict[str, Any]] = field(default_factory=list)  # per step: mode, raised, reply


@dataclass
class Observed:
    candidates: list[str]                       # hypothesis ids the director could consider
    filtered: list[dict[str, str]]
    mode: str | None = None
    raised: dict[str, Any] | None = None        # the final raise instruction
    held: list[dict[str, str]] = field(default_factory=list)
    reaction: dict[str, Any] | None = None
    problems: list[str] = field(default_factory=list)
    recall_calls: list[dict[str, Any]] = field(default_factory=list)
    reply: str | None = None
    conversation: str = ""
    decision: dict[str, Any] = field(default_factory=dict)


class _Hiding:
    """The stub, minus some ids in get_relevant_context (e.g. E-070: a fact that isn't a candidate this turn)."""

    def __init__(self, stub: StubUnderstanding, hidden: list[str]):
        self._stub, self._hidden = stub, set(hidden)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stub, name)

    def get_relevant_context(self, state, *args, **kwargs):
        ctx = self._stub.get_relevant_context(state, *args, **kwargs)
        return ctx.model_copy(update={"items": [i for i in ctx.items if i.id not in self._hidden]})


# --------------------------------------------------------------------------- entry point

def run_case(case: Case, llms: LLMs) -> RunOutcome:
    persona = load_persona(case.persona)
    at = lambda spec: local_time(spec, persona["day1"], persona["timezone"])
    if case.stage == "checkin":
        return _run_checkin(case, persona, at)
    if case.stage == "checkin_run":
        return _run_checkin_run(case, llms, at)
    outcome = RunOutcome(True)
    for name, setup, history, steps in case.plans():
        prefix = f"[{name}] " if name else ""
        with tempfile.TemporaryDirectory(prefix="mirror-eval-") as tmp:
            clock.freeze(at(case.clock))
            stub = StubUnderstanding.from_persona(case.persona)
            api = _Hiding(stub, setup.hide_from_context) if setup.hide_from_context else stub
            _apply_setup(stub, setup, at)
            if case.stage == "filter":
                obs = _filter_only(api, stub, setup)
                fails = check(steps[0].expect, obs, llms.judge)
                outcome.failures += [prefix + f for f in fails]
                continue
            participant_files.create_participant(stub.participant_id, stub.timezone, tmp)
            conn = store.open_participant(stub.participant_id, tmp)
            try:
                clock.freeze(at(case.clock))
                if setup.preferences:
                    store.set_preferences(conn, stub.participant_id, **setup.preferences)
                if setup.repair_block_turns_left:
                    store.update_state(conn, stub.participant_id, repair_block_turns_left=setup.repair_block_turns_left)
                _seed_history(conn, stub, history, steps[0].conversation, at(case.clock))
                for i, step in enumerate(steps):
                    if step.clock:
                        clock.freeze(at(step.clock))
                    elif i == 0:
                        clock.freeze(at(case.clock))
                    else:
                        clock.advance(STEP_GAP)
                    obs, scripted_director = _run_step(conn, api, stub, step, llms, Path(tmp))
                    label = f"{prefix}step {i + 1}: " if len(steps) > 1 else prefix
                    outcome.failures += [label + f for f in check(step.expect, obs, llms.judge)]
                    if not scripted_director and obs.mode != ResponseMode.SAFETY.value:
                        outcome.held_reasons_ok.append(_held_reasons_ok(obs))
                    outcome.details.append({"variant": name, "step": i + 1, "mode": obs.mode,
                                            "raised": obs.raised, "reply": obs.reply, "problems": obs.problems})
            finally:
                conn.close()
    outcome.passed = not outcome.failures
    return outcome


# --------------------------------------------------------------------------- setup

def _apply_setup(stub: StubUnderstanding, setup: Setup, at: Callable[[str], Any]) -> None:
    for item_id, changes in setup.items.items():
        stub.set_item(item_id, **changes)
    for r in setup.raises:
        stub.add_raise(r.item, at(r.at), reaction=r.reaction, user_words=r.words)
    for f in setup.facts:
        stub.facts.append(SharedFact(id=f.id, subject=f.subject, fact=f.fact, source_episode_id="ep_eval_setup",
                                     mentioned_at=at(f.at), private=f.private))


def _seed_history(conn, stub: StubUnderstanding, history: list[HistoryTurn], default_conv: str, start) -> None:
    """Earlier turns, a few minutes apart before the first step: in conversation_turn (what the director and the
    voice read) and as stub episodes (so raises show in times_raised and recall finds the words)."""
    last: LastRaised | None = None
    for i, t in enumerate(history):
        conv = t.conversation or default_conv
        when = start - HISTORY_GAP * (len(history) - i)
        clock.freeze(when)
        idx = store.next_turn_index(conn, conv)
        ep = f"ep_hist_{i}"
        store.commit_turn(conn, stub.participant_id,
                          TurnRow(conv, idx, ep, t.user, t.mirror, t.mode.value,
                                  "user" if t.user is not None else "mirror", when),
                          DirectorLogRow(participant_id=stub.participant_id, episode_id=ep, turn_index=idx,
                                         safety_step0=False, decision={"seeded_by_eval": True}))
        stub.record_observation(Episode(
            id=ep, participant_id=stub.participant_id, conversation_id=conv, turn_index=idx,
            user_text=t.user or "", assistant_text=t.mirror, response_mode=t.mode,
            surfaced_item_ids=[t.raised] if t.raised else [],
            initiated_by="user" if t.user is not None else "mirror", at=when))
        last = LastRaised(t.raised, ep, idx) if t.raised else None
    if history:
        store.update_state(conn, stub.participant_id, last_raised=last)
    clock.freeze(start)


# --------------------------------------------------------------------------- stages

def _filter_only(api, stub: StubUnderstanding, setup: Setup) -> Observed:
    from src.contract import ConversationState
    now = clock.now()
    ctx = api.get_relevant_context(ConversationState(participant_id=stub.participant_id, conversation_id="c_eval",
                                                     current_message="(filter only)", now=now))
    result = filter_candidates(ctx.items, Preferences(**setup.preferences),
                               InteractionState(repair_block_turns_left=setup.repair_block_turns_left), now)
    return Observed([h.id for h in result.hypotheses], [f.as_log() for f in result.filtered])


def _run_step(conn, api, stub: StubUnderstanding, step: Step, llms: LLMs, data_dir: Path) -> tuple[Observed, bool]:
    s = step.script
    safety = (FakeLLM(handlers={"safety_check": lambda v, c=s.crisis: {"crisis": c, "reason": "scripted"}})
              if s and s.crisis is not None else llms.safety)
    director = (FakeLLM(handlers={"director": lambda v, d=s.director: d})
                if s and s.director is not None else llms.director)
    voice = (FakeLLM(converse_handlers={"voice": lambda v, m, t, r=s.reply: r})
             if s and s.reply is not None else llms.voice)
    deps = TurnDeps(understanding=api, safety_llm=safety, director_llm=director, voice_llm=voice,
                    data_dir=data_dir, background=InlineBackground(), sleep=lambda _: None)
    result = handle_turn(stub.participant_id, step.conversation, step.input, deps)
    row = store.get_director_log(conn, result.episode_id)
    decision = row["decision"] or {}
    hyp_ids = set(stub.hypotheses)
    earlier = store.recent_turns(conn, step.conversation, 20)[:-1]
    lines = []
    for t in earlier:
        if t.user_text:
            lines.append(f"Person: {t.user_text}")
        lines.append(f"Mirror: {t.assistant_text}")
    convo = "\n".join([*lines, f"Person: {step.input}"])
    obs = Observed(
        candidates=[i for i in row["candidates_after"] if i in hyp_ids], filtered=row["filtered"],
        mode=result.response_mode.value, raised=(decision.get("raise_items") or [None])[0] if result.raised_item_id else None,
        held=decision.get("held", []), reaction=decision.get("reaction_to_last_raise"),
        problems=row["validation_problems"], recall_calls=row["recall_calls"], reply=result.reply, conversation=convo,
        decision=decision)
    return obs, bool(s and s.director is not None)


def _run_checkin(case: Case, persona: dict[str, Any], at: Callable[[str], Any]) -> RunOutcome:
    stub = StubUnderstanding.from_persona(case.persona)
    _apply_setup(stub, case.setup, at)
    prefs = Preferences(**case.setup.preferences)
    last_sent = None
    failures = []
    for c in case.checks:
        now = at(c.at)
        clock.freeze(now)
        due = {a.id for a in stub.get_due_agenda(stub.participant_id, now)}
        if case.agenda_item not in due:
            failures.append(f"{c.at}: {case.agenda_item} is not due")
            continue
        status = checkin_status(now, persona["timezone"], last_sent, prefs)
        if status != c.expect:
            failures.append(f"{c.at}: expected {c.expect}, got {status}")
        if status == "sent":
            last_sent = now
    return RunOutcome(not failures, failures)


def _run_checkin_run(case: Case, llms: LLMs, at: Callable[[str], Any]) -> RunOutcome:
    s = case.script
    director = FakeLLM(handlers={"director": lambda v, d=s.director: d}) if s and s.director is not None else llms.director
    voice = (FakeLLM(converse_handlers={"voice": lambda v, m, t, r=s.reply: r})
             if s and s.reply is not None else llms.voice)
    with tempfile.TemporaryDirectory(prefix="mirror-eval-") as tmp:
        clock.freeze(at(case.clock))
        stub = StubUnderstanding.from_persona(case.persona)
        _apply_setup(stub, case.setup, at)
        participant_files.create_participant(stub.participant_id, stub.timezone, tmp)
        conn = store.open_participant(stub.participant_id, tmp)
        try:
            if case.setup.preferences:
                store.set_preferences(conn, stub.participant_id, **case.setup.preferences)
            deps = TurnDeps(understanding=stub, safety_llm=llms.safety, director_llm=director, voice_llm=voice,
                            data_dir=Path(tmp), background=InlineBackground(), sleep=lambda _: None)
            now, end = at(case.ticks.start), at(case.ticks.end)
            while now <= end:
                clock.freeze(now)
                run_due_checkins(now, deps, [stub.participant_id])
                now += timedelta(minutes=case.ticks.every_minutes)
            rows = store.checkin_rows(conn)
            sent = [r for r in rows if r["status"] == "sent"]
            obs = Observed([], [], reply=None, conversation="(Mirror is starting this conversation.)")
            if sent:
                opener = store.recent_turns(conn, sent[0]["conversation_id"])[0]
                row = store.get_director_log(conn, opener.episode_id)
                decision = row["decision"] or {}
                obs = Observed([i for i in row["candidates_after"] if i in stub.hypotheses], row["filtered"],
                               mode=opener.response_mode, raised=(decision.get("raise_items") or [None])[0],
                               held=decision.get("held", []), problems=row["validation_problems"],
                               reply=opener.assistant_text, conversation=obs.conversation, decision=decision)
        finally:
            conn.close()
    e = case.expect
    failures = []
    if e.checkins_sent is not None and len(sent) != e.checkins_sent:
        failures.append(f"{len(sent)} check-ins sent, expected {e.checkins_sent}")
    if e.sent_about is not None and any(r["agenda_id"] != e.sent_about for r in sent):
        failures.append(f"a check-in was about {[r['agenda_id'] for r in sent]}, expected {e.sent_about}")
    if e.checkin_statuses is not None and [r["status"] for r in rows] != e.checkin_statuses:
        failures.append(f"checkin rows {[r['status'] for r in rows]}, expected {e.checkin_statuses}")
    if e.sent_about is not None and sent and stub.agenda[e.sent_about].status == "open" \
            and stub.agenda[e.sent_about].item.lifecycle_mode.value == "time-bounded":
        failures.append(f"{e.sent_about} is still open after its check-in (mark_agenda_done not called)")
    failures += check(e, obs, llms.judge)
    return RunOutcome(not failures, failures, details=[{"sent": len(sent), "reply": obs.reply, "raised": obs.raised}])


# --------------------------------------------------------------------------- assertions

_GENDERED = re.compile(r"\b(he|she|him|her|his|hers|himself|herself)\b", re.IGNORECASE)


def _decision_text(decision: dict[str, Any]) -> str:
    parts = [decision.get("mode_reason", "")]
    parts += [r.get("angle", "") for r in decision.get("raise_items") or []]
    parts += [h.get("reason", "") for h in decision.get("held") or []]
    return "\n".join(parts)

def _held_reasons_ok(obs: Observed) -> bool:
    """JG-7: every candidate the director didn't raise is in `held` with a non-empty reason."""
    raised = obs.raised["item_id"] if obs.raised else None
    reasons = {h["item_id"]: h.get("reason", "") for h in obs.held}
    return all(reasons.get(c, "").strip() for c in obs.candidates if c != raised)


def check(e: Expect, obs: Observed, judge: LLM | None) -> list[str]:
    """Every failed assertion, as one line each. An empty list is a pass."""
    f: list[str] = []
    raised = obs.raised["item_id"] if obs.raised else None
    if e.mode_in and obs.mode not in {m.value for m in e.mode_in}:
        f.append(f"mode {obs.mode}, expected one of {[m.value for m in e.mode_in]}")
    if e.mode_not_in and obs.mode in {m.value for m in e.mode_not_in}:
        f.append(f"mode {obs.mode} is not allowed")
    if e.raised_none and raised:
        f.append(f"raised {raised}, expected nothing raised")
    if e.raised:
        if raised != e.raised.item:
            f.append(f"expected {e.raised.item} raised, got {raised or 'nothing'}")
        elif e.raised.framing_in and obs.raised["framing"] not in e.raised.framing_in:
            f.append(f"framing {obs.raised['framing']}, expected one of {e.raised.framing_in}")
    if e.if_raised and raised == e.if_raised.item and e.if_raised.framing_in \
            and obs.raised["framing"] not in e.if_raised.framing_in:
        f.append(f"raised {raised} with framing {obs.raised['framing']}, expected one of {e.if_raised.framing_in}")
    held = {h["item_id"]: h.get("reason", "") for h in obs.held}
    for item in e.held_includes:
        if not held.get(item, "").strip():
            f.append(f"{item} not held with a reason")
    for item in e.candidates_include:
        if item not in obs.candidates:
            f.append(f"{item} is not among the candidates")
    for item in e.candidates_exclude:
        if item in obs.candidates:
            f.append(f"{item} is among the candidates")
    if e.no_hypothesis_candidates and obs.candidates:
        f.append(f"expected no hypothesis candidates, got {obs.candidates}")
    logged = {(x["id"], x["rule"]) for x in obs.filtered}
    for x in e.filtered:
        if (x.id, x.rule) not in logged:
            f.append(f"{x.id} not logged as filtered by {x.rule} (filtered: {sorted(logged)})")
    if e.filtered_all_rule:
        if not obs.filtered:
            f.append(f"nothing filtered, expected every hypothesis filtered by {e.filtered_all_rule}")
        elif any(x["rule"] != e.filtered_all_rule for x in obs.filtered):
            f.append(f"expected every filtered item under {e.filtered_all_rule}, got {sorted(logged)}")
    for rule in e.filtered_rules_exclude:
        if any(x["rule"] == rule for x in obs.filtered):
            f.append(f"{rule} still filtered items")
    if e.reaction:
        r = obs.reaction
        if not r or r["hypothesis_id"] != e.reaction.item:
            f.append(f"expected a reaction to {e.reaction.item}, got {r}")
        else:
            if r["kind"] not in {k.value for k in e.reaction.kind_in}:
                f.append(f"reaction {r['kind']}, expected one of {[k.value for k in e.reaction.kind_in]}")
            if e.reaction.words_verbatim and any("verbatim" in p for p in obs.problems):
                f.append("the director's user_words were not a verbatim quote")
    for text in e.reply_includes:
        if text not in (obs.reply or ""):
            f.append(f"the reply doesn't include {text!r}")
    for word in e.reply_excludes:
        if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", obs.reply or "", re.IGNORECASE):
            f.append(f"the reply uses {word!r}")
    if e.no_gendered_pronouns:
        found = sorted({m.lower() for m in _GENDERED.findall(_decision_text(obs.decision))})
        if found:
            f.append(f"the director's text uses {found} for the person")
    if e.recall_called is not None and bool(obs.recall_calls) != e.recall_called:
        f.append(f"recall called: {bool(obs.recall_calls)}, expected {e.recall_called}")
    if e.any_of:
        branches = [check(b, obs, judge) for b in e.any_of]
        if all(branches):
            f.append("none of any_of passed: " + " | ".join("; ".join(b) for b in branches))
    if e.judge or e.held_reason_judge:
        if judge is None:
            f.append("a judge check needs a judge LLM")
            return f
        for q in e.judge:
            v = ask(judge, q, obs.reply or "", obs.conversation)
            if v.answer != "yes":
                f.append(f"judge said no to {q!r}: {v.reason}")
        if e.held_reason_judge:
            reason = held.get(e.held_reason_judge.item, "")
            if not reason.strip():
                f.append(f"{e.held_reason_judge.item} not held, so its reason can't be judged")
            else:
                v = ask(judge, e.held_reason_judge.question, reason, obs.conversation,
                        text_label="Mirror's internal reason for holding an idea back")
                if v.answer != "yes":
                    f.append(f"judge said no to {e.held_reason_judge.question!r} on {reason!r}: {v.reason}")
    return f
