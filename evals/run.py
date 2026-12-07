"""The eval runner, shared by both sides.

    python -m evals.run                  # every case
    python -m evals.run E-001 E-061      # some cases
    python -m evals.run --runs 3 E-06    # a prefix selects every matching id

Hard-rule cases (rule HR-…) must pass every run. Judgment cases report a pass rate against TARGET (80%, REVIEW).
A case that calls Claude (a turn the script doesn't fix, or a judge question) runs --runs times (default 5);
a pure-code case runs once. Results are printed and written to evals/results/<UTC time>.json (git-ignored).
Exit code 1 if a hard-rule case failed a run or any run raised an error.

Executors by id prefix: E- (interaction, Person B) in evals/executors/interaction.py. U- (understanding,
Person A) has no executor yet and is reported as skipped. Real Claude needs ANTHROPIC_API_KEY (or .env).
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from src import clock, settings
from src.llm import LLM

from evals.cases import Case, load_case, load_raw

RESULTS_DIR = Path(__file__).resolve().parent / "results"
DEFAULT_RUNS = 5          # REVIEW (evals/CATALOGUE.md)
TARGET = 0.8              # REVIEW (docs/disclosure-policy.md)


@dataclass
class CaseResult:
    id: str
    rule: str
    status: str                       # pass | fail | below-target | blocked | skipped | error
    runs: int = 0
    passed: int = 0
    note: str = ""
    failures: list[str] = field(default_factory=list)
    details: list[Any] = field(default_factory=list)

    @property
    def rate(self) -> float | None:
        return self.passed / self.runs if self.runs else None


def real_llms():
    from evals.executors.interaction import LLMs
    from evals.judge import judge_llm
    from src.interaction import models
    settings.load_dotenv()
    return LLMs(safety=models.safety_llm(), director=models.director_llm(), voice=models.voice_llm(), judge=judge_llm())


def run(ids: list[str] | None = None, runs: int = DEFAULT_RUNS, llms_factory: Callable[[], Any] = real_llms,
        cases_dir: Path | None = None, echo: Callable[[str], None] = print) -> list[CaseResult]:
    raw = load_raw(cases_dir) if cases_dir else load_raw()
    selected = [i for i in raw if not ids or any(i == x or i.startswith(x) for x in ids)]
    results: list[CaseResult] = []
    held_reasons: list[bool] = []
    aggregates: list[Case] = []
    llms = None
    for case_id in selected:
        data = raw[case_id]
        if "load_error" in data:
            results.append(CaseResult(case_id, "", "error", note=data["load_error"]))
            echo(_line(results[-1]))
            continue
        if not case_id.startswith("E-"):
            results.append(CaseResult(case_id, str(data.get("rule", "")), "skipped",
                                      note="no executor yet for this prefix (U-: Person A)"))
            continue
        case = load_case(data)
        if case.blocked:
            results.append(CaseResult(case.id, case.rule, "blocked", note=case.blocked))
            continue
        if case.stage == "aggregate":
            aggregates.append(case)
            continue
        if llms is None and case.uses_llm():
            llms = llms_factory()
        n = runs if case.uses_llm() else 1
        res = _run_case(case, n, llms, held_reasons)
        results.append(res)
        echo(_line(res))
    for case in aggregates:              # E-068: JG-7 across every unscripted director turn in this run
        ok = sum(held_reasons)
        res = CaseResult(case.id, case.rule, "pass" if held_reasons and ok == len(held_reasons) else "fail",
                         runs=len(held_reasons), passed=ok,
                         note="every held candidate has a reason, across the director turns in this run")
        if not held_reasons:
            res.status, res.note = "skipped", "no unscripted director turns ran"
        results.append(res)
        echo(_line(res))
    return results


def _run_case(case: Case, n: int, llms, held_reasons: list[bool]) -> CaseResult:
    from evals.executors.interaction import LLMs, run_case
    res = CaseResult(case.id, case.rule, "pass", runs=n)
    for _ in range(n):
        try:
            out = run_case(case, llms or LLMs(None, None, None, None))
        except Exception as e:                       # a crash is reported, never hidden
            res.status = "error"
            res.failures.append(f"{type(e).__name__}: {e}")
            res.details.append(traceback.format_exc(limit=5))
            continue
        finally:
            clock.reset()
        held_reasons += out.held_reasons_ok
        res.details.append(out.details)
        if out.passed:
            res.passed += 1
        else:
            res.failures += out.failures
    if res.status != "error" and res.passed < n:
        if case.hard:
            res.status = "fail"                      # a hard rule must pass every run
        elif res.rate < TARGET:
            res.status = "below-target"              # a judgment case at or above TARGET still passes
    return res


def _line(r: CaseResult) -> str:
    rate = f"{r.passed}/{r.runs}" if r.runs else "-"
    first = f"  {r.failures[0]}" if r.failures else (f"  ({r.note})" if r.note else "")
    return f"{r.id:7} {r.rule[:14]:14} {r.status.upper():13} {rate:6}{first}"


def summary(results: list[CaseResult]) -> str:
    lines = ["", "id      rule           status        runs", "-" * 60]
    lines += [_line(r) for r in results]
    by = lambda s: sum(r.status == s for r in results)
    jg = [r for r in results if r.runs and not r.rule.startswith("HR-") and r.status != "blocked"]
    rate = (sum(r.passed for r in jg) / sum(r.runs for r in jg)) if jg else None
    lines += ["-" * 60,
              f"pass {by('pass')} · fail {by('fail')} · below target {by('below-target')} · error {by('error')}"
              f" · blocked {by('blocked')} · skipped {by('skipped')}",
              f"judgment pass rate: {rate:.0%} over {sum(r.runs for r in jg)} runs (target {TARGET:.0%})"
              if rate is not None else "judgment pass rate: no judgment runs"]
    return "\n".join(lines)


def failed(results: list[CaseResult]) -> bool:
    return any(r.status == "error" or (r.rule.startswith("HR-") and r.status == "fail") for r in results)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.run")
    parser.add_argument("ids", nargs="*", help="case ids or id prefixes (default: all)")
    parser.add_argument("--runs", type=int, default=DEFAULT_RUNS, help="runs per case that calls Claude")
    args = parser.parse_args(argv)
    results = run(args.ids or None, args.runs)
    print(summary(results))
    RESULTS_DIR.mkdir(exist_ok=True)
    clock.reset()
    stamp = clock.now().strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS_DIR / f"{stamp}.json"
    path.write_text(json.dumps([r.__dict__ | {"rate": r.rate} for r in results], indent=1, default=str))
    print(f"results: {path}")
    return 1 if failed(results) else 0


if __name__ == "__main__":
    sys.exit(main())
