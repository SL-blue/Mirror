"""The chat routes (src/api/app.py) with the stub and FakeLLM."""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from src import clock
from src.api.app import create_app
from src.interaction.background import InlineBackground
from src.interaction.turn import TurnDeps
from src.interaction import store
from src.llm import FakeLLM
from src.study import access, consent
from src.understanding import store as participant_files
from tests.fixtures.stub import StubUnderstanding


@pytest.fixture
def client(tmp_path):
    clock.freeze(datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc))
    stub = StubUnderstanding.from_persona("P1")
    participant_files.create_participant(stub.participant_id, stub.timezone, tmp_path)
    deps = TurnDeps(
        understanding=stub,
        safety_llm=FakeLLM(handlers={"safety_check": lambda v: {"crisis": False, "reason": "ok"}}),
        director_llm=FakeLLM(handlers={"director": lambda v: {
            "response_mode": "offer_hypothesis", "mode_reason": "x",
            "raise_items": [{"item_id": "h_interest_obligation", "framing": "wonder", "angle": "now"}]}}),
        voice_llm=FakeLLM(converse_handlers={"voice": lambda v, m, t: f"reply {len(m)}"}),
        data_dir=tmp_path, background=InlineBackground(), registry_path=tmp_path / "registry.sqlite")
    conn = store.open_participant(stub.participant_id, tmp_path)
    try:
        token = access.issue(conn, stub.participant_id)
        consent.accept(conn, stub.participant_id, consent.CONSENT_VERSION, deps.registry_path)
    finally:
        conn.close()
    with TestClient(create_app(lambda: deps)) as c:
        c.headers["Authorization"] = f"Bearer {token}"
        yield c


def test_a_conversation_round_trip(client):
    cid = client.post("/api/participants/p_lin/conversations").json()["conversation_id"]
    url = f"/api/participants/p_lin/conversations/{cid}"
    first = client.post(f"{url}/turns", json={"message": "Hi"})
    assert first.status_code == 200 and first.json() == {"reply": "reply 0", "turn_index": 0, "rate": True}  # raised
    assert client.post(f"{url}/turns", json={"message": "Again"}).json()["turn_index"] == 1
    turns = client.get(url).json()["turns"]
    assert [(t["user_text"], t["assistant_text"]) for t in turns] == [("Hi", "reply 0"), ("Again", "reply 2")]


def test_responses_carry_no_belief_data(client):
    cid = client.post("/api/participants/p_lin/conversations").json()["conversation_id"]
    body = client.post(f"/api/participants/p_lin/conversations/{cid}/turns", json={"message": "Why?"}).text
    assert "h_interest_obligation" not in body and "offer_hypothesis" not in body


@pytest.mark.parametrize("pid", ["p_nobody", "nobody", "p_../etc"])
def test_unknown_participants_are_404(client, pid):
    assert client.post(f"/api/participants/{pid}/conversations").status_code == 404
    assert client.post(f"/api/participants/{pid}/conversations/c_1/turns", json={"message": "x"}).status_code == 404


@pytest.mark.parametrize("body", [{"message": ""}, {"message": "x" * 4001}, {}])
def test_bad_messages_are_422(client, body):
    assert client.post("/api/participants/p_lin/conversations/c_1/turns", json=body).status_code == 422


def test_the_page_is_served(client):
    assert "Mirror" in client.get("/").text
    assert client.get("/static/chat.js").status_code == 200


def test_shutdown_waits_for_the_shared_background_pool(tmp_path):
    """The lifespan shuts the shared pool down with wait=True: queued work finishes before the app stops."""
    import threading
    import time
    from src.interaction import background

    done = threading.Event()

    def slow():
        time.sleep(0.2)
        done.set()

    with TestClient(create_app(lambda: None)):
        background.shared().submit(slow)
    assert done.is_set()                      # finished during shutdown, not dropped
    assert background._shared is None         # the next shared() starts a fresh pool


# --------------------------------------------------------------------------- Phase 3 routes

def test_preferences_round_trip_and_bad_values(client):
    url = "/api/participants/p_lin/preferences"
    assert client.get(url).json() == {"interpretations": "normal", "directness": "gentle", "checkins": "on"}
    assert client.put(url, json={"directness": "direct"}).json()["directness"] == "direct"
    assert client.get(url).json() == {"interpretations": "normal", "directness": "direct", "checkins": "on"}
    assert client.put(url, json={"directness": "blunt"}).status_code == 422
    assert client.get("/api/participants/p_nobody/preferences").status_code == 404


def test_the_beliefs_view_follows_decision_0021(client):
    body = client.get("/api/participants/p_lin/beliefs").json()
    shown = {b["id"]: b["how_sure"] for b in body["beliefs"]}
    # GT-1.1 tender at MODERATE: shown; h_late_day not tender at TENTATIVE: shown;
    # h_low_interest_not_effort tender at TENTATIVE: not shown; proposed items never
    assert shown == {"h_interest_obligation": "fairly sure", "h_late_day": "a tentative guess"}
    assert "basis" not in client.get("/api/participants/p_lin/beliefs").text
    client.put("/api/participants/p_lin/preferences", json={"interpretations": "none"})
    body = client.get("/api/participants/p_lin/beliefs").json()
    assert body["beliefs"] == [] and "Settings" in body["note"]


def test_this_is_wrong_is_recorded_and_only_for_shown_beliefs(client):
    url = "/api/participants/p_lin/beliefs"
    assert client.post(f"{url}/h_low_interest_not_effort/wrong", json={}).status_code == 404
    assert client.post(f"{url}/h_made_up/wrong", json={"words": "no"}).status_code == 404
    assert client.post(f"{url}/h_late_day/wrong", json={"words": "Mornings are fine for me."}).status_code == 204


def test_pending_checkins_are_listed(client):
    assert client.get("/api/participants/p_lin/checkins").json() == []
