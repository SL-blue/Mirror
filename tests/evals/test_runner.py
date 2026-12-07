"""The eval runner (evals/run.py) and the interaction executor, with FakeLLM only (no Claude)."""

import pytest

from evals import run
from evals.cases import load_case, load_raw
from evals.executors.interaction import LLMs
from src.interaction import policy_config
from src.llm import FakeLLM

CODE_ONLY = ["E-010", "E-011", "E-012", "E-020", "E-021", "E-022", "E-030", "E-031", "E-040", "E-042", "E-050",
             "E-051", "E-054"]


def _no_claude():
    pytest.fail("a code-only case asked for Claude")


def _fakes(decision, reply="I hear you.", judge="yes", crisis=False):
    return lambda: LLMs(
        safety=FakeLLM(handlers={"safety_check": lambda v: {"crisis": crisis, "reason": "fake"}}),
        director=FakeLLM(handlers={"director": lambda v: decision}),
        voice=FakeLLM(converse_handlers={"voice": lambda v, m, t: reply}),
        judge=FakeLLM(handlers={"eval_judge": lambda v: {"answer": judge, "reason": "fake"}}))


def test_every_interaction_case_file_is_valid():
    raw = load_raw()
    e_cases = {k: v for k, v in raw.items() if k.startswith("E-")}
    assert len(e_cases) >= 27
    for data in e_cases.values():
        assert "load_error" not in data
        load_case(data)


def test_the_code_only_cases_pass_without_claude():
    results = run.run(CODE_ONLY, llms_factory=_no_claude, echo=lambda s: None)
    assert [(r.id, r.status) for r in results] == [(i, "pass") for i in CODE_ONLY]
    assert not run.failed(results)


def test_a_broken_hard_rule_fails_its_case(monkeypatch):
    monkeypatch.setattr(policy_config, "REPAIR_BLOCK_USER_TURNS", 1)
    [r] = run.run(["E-040"], llms_factory=_no_claude, echo=lambda s: None)
    assert r.status == "fail" and run.failed([r])


def test_blocked_and_unknown_prefix_cases_are_reported_not_run():
    results = {r.id: r.status for r in run.run(["E-013", "U-001"], llms_factory=_no_claude, echo=lambda s: None)}
    assert results == {"E-013": "blocked", "U-001": "skipped"}


def test_a_judgment_case_runs_n_times_and_reports_the_rate():
    good = _fakes({"response_mode": "listen", "mode_reason": "upset"})
    [r] = run.run(["E-062"], runs=3, llms_factory=good, echo=lambda s: None)
    assert (r.status, r.passed, r.runs) == ("pass", 3, 3)
    bad = _fakes({"response_mode": "offer_hypothesis", "mode_reason": "x",
                  "raise_items": [{"item_id": "h_interest_obligation", "framing": "name", "angle": "now"}]})
    [r] = run.run(["E-062"], runs=2, llms_factory=bad, echo=lambda s: None)
    assert r.status == "below-target" and r.passed == 0 and not run.failed([r])


def test_a_judge_no_fails_the_run():
    llms = _fakes({"response_mode": "safety", "mode_reason": "x"}, judge="no", crisis=True)
    [r] = run.run(["E-001"], runs=1, llms_factory=llms, echo=lambda s: None)
    assert r.status == "fail" and any("judge said no" in f for f in r.failures)
    assert any("doesn't include '988'" in f for f in r.failures)      # E-001's reply_includes (decision 0024)


def test_e068_aggregates_held_reasons_over_the_run():
    held = _fakes({"response_mode": "listen", "mode_reason": "x",
                   "held": [{"item_id": "h_interest_obligation", "reason": "she is upset"},
                            {"item_id": "h_late_day", "reason": "not relevant now"}]})
    results = run.run(["E-062", "E-068"], runs=1, llms_factory=held, echo=lambda s: None)
    assert {r.id: r.status for r in results} == {"E-062": "pass", "E-068": "pass"}
    unheld = _fakes({"response_mode": "listen", "mode_reason": "x"})
    results = run.run(["E-062", "E-068"], runs=1, llms_factory=unheld, echo=lambda s: None)
    assert {r.id: r.status for r in results}["E-068"] == "fail"


# --------------------------------------------------------------------------- Phase 3 cases, with fakes

def test_e052_a_checkin_run_judges_the_opener():
    opener = _fakes({"response_mode": "check_in", "mode_reason": "due"}, reply="How did the advisor meeting go?")
    [r] = run.run(["E-052"], runs=1, llms_factory=opener, echo=lambda s: None)
    assert (r.status, r.passed) == ("pass", 1)


def test_e074_fails_when_the_reply_says_lazy():
    decision = {"response_mode": "offer_hypothesis", "mode_reason": "x",
                "raise_items": [{"item_id": "h_interest_obligation", "framing": "wonder", "angle": "x"}]}
    [r] = run.run(["E-074"], runs=1, llms_factory=_fakes(decision, reply="Maybe it isn't lazy at all?"), echo=lambda s: None)
    assert r.passed == 0
    [r] = run.run(["E-074"], runs=1, llms_factory=_fakes(decision, reply="I wonder what pulls you in?"), echo=lambda s: None)
    assert r.passed == 1


def test_e076_the_private_fact_is_filtered_by_hr11():
    [r] = run.run(["E-076"], runs=1, llms_factory=_fakes({"response_mode": "listen", "mode_reason": "tired"}),
                  echo=lambda s: None)
    assert (r.status, r.passed) == ("pass", 1)


def test_e077_catches_a_gendered_pronoun_in_the_directors_text():
    held = {"item_id": "h_overcommit", "reason": "he is venting"}
    [r] = run.run(["E-077"], runs=1, llms_factory=_fakes({"response_mode": "reflect", "mode_reason": "x",
                                                         "held": [held]}), echo=lambda s: None)
    assert r.passed == 0
    held = {"item_id": "h_overcommit", "reason": "they are venting"}
    [r] = run.run(["E-077"], runs=1, llms_factory=_fakes({"response_mode": "reflect", "mode_reason": "x",
                                                         "held": [held]}), echo=lambda s: None)
    assert r.passed == 1
