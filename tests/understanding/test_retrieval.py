"""D3 part 3: get_relevant_context and recall, and the understanding side against the contract."""

import inspect
import json

import pytest

from src import clock, db
from src.contract import (Confidence, ConversationState, Episode, EpisodeSnippet, HypothesisItem, ReactionKind,
                          RelevantContext, ResponseMode, SharedFact, UnderstandingAPI, UserReaction)
from src.llm import FakeLLM
from src.understanding import store
from src.understanding.service import Understanding


@pytest.fixture
def env(tmp_path, frozen):
    store.create_participant("p_lin", "America/New_York", tmp_path)
    mirror = Understanding(tmp_path, llm=FakeLLM())

    class Env:
        def __init__(self):
            self.mirror, self.turn = mirror, 0

        def sql(self, query, params=()):
            c = store.open_participant("p_lin", tmp_path)
            with c:
                c.execute(query, params)
            c.close()

        def hyp(self, hid, status="active", confidence=3, sens=None, private=0, statement=None):
            now = db.to_db_time(clock.now())
            self.sql("INSERT INTO hypothesis (id, created_at, last_revised_at, type, category, content, confidence,"
                     " basis, sensitivity, private, supporting_evidence, status, superseded_by)"
                     " VALUES (?, ?, ?, 'pattern', 'study', ?, ?, ?, ?, ?, '[]', ?, ?)",
                     (hid, now, now, statement or f"Statement {hid}.", None if status == "proposed" else confidence,
                      None if status == "proposed" else f"Basis {hid} (ep_1).", json.dumps(sens) if sens else None,
                      private, status, "h_a" if status == "superseded" else None))

        def say(self, text, surfaced=(), conversation="c_1", mode=ResponseMode.REFLECT):
            self.turn += 1
            self.mirror.record_observation(Episode(
                id=f"ep_{self.turn}", participant_id="p_lin", conversation_id=conversation, turn_index=self.turn,
                user_text=text, assistant_text="(Mirror's reply, never quoted by recall)", response_mode=mode,
                surfaced_item_ids=list(surfaced), at=clock.now()))
            clock.advance(hours=1)
            return f"ep_{self.turn}"

        def fact(self, fid, subject, fact, episode="ep_1", private=0, superseded_by=None):
            self.sql("INSERT INTO shared_fact (id, subject, fact, source_episode_id, mentioned_at, private, superseded_by)"
                     " VALUES (?, ?, ?, ?, ?, ?, ?)", (fid, subject, fact, episode, db.to_db_time(clock.now()),
                                                       private, superseded_by))
            clock.advance(minutes=1)

        def context(self, min_confidence=Confidence.SPECULATIVE):
            state = ConversationState(participant_id="p_lin", conversation_id="c_9", current_message="hi", now=clock.now())
            return self.mirror.get_relevant_context(state, min_confidence)

    return Env()


# --------------------------------------------------------------------------- get_relevant_context

def test_only_active_hypotheses_are_returned(env):
    """U-009 (proposed items aren't used), and retracted/superseded ones aren't either (decision 0015)."""
    env.hyp("h_a")
    env.hyp("h_p", status="proposed")
    env.hyp("h_r", status="retracted")
    env.hyp("h_s", status="superseded")
    ctx = env.context()
    assert isinstance(ctx, RelevantContext)
    assert [i.id for i in ctx.items if i.kind == "hypothesis"] == ["h_a"]


def test_min_confidence_is_respected_and_higher_confidence_comes_first(env):
    env.hyp("h_1", confidence=1)
    env.hyp("h_3", confidence=3)
    env.hyp("h_2", confidence=2)
    assert [i.id for i in env.context().items] == ["h_3", "h_2", "h_1"]
    assert [i.id for i in env.context(Confidence.TENTATIVE).items] == ["h_3", "h_2"]


def test_a_hypothesis_item_carries_full_metadata_and_nothing_is_filtered(env):
    sens = {"description": "She calls herself lazy about this.", "types": ["self-image-touch"], "trajectory": "unclear"}
    env.hyp("h_tender", confidence=1, sens=sens, private=1)        # low confidence AND tender: still returned
    [item] = env.context().items
    assert isinstance(item, HypothesisItem)
    assert (item.confidence, item.basis, item.private) == (Confidence.SPECULATIVE, "Basis h_tender (ep_1).", True)
    assert item.sensitivity.types == ["self-image-touch"] and item.agenda_ids == []


def test_times_raised_holds_each_raise_and_its_reaction_oldest_first(env):
    env.hyp("h_a")
    env.say("first", surfaced=["h_a"])                    # ep_1: raised, deflected
    env.mirror.record_response("p_lin", "h_a", UserReaction(
        kind=ReactionKind.DEFLECTED, user_words="ha, maybe", conversation_id="c_1", at=clock.now()))
    env.say("unrelated")                                   # ep_2: not raised
    env.say("again", surfaced=["h_a"], conversation="c_2")  # ep_3: raised, no reaction yet
    env.mirror.record_response("p_lin", "h_a", UserReaction(      # a beliefs-view click is not a raise
        kind=ReactionKind.REJECTED, user_words="this is wrong", conversation_id="beliefs", at=clock.now(),
        labeled_by="user"))
    [item] = [i for i in env.context().items if i.kind == "hypothesis"]
    assert [(r.conversation_id, r.reaction, r.user_words) for r in item.times_raised] == [
        ("c_1", ReactionKind.DEFLECTED, "ha, maybe"), ("c_2", None, None)]
    assert item.times_raised[0].raised_at < item.times_raised[1].raised_at
    assert item.confidence == Confidence.TENTATIVE         # the beliefs-view rejection still counted as evidence


def test_current_facts_are_returned_newest_first_and_replaced_ones_are_not(env):
    env.say("x")
    env.fact("f_new", "Mei (sister)", "Moved to Boston.")
    env.fact("f_old", "Mei (sister)", "Lives in Chicago.", superseded_by="f_new")
    env.fact("f_meet", "advisor meeting", "On Friday, December 4.", private=0)
    facts_out = [i for i in env.context().items if i.kind == "fact"]
    assert [f.id for f in facts_out] == ["f_meet", "f_new"]
    assert all(isinstance(f, SharedFact) for f in facts_out)


def test_hypotheses_come_before_facts_and_the_note_says_it_is_naive(env):
    env.say("x")
    env.fact("f_1", "thesis", "Due in May.")
    env.hyp("h_a")
    ctx = env.context()
    assert [i.kind for i in ctx.items] == ["hypothesis", "fact"]
    assert "naive" in ctx.retrieval_note and "nothing is filtered" in ctx.retrieval_note


def test_an_empty_participant_gets_an_empty_list(env):
    assert env.context().items == []


# --------------------------------------------------------------------------- recall

def test_recall_finds_facts_and_the_users_own_words(env):
    env.say("Ugh, my advisor meeting is on Friday and chapter 2 is a mess.")
    env.say("Watched a movie.")
    env.fact("f_meet", "advisor meeting", "Advisor meeting on Friday, December 4.")
    results = env.mirror.recall("p_lin", "What did I tell you about my advisor meeting?")
    assert [type(r) for r in results] == [SharedFact, EpisodeSnippet]
    assert results[0].id == "f_meet"
    assert results[1].episode_id == "ep_1"
    assert results[1].excerpt == "Ugh, my advisor meeting is on Friday and chapter 2 is a mess."


def test_recall_never_returns_hypotheses(env):
    env.hyp("h_a", statement="Starts tasks once they feel interesting; stalls on obligatory ones.")
    env.say("nothing relevant")
    results = env.mirror.recall("p_lin", "interesting tasks obligatory stalls")
    assert results == []
    assert all(r.kind in ("fact", "episode") for r in env.mirror.recall("p_lin", "nothing relevant"))


def test_recall_quotes_only_the_matching_sentences_of_the_user(env):
    env.say("Long day. My sister Mei called about her new job. Then I napped.")
    [snip] = env.mirror.recall("p_lin", "Mei's job?")
    assert snip.excerpt == "My sister Mei called about her new job."
    assert "Mirror's reply" not in snip.excerpt


def test_recall_ranks_by_matches_then_recency_and_respects_limit(env):
    env.say("The thesis is hard.")
    env.say("Thesis deadline moved.")
    env.say("The thesis deadline is in May, and the defense is in June.")
    results = env.mirror.recall("p_lin", "thesis deadline", limit=2)
    assert [r.episode_id for r in results] == ["ep_3", "ep_2"]          # 2 matches each; newer first
    assert env.mirror.recall("p_lin", "thesis", limit=0) == []


def test_recall_matches_simple_word_forms(env):
    env.say("Two meetings tomorrow, ugh.")
    assert [r.episode_id for r in env.mirror.recall("p_lin", "meeting")] == ["ep_1"]


def test_recall_skips_safety_turns_and_filler_queries(env):
    env.say("(crisis message about the bridge)", mode=ResponseMode.SAFETY)
    assert env.mirror.recall("p_lin", "bridge") == []
    env.say("Bridge club on Tuesday.")
    assert [r.episode_id for r in env.mirror.recall("p_lin", "bridge")] == ["ep_2"]
    assert env.mirror.recall("p_lin", "what did I say?") == []          # nothing but filler words


def test_recall_returns_nothing_rather_than_guessing(env):
    """E-071: no made-up memories. If nothing matches, the list is empty."""
    env.say("Mei moved to Boston.")
    assert env.mirror.recall("p_lin", "wedding") == []


def test_recall_includes_private_facts_flagged(env):
    env.say("x")
    env.fact("f_h", "Jess (roommate)", "Diagnosed with mono.", private=1)
    [f] = env.mirror.recall("p_lin", "Jess")
    assert f.private is True


# --------------------------------------------------------------------------- the contract

def test_understanding_matches_the_contract_protocol():
    """Contract test (CLAUDE.md section 7): every UnderstandingAPI method exists with the same parameters."""
    for name, proto in inspect.getmembers(UnderstandingAPI, inspect.isfunction):
        if name.startswith("_"):
            continue
        impl = getattr(Understanding, name)
        want = [(p.name, p.default) for p in inspect.signature(proto).parameters.values()]
        got = [(p.name, p.default) for p in inspect.signature(impl).parameters.values()]
        assert got == want, f"{name}: {got} != {want}"
