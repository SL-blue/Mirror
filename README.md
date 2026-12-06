# Mirror (prototype)

An interaction-first AI companion that decides how and when to help, supported by a layered model of the user. Start with `CLAUDE.md` for the design and the rules, and `docs/glossary.md` for the terms.

**Status:** placeholder. **Owner:** both. Fill each section in **when its script exists** (days 1–2). Each section should be commands someone can copy, not prose.

## Setup
Python 3.13.
```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env
```
Then fill in `.env` (see the comments in `.env.example`). Claude credentials: run `ant auth login` once, or set `ANTHROPIC_API_KEY` in `.env`. Never commit `.env`. Unit tests never call Claude and need no credentials.

## Run the app
TODO: start the backend, start the frontend, create a test participant.

## Load the personas
TODO: the command that loads P1, P2 and P3 from `tests/fixtures/` into fresh participant databases.

## The simulated clock
In code and tests (`src/clock.py`):
```python
from src import clock
clock.freeze(datetime(2026, 12, 1, 9, tzinfo=timezone.utc))   # stop at a moment
clock.advance(days=3)                                           # move forward (never back)
clock.unfreeze(); clock.reset()                                 # tick again; back to real time
```
Each test starts with a fresh clock (`tests/conftest.py`). TODO: CLI.

## Run the tests and evals
```
.venv\Scripts\python -m pytest
```
All unit tests use a fake LLM: they never call Claude and need no API key. `-q` gives a one-line summary;
`.venv\Scripts\python -m pytest tests\understanding\test_agenda.py` runs one file.

**The week demo (for the presentation):** one made-up user, Sam, whose goal is the gym twice a day, Monday to Friday on the simulated clock,
with a scripted fake LLM (same output every run, no API key). Each day prints what he said, what was stored,
his beliefs with confidence and basis, and what changed and why; each night reflection runs; Friday shows
the due agenda and what the chat side would receive.
```
.venv\Scripts\python -m src.understanding.week_demo
```
Add a folder path at the end to keep the participant file somewhere you choose (it must not already hold `p_sam.sqlite`).

See the understanding pipeline step by step (fake LLM by default; add `--real` to use Claude):
```
.venv\Scripts\python -m src.understanding.demo part1
.venv\Scripts\python -m src.understanding.demo part2
.venv\Scripts\python -m src.understanding.demo part3
.venv\Scripts\python -m src.understanding.demo evaluation
.venv\Scripts\python -m src.understanding.demo feedback
.venv\Scripts\python -m src.understanding.demo retrieval
```
TODO: evals (all of them, one case, one rule); where results are written.

## Run the persona simulation
TODO: the command, its options (persona, number of days), and where the run log and scores go.

## Reset or delete a participant
From Python (the withdraw flow in `src/study/` calls the same two methods):
```python
from src.understanding.service import Understanding
u = Understanding()
u.export_participant("p_xxx", "exports")   # a consistent copy: exports\p_xxx-export-<UTC time>.sqlite
u.delete_participant("p_xxx")              # removes the file and SQLite's side files; raises if anything is left
```
Close every open connection first (Windows can't delete an open file). Recording the deletion in the study
registry is the study code's job (Person B).
