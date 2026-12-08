"""Access tokens and the consent gate on the API (decision 0024)."""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from src import clock
from src.api.app import create_app
from src.interaction import store
from src.interaction.background import InlineBackground
from src.interaction.turn import TurnDeps
from src.llm import FakeLLM
from src.study import access, consent, registry
from src.understanding import store as participant_files
from tests.fixtures.stub import StubUnderstanding

PID = "p_lin"
OTHER = "p_other"

# One concrete request per participant route. test_every_participant_route_is_listed keeps this list complete.
REQUESTS = [
    ("GET", "/consent", None),
    ("POST", "/consent", {"version": consent.CONSENT_VERSION, "accepted": True}),
    ("POST", "/conversations", None),
    ("POST", "/conversations/c_1/turns", {"message": "hi"}),
    ("GET", "/conversations/c_1", None),
    ("GET", "/preferences", None),
    ("PUT", "/preferences", {"directness": "direct"}),
    ("GET", "/checkins", None),
    ("GET", "/beliefs", None),
    ("POST", "/beliefs/h_late_day/wrong", {"words": ""}),
    ("POST", "/conversations/c_1/turns/0/rating", {"helpful": 3, "intrusive": 1}),
    ("POST", "/conversations/c_1/turns/0/rating/skip", None),
    ("POST", "/withdraw", {"confirm": True}),
]
ENTRY = {("GET", "/consent"), ("POST", "/consent"), ("POST", "/withdraw")}   # need the token, not consent


class DeletingStub(StubUnderstanding):
    """The stub plus the understanding side's delete_participant (outside the contract), on real files."""
    data_dir = None

    def delete_participant(self, participant_id):
        return participant_files.delete_participant(participant_id, self.data_dir)


@pytest.fixture
def setup(tmp_path):
    clock.freeze(datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc))
    stub = DeletingStub.from_persona("P1")
    stub.data_dir = tmp_path
    deps = TurnDeps(
        understanding=stub,
        safety_llm=FakeLLM(handlers={"safety_check": lambda v: {"crisis": False, "reason": "ok"}}),
        director_llm=FakeLLM(handlers={"director": lambda v: {"response_mode": "reflect", "mode_reason": "x"}}),
        voice_llm=FakeLLM(converse_handlers={"voice": lambda v, m, t: "reply"}),
        data_dir=tmp_path, background=InlineBackground(), registry_path=tmp_path / "registry.sqlite")
    tokens = {}
    for pid in (PID, OTHER):
        participant_files.create_participant(pid, "America/New_York", tmp_path)
        conn = store.open_participant(pid, tmp_path)
        try:
            tokens[pid] = access.issue(conn, pid)
        finally:
            conn.close()
    with TestClient(create_app(lambda: deps)) as c:
        yield c, deps, tokens


def _send(c, method, path, body, token, pid=PID):
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    return c.request(method, f"/api/participants/{pid}{path}", json=body, headers=headers)


def _consent(deps, pid=PID):
    conn = store.open_participant(pid, deps.data_dir)
    try:
        consent.accept(conn, pid, consent.CONSENT_VERSION, deps.registry_path)
    finally:
        conn.close()


def _routes(app):
    """Every route with its path, methods and dependencies. FastAPI 0.165 wraps an included router; older versions
    flatten it into plain APIRoutes. Both carry `.dependencies` (the router's and the route's own)."""
    for route in app.routes:
        contexts = getattr(route, "effective_route_contexts", None)
        yield from (contexts() if contexts else [route])


def test_every_participant_route_is_listed_and_guarded(setup):
    c, _, _ = setup
    seen = set()
    for route in _routes(c.app):
        path = getattr(route, "path", "")
        if not path.startswith("/api/"):
            continue
        assert path.startswith("/api/participants/{participant_id}"), f"{path}: an /api route outside a participant"
        names = {d.dependency.__name__ for d in route.dependencies}
        for method in route.methods:
            assert "require_token" in names, f"{method} {path} doesn't check the token"
            short = path.removeprefix("/api/participants/{participant_id}")
            is_entry = short in ("/consent", "/withdraw")
            assert ("require_consent" in names) != is_entry, f"{method} {path}: consent gate wrong"
            seen.add((method, short))
    listed = {(m, p.replace("c_1", "{conversation_id}").replace("h_late_day", "{belief_id}")
                  .replace("/turns/0/", "/turns/{turn_index}/")) for m, p, _ in REQUESTS}
    assert seen == listed, "REQUESTS above must cover every participant route"


@pytest.mark.parametrize("method,path,body", REQUESTS)
def test_missing_wrong_and_other_tokens_look_like_an_unknown_participant(setup, method, path, body):
    c, deps, tokens = setup
    _consent(deps)
    unknown = _send(c, method, path, body, tokens[PID], pid="p_nobody")
    assert unknown.status_code == 404
    for token in (None, "", "x" * 43, tokens[OTHER], tokens[PID] + "x"):
        r = _send(c, method, path, body, token)
        assert (r.status_code, r.json()) == (unknown.status_code, unknown.json())
    r = c.request(method, f"/api/participants/{PID}{path}", json=body, headers={"Authorization": tokens[PID]})
    assert r.status_code == 404                                   # not a Bearer header


@pytest.mark.parametrize("method,path,body", REQUESTS)
def test_before_consent_only_the_consent_routes_answer(setup, method, path, body):
    c, _, tokens = setup
    r = _send(c, method, path, body, tokens[PID])
    if (method, path) in ENTRY:
        assert r.status_code == 200
    else:
        assert (r.status_code, r.json()["detail"]) == (403, "consent needed")


def test_accepting_consent_opens_the_app_and_is_recorded_twice(setup):
    c, deps, tokens = setup
    doc = _send(c, "GET", "/consent", None, tokens[PID]).json()
    assert doc["version"] == consent.CONSENT_VERSION and doc["accepted"] is False
    assert "Mirror is not therapy." in [s["text"] for p in doc["paragraphs"] for s in p]
    bad = _send(c, "POST", "/consent", {"version": "consent v0", "accepted": True}, tokens[PID])
    assert bad.status_code == 409
    assert _send(c, "POST", "/consent", {"version": doc["version"], "accepted": False}, tokens[PID]).status_code == 422
    assert _send(c, "GET", "/preferences", None, tokens[PID]).status_code == 403
    assert _send(c, "POST", "/consent", {"version": doc["version"], "accepted": True}, tokens[PID]).status_code == 200
    assert _send(c, "POST", "/consent", {"version": doc["version"], "accepted": True}, tokens[PID]).status_code == 200
    assert _send(c, "GET", "/preferences", None, tokens[PID]).status_code == 200
    assert _send(c, "GET", "/consent", None, tokens[PID]).json()["accepted"] is True
    reg = registry.open_registry(deps.registry_path)
    try:
        assert registry.get(reg, PID).consent_version == consent.CONSENT_VERSION
    finally:
        reg.close()
    assert _send(c, "GET", "/preferences", None, tokens[OTHER], pid=OTHER).status_code == 403   # per participant


def test_a_draft_consent_text_is_not_served(setup, monkeypatch):
    c, _, tokens = setup
    monkeypatch.setattr(consent, "CONSENT_TEXT", consent.CONSENT_TEXT.replace("7 January 2027", "REVIEW: date"))
    monkeypatch.delenv("MIRROR_ALLOW_DRAFT_CONSENT", raising=False)
    assert _send(c, "GET", "/consent", None, tokens[PID]).status_code == 503
    assert _send(c, "POST", "/consent", {"version": consent.CONSENT_VERSION, "accepted": True},
                 tokens[PID]).status_code == 503
    monkeypatch.setenv("MIRROR_ALLOW_DRAFT_CONSENT", "1")
    assert _send(c, "GET", "/consent", None, tokens[PID]).status_code == 200


def test_a_rotated_token_and_a_deleted_file_stop_the_link(setup):
    c, deps, tokens = setup
    _consent(deps)
    conn = store.open_participant(PID, deps.data_dir)
    try:
        new = access.issue(conn, PID)
    finally:
        conn.close()
    assert _send(c, "GET", "/preferences", None, tokens[PID]).status_code == 404
    assert _send(c, "GET", "/preferences", None, new).status_code == 200
    participant_files.delete_participant(PID, deps.data_dir)
    assert _send(c, "GET", "/preferences", None, new).status_code == 404


def test_the_api_description_pages_are_off(setup):
    c, _, _ = setup
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(path).status_code == 404
    assert c.get("/").status_code == 200 and c.get("/static/chat.js").status_code == 200


def test_withdrawing_deletes_everything_and_the_link_stops(setup, tmp_path):
    c, deps, tokens = setup
    _consent(deps)
    assert _send(c, "POST", "/withdraw", {"copy_wanted": True}, tokens[PID]).status_code == 422   # no confirm
    out = _send(c, "POST", "/withdraw", {"copy_wanted": False, "confirm": True}, tokens[PID])
    assert out.status_code == 200 and out.json()["deleted"] is True and out.json()["copy_made"] is False
    assert not participant_files.participant_path(PID, tmp_path).exists()
    for method, path, body in REQUESTS:
        assert _send(c, method, path, body, tokens[PID]).status_code == 404
    assert _send(c, "GET", "/preferences", None, tokens[OTHER], pid=OTHER).status_code == 403   # others untouched
    reg = registry.open_registry(deps.registry_path)
    try:
        row = registry.get(reg, PID)
    finally:
        reg.close()
    assert row.withdrawn_at and row.data_deleted_at


def test_withdrawing_with_a_copy_says_the_team_sends_it(setup, tmp_path, monkeypatch):
    c, deps, tokens = setup
    monkeypatch.setenv("MIRROR_EXPORT_DIR", str(tmp_path / "exports"))
    _consent(deps)
    out = _send(c, "POST", "/withdraw", {"copy_wanted": True, "confirm": True}, tokens[PID]).json()
    assert out["copy_made"] and "send you your copy" in out["message"]
    assert len(list((tmp_path / "exports").glob(f"{PID}-your-data-*.html"))) == 1
