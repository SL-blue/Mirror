"""The crisis resources (HR-1, decision 0024): one list, and every place a participant sees them follows it."""

import html
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src import clock
from src.api import dev
from src.api.app import create_app, render_help
from src.interaction import safety_resources as res
from src.interaction import store
from src.interaction.background import InlineBackground
from src.interaction.turn import TurnDeps, handle_turn
from src.llm import FakeLLM, LLMError
from src.understanding import store as participant_files
from tests.fixtures.stub import StubUnderstanding

WEB = Path(__file__).resolve().parents[2] / "web"


def test_the_trial_region_is_the_us_by_default(monkeypatch):
    monkeypatch.delenv("MIRROR_CRISIS_REGION", raising=False)
    assert res.region() == "US"
    texts = " ".join(x.sentence for x in res.for_region())
    assert "988" in texts and "911" in texts and "findahelpline.com" in texts
    assert "116 123" not in texts                          # another region's line isn't offered


def test_an_unknown_region_is_refused(monkeypatch):
    monkeypatch.setenv("MIRROR_CRISIS_REGION", "Atlantis")
    with pytest.raises(res.UnknownRegion):
        res.region()


@pytest.mark.parametrize("region", sorted(res.REGIONS))
def test_every_place_shows_every_entry_for_the_region(region):
    entries = res.for_region(region)
    assert any(x.region == region and "danger" in x.sentence for x in entries)     # an emergency line
    for text in (res.voice_instruction(region), res.fallback_reply(region), res.check_failed_reply(region)):
        for x in entries:
            assert x.sentence in text
    page = render_help(region)
    for x in res.RESOURCES:                                # the Help page lists every region, theirs first
        assert html.escape(x.sentence) in page
    assert page.index(res.REGIONS[region]) < min(page.index(res.REGIONS[r]) for r in res.REGIONS if r != region) \
        if len(res.REGIONS) > 1 else True


def test_every_entry_is_well_formed():
    for x in res.RESOURCES:
        assert x.region in res.REGIONS or x.region == res.ANY
        assert x.name and x.sentence.endswith(".")
        assert x.source is None or x.source.startswith("https://")


def test_unchecked_flags_missing_and_old_checks():
    today = date(2027, 1, 1)
    fresh = res.Resource("US", "a", "a.", "https://a", date(2026, 12, 25))
    old = res.Resource("US", "b", "b.", "https://b", date(2026, 11, 1))
    never = res.Resource("US", "c", "c.", "https://c", None)
    nosource = res.Resource("US", "d", "d.", None, date(2026, 12, 31))
    original = res.RESOURCES
    try:
        res.RESOURCES = (fresh, old, never, nosource)
        assert [x.name for x in res.unchecked("US", today=today)] == ["b", "c", "d"]
    finally:
        res.RESOURCES = original


def test_the_help_page_is_public_and_linked_from_every_screen():
    with TestClient(create_app(lambda: None)) as c:
        page = c.get("/help")
    assert page.status_code == 200 and "988" in page.text and "Mirror is not therapy" in page.text
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'href="/help"' in html and html.index('href="/help"') < html.index('id="consent"')   # in the header


def test_dev_resources_lists_and_flags(capsys):
    dev.main(["resources"])
    out = capsys.readouterr().out
    assert "region: US" in out and "988lifeline.org" in out
    assert ("to check against the source" in out) == bool(res.unchecked(today=clock.now().date()))


def test_dev_safety_turns_lists_failed_checks_apart_and_never_content(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MIRROR_DATA_DIR", str(tmp_path))
    clock.freeze(datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc))
    stub = StubUnderstanding.from_persona("P1")
    participant_files.create_participant(stub.participant_id, stub.timezone, tmp_path)
    secret = "I don't see the point of anything anymore"
    crisis = {"on": True, "broken": False}

    def check(v):
        if crisis["broken"]:
            raise LLMError("down")
        return {"crisis": crisis["on"], "reason": "x"}
    deps = TurnDeps(
        understanding=stub,
        safety_llm=FakeLLM(handlers={"safety_check": check}),
        director_llm=FakeLLM(handlers={"director": lambda v: {"response_mode": "reflect", "mode_reason": "x"}}),
        voice_llm=FakeLLM(converse_handlers={"voice": lambda v, m, t: "A supportive reply."}),
        data_dir=tmp_path, background=InlineBackground())
    handle_turn(stub.participant_id, "c_1", secret, deps)
    crisis["on"] = False
    handle_turn(stub.participant_id, "c_1", "Thanks, a bit better now", deps)
    clock.freeze(datetime(2026, 12, 11, 1, 30, tzinfo=timezone.utc))
    crisis["broken"] = True
    handle_turn(stub.participant_id, "c_2", "Morning, quick question", deps)
    dev.main(["safety-turns", stub.participant_id])
    out = capsys.readouterr().out
    real, failed = out.split("safety check failed, fail closed")
    assert "safety turns (reach out the same day): 1" in real and real.count("Thu 10 Dec 2026 15:00") == 1
    assert "America/New_York" in real and "safety check" in real
    assert failed.startswith(" (not a crisis signal; no check-in pause): 1") and "Thu 10 Dec 2026 20:30" in failed
    assert "15:00" not in failed
    for text in (secret, "supportive", "better", "quick question", "Sorry"):
        assert text not in out


def test_dev_safety_turns_with_none(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MIRROR_DATA_DIR", str(tmp_path))
    participant_files.create_participant("p_quiet", "America/New_York", tmp_path)
    dev.main(["safety-turns", "p_quiet"])
    out = capsys.readouterr().out
    assert "safety turns (reach out the same day): none" in out and "no check-in pause): none" in out
