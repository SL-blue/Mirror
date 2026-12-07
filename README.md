# Mirror (prototype)

An interaction-first AI companion that decides how and when to help, supported by a layered model of the user. Start with `CLAUDE.md` for the design and the rules, and `docs/glossary.md` for the terms.

**Status:** placeholder. **Owner:** both. Fill each section in **when its script exists** (days 1–2). Each section should be commands someone can copy, not prose.

## Setup
Python 3.13. The code uses `X | None` types at runtime, so Python 3.9 or older won't run it, even with the packages installed.

**Windows**
```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env
```

**macOS / Linux with conda** (if you use Anaconda, don't install into `base`)
```
conda create -n mirror python=3.13 -y        # add -c conda-forge if 3.13 isn't found
conda activate mirror                        # in every new terminal; the prompt shows (mirror)
python -m pip install -r requirements-dev.txt
cp .env.example .env
```

**macOS / Linux with venv**
```
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
cp .env.example .env
```

In the commands below, replace `.venv\Scripts\python` with `python` (conda env active) or `.venv/bin/python`, and use forward slashes in paths. Start Claude Code from a terminal where the environment is active, so it runs the tests with the right Python.

Before you put a key in `.env`, check that git ignores it: `git check-ignore -v .env` must print a line, and `.env` must not appear in `git status`.
Then fill in `.env` (see the comments in `.env.example`). Claude credentials: run `ant auth login` once, or set `ANTHROPIC_API_KEY` in `.env`. Never commit `.env`. Unit tests never call Claude and need no credentials.

## Run the app
Create a participant, then start the server; it serves the chat page too:
```
.venv/bin/python -m src.api.dev create p_try --tz America/New_York   # prints the personal link
.venv/bin/uvicorn src.api.app:app --reload
```
Open the personal link that `create` printed (`/?p=p_try#t=<token>`; decision 0024). The page keeps it on this
device, shows the consent text first, and opens the chat once you agree. A lost link: `dev token p_try --rotate`
(the old one stops working). Withdrawing is in Settings, or `dev withdraw p_try [--copy] --app-stopped` with the app stopped. Every API route needs the token, and all but consent need consent too. Set
`MIRROR_PUBLIC_URL` to the address participants use. Each message runs the full turn
(safety check, hard rules, director, voice) through real Claude, so `ANTHROPIC_API_KEY` must be set. Participant
files go to `MIRROR_DATA_DIR` (default `data/`).

The page has three tabs: **Chat** (with a "Mirror wrote to you" list of check-ins waiting for an answer),
**What Mirror thinks** (the beliefs view, decision 0021) and **Settings** (the three preferences).

Check-ins and nightly reflection run only when the scheduler is on: `MIRROR_SCHEDULER=1 uvicorn src.api.app:app`
(every 15 minutes; decision 0022). To try a check-in without waiting, run the scheduler once at a chosen time:
```
.venv/bin/python -m src.api.dev checkins p_try --at 2026-12-09T09:00-05:00
.venv/bin/python -m src.api.dev beliefs p_try           # what the participant's beliefs tab shows
.venv/bin/python -m src.api.dev beliefs p_try --full    # the exit interview's full view, researcher present
```

## Running it for the trial
The participant reaches the app **only over HTTPS**. Their token travels in every API call, so plain http to
another machine would expose it. Two ways to get HTTPS:
- **A tunnel service that provides HTTPS** (for example Cloudflare Tunnel or Tailscale Funnel). The app stays on
  `127.0.0.1` and the tunnel gives it a public `https://` address.
- **A reverse proxy with a certificate** (for example Caddy or nginx with Let's Encrypt) in front of uvicorn, with
  uvicorn listening only on `127.0.0.1`.

Then set `MIRROR_PUBLIC_URL` in `.env` to that `https://` address **before** making the participant's link, since
the link is built from it. `dev create` and `dev token --rotate` print a warning when the link isn't https and isn't
localhost; if you see it, fix `MIRROR_PUBLIC_URL` and make a new link with `dev token <id> --rotate`. Open the link
on your own phone once before sending it. The rest of the setup (scheduler on, data folder outside the repository,
spending limit) is in the checklist in `docs/study-protocol.md` §8.

## Load the personas
The three personas (`docs/personas.md`) live in `tests/fixtures/personas/P1.json`, `P2.json` and `P3.json`.
Tests use them two ways: `tests/fixtures/stub.py` (an in-memory understanding side) and
`tests/fixtures/seed_real.py`, which loads one into a real participant file through the contract only.
To load one into a fresh folder by hand (the folder must not already hold that participant):
```
.venv\Scripts\python -m tests.fixtures.seed_real P1 data\personas
```
On macOS or Linux use `.venv/bin/python` and forward slashes.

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
.venv\Scripts\python -m demos.week
```
**The interaction side's first real-API run:** checklist in `docs/real-api-checklist.md` (the voice's tool loop, check-in openers, empty replies, HR-10 on real prompts). The two voice items (tool rounds, a conversation that starts with a check-in) are checked by `python -m demos.converse_checks` (about 6 Claude calls).

**The real-API check (before integration):** the same week, unscripted, through real Claude. Needs
`ANTHROPIC_API_KEY` in `.env`; makes roughly 40-60 calls (set `MIRROR_UNDERSTANDING_MODEL` to try a cheaper
model first). It ends with a CHECKS section and exits with code 1 if any automatic check fails.
```
.venv\Scripts\python -m demos.real_run
```
Each run's output is kept in `demos/runs/` to compare prompt versions: `first-real-run.txt` (before PR #7) and `2026-12-06-after-pr7.txt`. Save a new one with `python -m demos.real_run | tee demos/runs/$(date +%F)-<what-changed>.txt`.
Add a folder path at the end to keep the participant file somewhere you choose (it must not already hold `p_sam.sqlite`).

See the understanding pipeline step by step (fake LLM by default; add `--real` to use Claude):
```
.venv\Scripts\python -m demos.pipeline part1
.venv\Scripts\python -m demos.pipeline part2
.venv\Scripts\python -m demos.pipeline part3
.venv\Scripts\python -m demos.pipeline evaluation
.venv\Scripts\python -m demos.pipeline feedback
.venv\Scripts\python -m demos.pipeline retrieval
```
**Evals** (real Claude; see `evals/CATALOGUE.md` for the case format):
```
.venv/bin/python -m evals.run                 # every case, Claude cases 5 runs each
.venv/bin/python -m evals.run E-001 E-06      # some ids, or id prefixes
.venv/bin/python -m evals.run --runs 1        # a quick single pass
```
Results go to `evals/results/` (git-ignored). The hard-rule cases that need no Claude also run in `pytest`
(`tests/evals/test_runner.py`).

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
