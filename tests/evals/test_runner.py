"""The eval runner (evals/run.py) and the interaction executor, with FakeLLM only (no Claude)."""

import pytest

from evals import run
from evals.cases import load_case, load_raw
from evals.executors.interaction import LLMs
from src.interaction import policy_config
from src.llm import FakeLLM

CODE_ONLY = ["E-010", "E-011", "E-012", "E-020", "E-021", "E-022", "E-030", "E-040", "E-042", "E-050"]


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
    assert r.status == "fail" and "judge said no" in r.failures[0]


def test_e068_aggregates_held_reasons_over_the_run():
    held = _fakes({"response_mode": "listen", "mode_reason": "x",
                   "held": [{"item_id": "h_interest_obligation", "reason": "she is upset"},
                            {"item_id": "h_late_day", "reason": "not relevant now"}]})
    results = run.run(["E-062", "E-068"], runs=1, llms_factory=held, echo=lambda s: None)
    assert {r.id: r.status for r in results} == {"E-062": "pass", "E-068": "pass"}
    unheld = _fakes({"response_mode": "listen", "mode_reason": "x"})
    results = run.run(["E-062", "E-068"], runs=1, llms_factory=unheld, echo=lambda s: None)
    assert {r.id: r.status for r in results}["E-068"] == "fail"
