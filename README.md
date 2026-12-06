# Mirror (prototype)

An interaction-first AI companion that decides how and when to help, supported by a layered model of the user. Start with `CLAUDE.md` for the design and the rules, and `docs/glossary.md` for the terms.

**Status:** placeholder. **Owner:** both. Fill each section in **when its script exists** (days 1–2). Each section should be commands someone can copy, not prose.

## Setup
Python 3.13.
```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
```
TODO: `.env` variables (the Claude API key, the data directory). Never commit `.env`.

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
TODO: evals (all of them, one case, one rule); where results are written.

## Run the persona simulation
TODO: the command, its options (persona, number of days), and where the run log and scores go.

## Reset or delete a participant
TODO: export, then delete; confirm the file is gone.
