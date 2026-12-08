"""Ratings through the chat routes (decision 0024): the page is told only whether to ask; one rating per asking turn.
E-090 (code): a raise asks, a safety turn never does, other turns follow the sample."""

from dataclasses import asdict
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from src import clock
from src.api.app import create_app
from src.interaction import store
from src.interaction.background import InlineBackground
from src.interaction.turn import TurnDeps
from src.llm import FakeLLM
from src.study import access, consent
from src.understanding import store as participant_files
from tests.fixtures.stub import StubUnderstanding

RAISE = {"response_mode": "offer_hypothesis", "mode_reason": "x",
         "raise_items": [{"item_id": "h_interest_obligation", "framing": "wonder", "angle": "now"}]}
PLAIN = {"response_mode": "reflect", "mode_reason": "x"}


def make_client(tmp_path, *, director=PLAIN, crisis=False, rng=lambda: 0.99):
    clock.freeze(datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc))
    stub = StubUnderstanding.from_persona("P1")
    participant_files.create_participant(stub.participant_id, stub.timezone, tmp_path)
    deps = TurnDeps(
        understanding=stub,
        safety_llm=FakeLLM(handlers={"safety_check": lambda v: {"crisis": crisis, "reason": "x"}}),
        director_llm=FakeLLM(handlers={"director": lambda v: director}),
        voice_llm=FakeLLM(converse_handlers={"voice": lambda v, m, t: "reply"}),
        data_dir=tmp_path, background=InlineBackground(), registry_path=tmp_path / "registry.sqlite", rng=rng)
    conn = store.open_participant(stub.participant_id, tmp_path)
    try:
        token = access.issue(conn, stub.participant_id)
        consent.accept(conn, stub.participant_id, consent.CONSENT_VERSION, deps.registry_path)
    finally:
        conn.close()
    c = TestClient(create_app(lambda: deps))
    c.headers["Authorization"] = f"Bearer {token}"
    c.stub = stub
    return c


def _turn(c, message="Hi"):
    cid = c.post("/api/participants/p_lin/conversations").json()["conversation_id"]
    out = c.post(f"/api/participants/p_lin/conversations/{cid}/turns", json={"message": message}).json()
    return cid, out


def _log(tmp_path, cid):
    conn = store.open_participant("p_lin", tmp_path)
    try:
        return store.get_director_log(conn, store.recent_turns(conn, cid)[0].episode_id)
    finally:
        conn.close()


def test_e090_a_raise_asks_and_the_rating_is_taken_once(tmp_path):
    with make_client(tmp_path, director=RAISE, rng=lambda: pytest.fail("drawn for a raise")) as c:
        cid, out = _turn(c)
        assert out["rate"] is True and set(out) == {"reply", "turn_index", "rate"}      # nothing says why
        assert _log(tmp_path, cid)["rating_asked"] == "raised"
        url = f"/api/participants/p_lin/conversations/{cid}/turns/0/rating"
        assert c.get(f"/api/participants/p_lin/conversations/{cid}").json()["turns"][0]["rate"] is True
        assert c.post(url, json={"helpful": 0, "intrusive": 2}).status_code == 422
        assert c.post(url, json={"helpful": 4, "intrusive": 6}).status_code == 422
        assert c.post(url, json={"helpful": 4, "intrusive": 2, "comment": "fair"}).status_code == 204
        assert c.post(url, json={"helpful": 1, "intrusive": 1}).status_code == 409
        assert c.get(f"/api/participants/p_lin/conversations/{cid}").json()["turns"][0]["rate"] is False
        assert c.post(f"/api/participants/p_lin/conversations/{cid}/turns/5/rating",
                      json={"helpful": 4, "intrusive": 2}).status_code == 404


def test_e090_a_safety_turn_never_asks(tmp_path):
    with make_client(tmp_path, director=RAISE, crisis=True, rng=lambda: 0.0) as c:
        cid, out = _turn(c, "I can't go on")
        assert out["rate"] is False and _log(tmp_path, cid)["rating_asked"] is None
        assert c.post(f"/api/participants/p_lin/conversations/{cid}/turns/0/rating",
                      json={"helpful": 3, "intrusive": 3}).status_code == 409


@pytest.mark.parametrize("draw,asked", [(0.1, "random"), (0.5, None)])
def test_e090_other_turns_follow_the_sample(tmp_path, draw, asked):
    with make_client(tmp_path, rng=lambda: draw) as c:
        cid, out = _turn(c)
        assert out["rate"] is (asked is not None) and _log(tmp_path, cid)["rating_asked"] == asked
        code = c.post(f"/api/participants/p_lin/conversations/{cid}/turns/0/rating",
                      json={"helpful": 3, "intrusive": 3}).status_code
        assert code == (204 if asked else 409)


def test_a_rating_changes_no_belief_and_no_decision(tmp_path):
    with make_client(tmp_path, director=RAISE) as c:
        cid, _ = _turn(c)
        before = _log(tmp_path, cid)
        beliefs = {k: asdict(v) for k, v in c.stub.hypotheses.items()}
        reactions, episodes = list(c.stub.reactions), list(c.stub.episodes)
        assert c.post(f"/api/participants/p_lin/conversations/{cid}/turns/0/rating",
                      json={"helpful": 1, "intrusive": 5}).status_code == 204
        assert _log(tmp_path, cid) == before                       # the decision record is untouched
        assert {k: asdict(v) for k, v in c.stub.hypotheses.items()} == beliefs
        assert c.stub.reactions == reactions and c.stub.episodes == episodes    # nothing sent to the belief side


def _next(c, cid, message="And then?"):
    return c.post(f"/api/participants/p_lin/conversations/{cid}/turns", json={"message": message}).json()


def _asked(tmp_path, cid):
    conn = store.open_participant("p_lin", tmp_path)
    try:
        return [store.get_director_log(conn, t.episode_id)["rating_asked"] for t in store.recent_turns(conn, cid)]
    finally:
        conn.close()


def test_e090_at_most_one_random_rating_per_conversation(tmp_path):
    """A draw that would ask every turn asks once per conversation, and is drawn only until it has asked."""
    draws = []
    with make_client(tmp_path, rng=lambda: draws.append(1) or 0.0) as c:
        cid, first = _turn(c)
        later = [_next(c, cid) for _ in range(3)]
        assert first["rate"] is True and [o["rate"] for o in later] == [False, False, False]
        assert _asked(tmp_path, cid) == ["random", None, None, None] and len(draws) == 1
        assert c.get(f"/api/participants/p_lin/conversations/{cid}").json()["turns"][1]["rate"] is False
        other, out = _turn(c)                                   # a new conversation can ask again
        assert other != cid and out["rate"] is True


def test_e090_a_raise_after_a_random_ask_still_asks(tmp_path):
    """Asha's point (2026-12-07): the rating right after a raise is the key one, so a random ask can't block it."""
    director = dict(PLAIN)
    with make_client(tmp_path, director=director, rng=lambda: 0.0) as c:
        cid, first = _turn(c)
        director.clear()
        director.update(RAISE)
        second = _next(c, cid, "Why do I keep doing this?")
        assert first["rate"] is True and second["rate"] is True
        assert _asked(tmp_path, cid) == ["random", "raised"]
        conn = store.open_participant("p_lin", tmp_path)
        try:                                                    # the second turn really did raise something
            assert store.recent_turns(conn, cid)[1].response_mode == "offer_hypothesis"
        finally:
            conn.close()


def test_e090_skip_is_stored_and_the_question_isnt_shown_again(tmp_path):
    with make_client(tmp_path, director=RAISE) as c:
        cid, out = _turn(c)
        base = f"/api/participants/p_lin/conversations/{cid}/turns"
        assert out["rate"] is True
        assert c.post(f"{base}/0/rating/skip").status_code == 204
        assert c.get(f"/api/participants/p_lin/conversations/{cid}").json()["turns"][0]["rate"] is False
        assert c.post(f"{base}/0/rating/skip").status_code == 409                       # once
        assert c.post(f"{base}/0/rating", json={"helpful": 3, "intrusive": 3}).status_code == 409   # not both
        assert c.post(f"{base}/7/rating/skip").status_code == 404
    conn = store.open_participant("p_lin", tmp_path)
    try:
        assert conn.execute("SELECT trigger_kind FROM rating_skip").fetchall()[0][0] == "raised"
        assert conn.execute("SELECT count(*) FROM rating").fetchone()[0] == 0
    finally:
        conn.close()


def test_e090_skip_needs_a_turn_that_asked_and_the_token(tmp_path):
    with make_client(tmp_path, rng=lambda: 0.99) as c:
        cid, out = _turn(c)
        url = f"/api/participants/p_lin/conversations/{cid}/turns/0/rating/skip"
        assert out["rate"] is False and c.post(url).status_code == 409
        del c.headers["Authorization"]
        assert c.post(url).status_code == 404                 # no token: the link looks unknown (0024)
