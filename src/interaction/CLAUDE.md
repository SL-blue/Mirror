# src/interaction: owned by Person B

This directory is the speech side: the turn pipeline (safety check, hard-rule filters, director, voice), repair, check-ins and preferences.
It talks to the belief side only through the `UnderstandingAPI` in `src/contract.py`, and never reads understanding tables.

- Read `docs/disclosure-policy.md` before changing filters, the director or the voice prompt. Every rule has an ID and linked evals.
- Held items never appear in the voice prompt (HR-10).
- Every turn writes exactly one `director_log` row.
