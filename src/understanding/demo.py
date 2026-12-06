"""See the understanding side working, step by step, without the app.

    .venv\\Scripts\\python -m src.understanding.demo part1          # episodic log
    .venv\\Scripts\\python -m src.understanding.demo part2          # fact extraction, scripted fake LLM (no API key)
    .venv\\Scripts\\python -m src.understanding.demo part2 --real   # fact extraction with real Claude (costs a few cents)
    .venv\\Scripts\\python -m src.understanding.demo part3          # hypothesis generation, scripted fake LLM
    .venv\\Scripts\\python -m src.understanding.demo part3 --real   # hypothesis generation with real Claude
    .venv\\Scripts\\python -m src.understanding.demo evaluation     # D3: proposed -> active / retracted
    .venv\\Scripts\\python -m src.understanding.demo feedback       # D3: reactions as evidence (no LLM)
    .venv\\Scripts\\python -m src.understanding.demo retrieval      # D3: what the chat side can read (no LLM)

Each run uses a fresh temporary folder (printed at the end), so it never touches data/.
"""

from __future__ import annotations

import logging
import sys
import tempfile
from datetime import datetime, timezone

from src import clock, db
from src.contract import Episode, ResponseMode
from src.llm import ClaudeLLM, FakeLLM
from src.understanding import episodic, facts, hypotheses, store
from src.understanding.service import Understanding

PID = "p_demo"


def _turn(eid, conv, turn, user, assistant, mode=ResponseMode.REFLECT, by="user"):
    return Episode(id=eid, participant_id=PID, conversation_id=conv, turn_index=turn, user_text=user,
                   assistant_text=assistant, response_mode=mode, initiated_by=by, at=clock.now())


# --------------------------------------------------------------------------- part 1

def part1(folder: str, real: bool = False) -> None:
    clock.freeze(datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc))
    store.create_participant(PID, "America/New_York", folder)
    mirror = Understanding(folder, llm=FakeLLM())   # part 1 is only about saving turns

    mirror.record_observation(_turn("ep_1", "c_1", 0, "I keep putting off my lit review.",
                                    "What happens when you sit down to start it?", ResponseMode.ASK))
    clock.advance(minutes=3)
    mirror.record_observation(_turn("ep_2", "c_1", 1, "I open the PDF and then check my email.",
                                    "That sounds like the start is the hardest part."))
    clock.advance(days=2, hours=5)
    mirror.record_observation(_turn("ep_3", "c_2", 0, "My advisor meeting is on Friday.",
                                    "Want to plan what you'll bring to it?", ResponseMode.PRACTICAL_HELP))

    # A retry of the same turn is ignored; a turn dated in the future is refused.
    mirror.record_observation(_turn("ep_3", "c_2", 0, "My advisor meeting is on Friday.",
                                    "Want to plan what you'll bring to it?", ResponseMode.PRACTICAL_HELP))
    try:
        future = _turn("ep_4", "c_2", 1, "hi", "hello").model_copy(update={"at": datetime(2030, 1, 1, tzinfo=timezone.utc)})
        mirror.record_observation(future)
    except episodic.EpisodeRejected as e:
        print(f"Refused, as expected: {e}\n")

    conn = store.open_participant(PID, folder)
    print("Episodic log (oldest first):")
    for ep in episodic.list_episodes(conn):
        print(f"  {ep.at:%a %d %b %H:%M} UTC  {ep.conversation_id} turn {ep.turn_index}  [{ep.response_mode.value}]")
        print(f"      user: {ep.user_text}")
        print(f"      mirror: {ep.assistant_text}")
    conn.close()


# --------------------------------------------------------------------------- part 2

PART2_TURNS = [
    ("My sister Mei lives in Chicago and I miss her. Also my advisor meeting is this Friday.",
     "It sounds like a lot at once. Want to plan for the meeting?", ResponseMode.REFLECT),
    ("I stalled on the scholarship application again. I'm just lazy, I guess.",
     "This one keeps getting stuck, doesn't it?", ResponseMode.REFLECT),
    ("Big news: Mei moved to Boston! Oh, and my roommate Jess got diagnosed with mono, so it's been chaos.",
     "That's a lot of change. How are you holding up?", ResponseMode.ASK),
    ("(a message showing signs of crisis)", "(the safety response)", ResponseMode.SAFETY),
]


def _scripted_facts():
    """What a good extraction would return for PART2_TURNS. Only used without --real."""
    answers = iter([
        [{"subject": "Mei (sister)", "fact": "Lives in Chicago.", "private": False},
         {"subject": "advisor meeting", "fact": "Advisor meeting on Friday, December 4.", "private": False}],
        [{"subject": "scholarship application", "fact": "Said she stalled on it again.", "private": False},
         {"subject": "the user", "fact": "Said \"I'm just lazy, I guess.\"", "private": False}],
        None,   # filled in at call time: needs the id of the Chicago fact
    ])

    def handler(variables):
        nxt = next(answers)
        if nxt is not None:
            return {"facts": nxt}
        chicago = next(line.split(" · ")[0][2:] for line in variables["known_facts"].splitlines() if "Chicago" in line)
        return {"facts": [
            {"subject": "Mei (sister)", "fact": "Moved to Boston.", "private": False, "replaces_fact_id": chicago},
            {"subject": "Jess (roommate)", "fact": "Diagnosed with mono.", "private": True},
        ]}
    return handler


def part2(folder: str, real: bool = False) -> None:
    clock.freeze(datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc))
    store.create_participant(PID, "America/New_York", folder)
    llm = ClaudeLLM() if real else FakeLLM({"extract_facts": _scripted_facts()})
    mirror = Understanding(folder, llm=llm)
    print(f"LLM: {'real Claude (' + llm.model + ')' if real else 'scripted fake (no API calls)'}\n")

    for i, (user, assistant, mode) in enumerate(PART2_TURNS):
        mirror.record_observation(_turn(f"ep_{i + 1}", "c_1", i, user, assistant, mode))
        print(f"Turn {i + 1} [{mode.value}]: {user}")
        clock.advance(hours=20)

    if not real:
        n = sum(c.prompt_name == "extract_facts" for c in llm.calls)
        print(f"\nextract_facts was called {n} times for {len(PART2_TURNS)} turns "
              f"(the safety turn was skipped).")

    conn = store.open_participant(PID, folder)
    print("\nCurrent facts:")
    for f in facts.current_facts(conn):
        lock = "  [private]" if f.private else ""
        print(f"  {f.id}  {f.subject}: {f.fact}{lock}   (from {f.source_episode_id})")
        older = facts.fact_history(conn, f.id)[1:]
        for o in older:
            print(f"      replaces: {o.subject}: {o.fact}   (from {o.source_episode_id}, kept)")
    conn.close()


# --------------------------------------------------------------------------- part 3

PART3_TURNS = [   # Lin (persona P1), over four days
    ("Spent all afternoon on my side project's data viz instead of the scholarship essay. Lost track of time.",
     "It sounds like the side project really pulled you in.", ResponseMode.REFLECT),
    ("Opened the scholarship form three times and closed it. The lit review went fine once I found a paper I liked.",
     "What was different about the lit review today?", ResponseMode.ASK),
    ("Still haven't touched the application. It's so boring. I'm just lazy. But I rewrote my methods section for fun.",
     "The methods section got your energy today.", ResponseMode.REFLECT),
    ("Went for a run this morning before the lab, felt great.",
     "A good start to the day.", ResponseMode.REFLECT),
]
WRONG_IDEA = "Rarely makes time for exercise."


def _scripted_hypotheses():
    """What the fake generator proposes after each turn. Turn 4 deliberately re-proposes a retracted idea
    and a duplicate, so you can watch the code's checks refuse them. Only used without --real."""
    interest = {"statement": "Starts tasks once they feel interesting; stalls on ones that feel obligatory.",
                "type": "pattern", "category": "study", "supporting_episode_ids": ["ep_1", "ep_2", "ep_3"],
                "rationale": "Three turns where the interesting task got done and the obligatory one didn't. "
                             "Could also be about this one application.",
                "sensitivity": {"description": "She calls herself lazy when this comes up.",
                                "types": ["self-image-touch"]}}
    answers = iter([
        [],                                    # turn 1: one turn isn't much to go on
        [],                                    # turn 2
        [interest],                            # turn 3: a pattern across three turns
        [dict(interest, supporting_episode_ids=["ep_3"]),                     # a duplicate
         {"statement": WRONG_IDEA, "type": "tendency", "category": "health-habits",
          "supporting_episode_ids": ["ep_1"], "rationale": "Never mentions exercise.",
          "resembles_retracted_id": "h_retracted_demo"}],                      # retracted, no new evidence
    ])
    return lambda variables: {"hypotheses": next(answers)}


def part3(folder: str, real: bool = False) -> None:
    clock.freeze(datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc))
    store.create_participant(PID, "America/New_York", folder)
    llm = ClaudeLLM() if real else FakeLLM({"generate_hypotheses": _scripted_hypotheses()})
    mirror = Understanding(folder, llm=llm)
    print(f"LLM: {'real Claude (' + llm.model + ')' if real else 'scripted fake (no API calls)'}\n")

    shown = logging.StreamHandler(sys.stdout)
    shown.setFormatter(logging.Formatter("      checks: %(message)s"))
    logger = logging.getLogger("src.understanding.hypotheses")
    logger.addHandler(shown)
    logger.setLevel(logging.INFO)

    for i, (user, assistant, mode) in enumerate(PART3_TURNS):
        if i == 3:
            # Pretend a reflection after turn 3 formed and then retracted this idea from ep_1
            # (the reflection step doesn't exist yet). Turn 4 comes after the retraction.
            conn = store.open_participant(PID, folder)
            now = db.to_db_time(clock.now())
            with conn:
                conn.execute("INSERT INTO hypothesis (id, created_at, last_revised_at, type, category, content,"
                             " confidence, basis, supporting_evidence, status) VALUES ('h_retracted_demo', ?, ?,"
                             " 'tendency', 'health-habits', ?, 1, ?, '[\"ep_1\"]', 'retracted')",
                             (now, now, WRONG_IDEA, "Retracted: she runs regularly; she just hadn't mentioned it."))
            conn.close()
            print(f'\n(Reflection, between turns 3 and 4, retracted an idea it had formed from ep_1: "{WRONG_IDEA}")\n')
            clock.advance(minutes=1)
        print(f"Turn {i + 1} (ep_{i + 1}): {user}")
        mirror.record_observation(_turn(f"ep_{i + 1}", f"c_{i + 1}", 0, user, assistant, mode))
        clock.advance(days=1)

    conn = store.open_participant(PID, folder)
    print("\nHypotheses Mirror has proposed (none are believed or used yet):")
    for h in hypotheses.list_hypotheses(conn, "proposed"):
        tender = f"  [tender: {', '.join(h.sensitivity.types)}]" if h.sensitivity else ""
        print(f"  {h.id}  status={h.status}  confidence={h.confidence}  {h.type}/{h.category}{tender}")
        print(f'      "{h.statement}"')
        print(f"      evidence: {', '.join(h.supporting_evidence)}")
        for rev in hypotheses.revisions(conn, h.id):
            print(f"      why ({rev['field']}, from {rev['trigger_id']}): {rev['note']}")
    print(f"\nStill retracted, untouched: \"{hypotheses.get_hypothesis(conn, 'h_retracted_demo').statement}\"")
    conn.close()


# --------------------------------------------------------------------------- D3 part 1: evaluation

EVENING = ("Honestly I do my best work after 6pm. Mornings are a write-off.", "Evenings are your time.",
           ResponseMode.REFLECT)
INTEREST = "Starts tasks once they feel interesting; stalls on ones that feel obligatory."
DISLIKES = "Dislikes all academic work."
LATE = "Works best late in the day."


def _scripted_generation_and_evaluation():
    proposals = iter([
        [], [],
        [{"statement": INTEREST, "type": "pattern", "category": "study", "supporting_episode_ids": ["ep_1", "ep_2", "ep_3"],
          "rationale": "Interesting tasks got done, the obligatory one didn't, three times.",
          "sensitivity": {"description": "She calls herself lazy when this comes up.", "types": ["self-image-touch"]}},
         {"statement": DISLIKES, "type": "aversion", "category": "study", "supporting_episode_ids": ["ep_3"],
          "rationale": "Called the application boring."}],
        [{"statement": LATE, "type": "tendency", "category": "routines", "supporting_episode_ids": ["ep_4"],
          "rationale": "Said so directly."}],
    ])
    verdicts = {   # what the fake evaluator decides, by statement
        INTEREST: {"decision": "activate", "confidence": 4,
                   "basis": "Interesting work got done while the application stalled, three days running (ep_1, ep_2, "
                            "ep_3), across the side project and the thesis. Could be specific to this one application."},
        DISLIKES: {"decision": "retract", "confidence": None,
                   "basis": "She enjoyed the lit review and rewrote her methods section for fun (ep_2, ep_3); "
                            "only the application bores her."},
        LATE: {"decision": "activate", "confidence": 1, "basis": "One direct remark (ep_4)."},
    }

    def evaluate(v):
        out = []
        for line in v["proposed_hypotheses"].splitlines():
            if line.startswith("- h_"):
                hid, *_, statement = line[2:].split(" · ")
                out.append({"hypothesis_id": hid, **verdicts[statement]})
        return {"evaluations": out}

    return FakeLLM({"generate_hypotheses": lambda v: {"hypotheses": next(proposals)},
                    "evaluate_hypotheses": evaluate})


def evaluation(folder: str, real: bool = False) -> None:
    clock.freeze(datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc))
    store.create_participant(PID, "America/New_York", folder)
    llm = ClaudeLLM() if real else _scripted_generation_and_evaluation()
    mirror = Understanding(folder, llm=llm)
    print(f"LLM: {'real Claude (' + llm.model + ')' if real else 'scripted fake (no API calls)'}\n")

    for i, (user, assistant, mode) in enumerate(PART3_TURNS[:3] + [EVENING]):
        print(f"Turn {i + 1} (ep_{i + 1}): {user}")
        mirror.record_observation(_turn(f"ep_{i + 1}", f"c_{i + 1}", 0, user, assistant, mode))
        clock.advance(days=1)

    conn = store.open_participant(PID, folder)
    print("\nEvery hypothesis and how it got where it is:")
    for h in hypotheses.list_hypotheses(conn):
        print(f"\n  {h.id}  \"{h.statement}\"")
        print(f"      now: status={h.status}  confidence={h.confidence}")
        if h.basis:
            print(f"      basis: {h.basis}")
        for rev in hypotheses.revisions(conn, h.id):
            if rev["field"] == "created":
                print(f"      - created (from {rev['trigger_id']}) as proposed")
            else:
                print(f"      - {rev['field']}: {rev['old'] or 'null'} -> {rev['new']}   [{rev['note']}]"
                      if rev["field"] in ("status", "confidence") else f"      - {rev['field']} set")
    conn.close()


# --------------------------------------------------------------------------- D3 part 2: feedback as evidence

def feedback_demo(folder: str, real: bool = False) -> None:
    """Sam (persona P2). No LLM is involved in weighing reactions, so --real changes nothing here."""
    from src.contract import ReactionKind, UserReaction
    from src.understanding import feedback

    clock.freeze(datetime(2026, 12, 2, 17, 0, tzinfo=timezone.utc))
    store.create_participant(PID, "America/Los_Angeles", folder)
    mirror = Understanding(folder, llm=FakeLLM())   # the pipeline proposes nothing here

    conn = store.open_participant(PID, folder)
    now = db.to_db_time(clock.now())
    with conn:
        conn.execute("INSERT INTO hypothesis (id, created_at, last_revised_at, type, category, content, confidence,"
                     " basis, supporting_evidence, status) VALUES ('h_overcommit', ?, ?, 'pattern', 'work',"
                     " 'Overcommits to avoid saying no.', 3, ?, '[]', 'active')",
                     (now, now, "Took on extra work three weeks running, then said he was exhausted (earlier turns)."))
    conn.close()

    def show(label):
        c = store.open_participant(PID, folder)
        h = hypotheses.get_hypothesis(c, "h_overcommit")
        c.close()
        print(f"   -> {label}: status={h.status}, confidence={h.confidence}")

    turn = [0]

    def raise_it(text):
        turn[0] += 1
        mirror.record_observation(_turn(f"ep_{turn[0]}", "c_1", turn[0], text, "I wonder if saying no is hard for you?",
                                        ResponseMode.OFFER_HYPOTHESIS).model_copy(update={"surfaced_item_ids": ["h_overcommit"]}))
        clock.advance(minutes=2)

    def react(kind, words, labeled_by="llm", conversation="c_1"):
        r = UserReaction(kind=kind, user_words=words, conversation_id=conversation, at=clock.now(), labeled_by=labeled_by)
        mirror.record_response(PID, "h_overcommit", r)
        clock.advance(hours=20)
        return r

    print('Mirror believes: "Overcommits to avoid saying no." at confidence 3 (MODERATE)')
    show("start")

    print('\n1. A reaction arrives before the turn that raised the idea was stored (background lag):')
    try:
        mirror.record_response(PID, "h_overcommit", UserReaction(
            kind=ReactionKind.DEFLECTED, user_words="ha", conversation_id="c_1", at=clock.now()))
    except feedback.RaiseNotFound as e:
        print(f"   refused, so the caller retries instead of losing his words: {e}")

    print('\n2. Mirror raises it. Sam jokes: "Ha, sure, or maybe I just like being busy."  (deflected)')
    raise_it("I said yes to two more projects this week.")
    react(ReactionKind.DEFLECTED, "Ha, sure, or maybe I just like being busy.")
    show("a deflection lowers nothing")

    print('\n3. Days later Mirror raises it again. Sam: "That\'s not it."  (rejected)')
    raise_it("Took on the migration too. I'm wiped.")
    r = react(ReactionKind.REJECTED, "That's not it.")
    show("one level down")
    print("   The same reaction is sent again (a network retry):")
    mirror.record_response(PID, "h_overcommit", r)
    show("counted once")

    print('\n4. In the beliefs view, Sam clicks "this is wrong".')
    react(ReactionKind.REJECTED, "this is wrong", labeled_by="user", conversation="beliefs_view")
    show("one more level down")

    print('\n5. Raised once more, rejected again: "Seriously, let\'s not."')
    raise_it("Busy week again.")
    react(ReactionKind.REJECTED, "Seriously, let's not.")
    show("already at the lowest level; still active, never deleted")

    conn = store.open_participant(PID, folder)
    h = hypotheses.get_hypothesis(conn, "h_overcommit")
    print(f"\nBasis now (his words are the evidence):\n   {h.basis}")
    print("\nReactions stored:")
    for rx in conn.execute("SELECT * FROM reaction ORDER BY rowid"):
        print(f"   {rx['kind']:<9} \"{rx['user_words']}\"   raised in: {rx['episode_id'] or '(beliefs view)'}"
              f"   labeled by: {rx['labeled_by']}")
    print("\nRevisions (status never appears: only reflection may change it):")
    for rev in hypotheses.revisions(conn, "h_overcommit"):
        if rev["field"] == "confidence":
            print(f"   confidence {rev['old']} -> {rev['new']}   (trigger: {rev['trigger_id']}, {rev['note']})")
    conn.close()


# --------------------------------------------------------------------------- D3 part 3: retrieval

def retrieval_demo(folder: str, real: bool = False) -> None:
    """Lin (persona P1). Retrieval makes no LLM call, so --real changes nothing here."""
    from src.contract import Confidence, ConversationState, ReactionKind, UserReaction

    clock.freeze(datetime(2026, 12, 3, 14, 0, tzinfo=timezone.utc))
    store.create_participant(PID, "America/New_York", folder)
    mirror = Understanding(folder, llm=FakeLLM())   # the pipeline adds nothing; we plant the state directly

    turns = [("Advisor meeting is on Friday and chapter 2 is a mess.", []),
             ("My sister Mei moved to Boston last week. Anyway, I reorganized my notes app instead of writing.", []),
             ("Yeah, maybe. I just can't start the lit review.", ["h_start"])]
    for i, (text, surfaced) in enumerate(turns, 1):
        mirror.record_observation(_turn(f"ep_{i}", "c_1", i, text, "(Mirror's reply)").model_copy(
            update={"surfaced_item_ids": surfaced}))
        clock.advance(minutes=5)
    mirror.record_observation(_turn("ep_4", "c_1", 4, "(a crisis message)", "(safety reply)", ResponseMode.SAFETY))
    clock.advance(minutes=5)

    conn = store.open_participant(PID, folder)
    now = db.to_db_time(clock.now())
    tender = '{"description": "She calls herself lazy here.", "types": ["self-image-touch"], "trajectory": "unclear"}'
    with conn:
        for hid, status, conf, text, sens in [
                ("h_start", "active", 3, "Stalls at the start of open-ended writing tasks.", None),
                ("h_lazy", "active", 1, "Sees her procrastination as a character flaw.", tender),
                ("h_new", "proposed", None, "Productive procrastination: tidies tools instead of writing.", None),
                ("h_old", "retracted", 1, "Dislikes her advisor.", None)]:
            conn.execute("INSERT INTO hypothesis (id, created_at, last_revised_at, type, category, content, confidence,"
                         " basis, sensitivity, supporting_evidence, status) VALUES (?, ?, ?, 'pattern', 'study', ?, ?,"
                         " ?, ?, '[]', ?)", (hid, now, now, text, conf, None if conf is None else f"Seen in ep_1-ep_3.",
                                             sens, status))
        for fid, subject, fact, ep, sup in [("f_mei_old", "Mei (sister)", "Lives in Chicago.", "ep_1", None),
                                            ("f_meet", "advisor meeting", "On Friday; chapter 2 is due.", "ep_1", None),
                                            ("f_mei", "Mei (sister)", "Moved to Boston last week.", "ep_2", None)]:
            conn.execute("INSERT INTO shared_fact (id, subject, fact, source_episode_id, mentioned_at, private)"
                         " VALUES (?, ?, ?, ?, ?, 0)", (fid, subject, fact, ep, now))
        conn.execute("UPDATE shared_fact SET superseded_by = 'f_mei' WHERE id = 'f_mei_old'")
    conn.close()
    mirror.record_response(PID, "h_start", UserReaction(kind=ReactionKind.PARTLY, user_words="Yeah, maybe.",
                                                        conversation_id="c_1", at=clock.now()))

    print("Stored: 2 active hypotheses (one tender, at confidence 1), 1 proposed, 1 retracted;")
    print("        3 facts, one of them replaced (Mei moved); 4 turns, one in safety mode.")

    state = ConversationState(participant_id=PID, conversation_id="c_2", current_message="ugh, the lit review",
                              now=clock.now())
    for floor in (Confidence.SPECULATIVE, Confidence.MODERATE):
        ctx = mirror.get_relevant_context(state, floor)
        print(f"\n1. get_relevant_context(min_confidence={floor.name}):")
        for it in ctx.items:
            if it.kind == "hypothesis":
                tags = ", ".join(it.sensitivity.types) if it.sensitivity else "none"
                raised = "; ".join(f"{r.conversation_id} -> {r.reaction.value if r.reaction else 'no reaction yet'}"
                                   f"{f' ({r.user_words!r})' if r.user_words else ''}" for r in it.times_raised)
                print(f"   hypothesis {it.id}: confidence {it.confidence.value}, sensitivity: {tags}, "
                      f"raised: {raised or 'never'}")
            else:
                print(f"   fact       {it.id}: {it.subject}: {it.fact}")
    print(f"   note: {ctx.retrieval_note}")
    print("   (h_new is proposed and h_old retracted, so neither appears; f_mei_old was replaced.")
    print("    The tender, low-confidence h_lazy IS returned: holding it back is the director's job.)")

    print("\n2. recall(): the voice's lookup. Facts and her own words only.")
    for q in ["When is my advisor meeting?", "Where does Mei live?", "procrastination character flaw",
              "the crisis", "wedding"]:
        found = mirror.recall(PID, q)
        print(f"   {q!r}")
        for r in found:
            print(f"      {'fact' if r.kind == 'fact' else 'said'}: "
                  f"{r.subject + ': ' + r.fact if r.kind == 'fact' else repr(r.excerpt) + ' (' + r.episode_id + ')'}")
        if not found:
            print("      (nothing: recall never searches hypotheses or safety turns, and never guesses)")


PARTS = {"part1": part1, "part2": part2, "part3": part3, "evaluation": evaluation, "feedback": feedback_demo,
         "retrieval": retrieval_demo}

if __name__ == "__main__":
    args = sys.argv[1:]
    part = next((a for a in args if not a.startswith("-")), "part1")
    if part not in PARTS:
        sys.exit(f"usage: python -m src.understanding.demo [{'|'.join(PARTS)}] [--real]")
    folder = tempfile.mkdtemp(prefix="mirror-demo-")
    PARTS[part](folder, real="--real" in args)
    print(f"\nParticipant file: {store.participant_path(PID, folder)}")
