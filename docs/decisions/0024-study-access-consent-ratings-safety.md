# 0024 · Study access, consent, ratings and the safety check's failure mode

- **Date:** 2026-12-07
- **Status:** accepted
- **Decided by:** B (Lan)

## Context
Phase 4 puts Mirror in front of a real participant (`docs/study-protocol.md`). The Phase 2 routes had no authentication, chat had no consent gate, and several study details were open REVIEW items: how the participant's link is protected, when ratings are asked, what happens when the safety check itself fails, and which crisis resources apply.

## Decision
1. **Access tokens.** Each participant gets a token from `secrets.token_urlsafe(32)`, made by `python -m src.api.dev create` (or `dev token <id> --rotate`). Only its SHA-256 is stored, in the interaction table `access_token` inside the participant's own file, and compared with `hmac.compare_digest`. Every `/api/participants/{id}/…` route requires `Authorization: Bearer <token>`. A missing or wrong token, an unknown id and a withdrawn (deleted) participant all get the same 404. The link is `/?p=<id>#t=<token>`: the fragment never reaches the server or its logs. The page keeps the token in the browser's local storage, removes it from the address bar, and offers "Forget this device" in Settings. FastAPI's `/docs` pages are off.
2. **Consent gate.** Consent text **consent v1** (`src/study/consent.py`, checked word for word against the protocol by a test). Until it's accepted, only the consent, withdraw and help routes answer; chat, history, check-ins, beliefs and settings refuse. The scheduler skips anyone the registry doesn't list as consented and not withdrawn. The app refuses to serve consent text that still contains "REVIEW".
3. **Ratings.** Asked after every turn that raised a belief, **including a check-in opener that raised one**, and after a random 1 in 5 of other turns, with **at most one random ask per conversation**; **never** after a safety reply. **Skip is stored** (`rating_skip`, migration 0010), apart from scores, and a skipped question isn't shown again. The page is told only "ask for a rating", never why. (Random limit and stored skips added 2026-12-07, B, from A's review.)
4. **The safety check fails closed.** If step 0 errors or gives an unreadable answer, the turn becomes a SAFETY turn: the safety reply with resources, nothing raised, no rating.
5. **Crisis resources for the US** (`MIRROR_CRISIS_REGION=US`): 988, plus findahelpline.com and the local emergency number. Each entry carries its source and the date it was checked. A public Help page lists them, as the consent text promises.

## Why
- A token in the fragment keeps it out of server logs and Referer headers; the participant id alone is guessable. Storing only a hash in the participant's file means deleting the file deletes the token. A slow password hash isn't needed for a 256-bit random token. Rejected: a token in the query string (it lands in logs), and keeping tokens in the registry (the registry holds no per-participant state beyond the ethics record).
- Local storage over a per-session token: the participant uses a phone for a week and shouldn't need the link each time. The risk on a shared device is handled by "Forget this device".
- One random ask per conversation: with each turn a separate 1-in-5 draw, short chats asked most of the time (a 4-turn chat with no raise asks at least once 59% of the time), and in testing Asha was asked on 4 of 7 turns (1 raise, 3 random). Raises still always ask: the rating right after a raise is the one the study needs most, and raises are rare by design (HR-2, HR-4, JG-8's 10–25%), so a typical chat asks at most twice. Rejected: one ask of any kind per conversation (a random ask could block a raise's rating), one per day (too little data from a one-week trial), and a lower random rate (it still allows several asks in one chat).
- Skips stored apart from scores: a skip is a response, not a rating, so it never enters the score averages, while the skip rate shows how much the questions get in the way. A separate table also avoids rebuilding `rating` to make its scores nullable.
- Fail closed: with a real person, an unneeded safety reply costs little; a missed crisis costs much more.

## Consequences
- Migration 0007 (B): `access_token`, `director_log.rating_asked`. Migration 0010 (B): `rating_skip`.
- `src/api/app.py`: one dependency checks the token and, for gated routes, consent. `src/api/dev.py`: `create` prints the link; `token --rotate`, `withdraw`, `safety-turns`.
- Existing API tests send a token. Demos create participants with `dev create`, which prints a working link.
- A fail-closed turn is marked `director_log.safety_check_failed` (migration 0009). It is not a crisis signal: it doesn't start HR-9's 48-hour check-in pause, and `dev safety-turns` lists it apart from real safety turns. (Added 2026-12-07, Lan.)
- `dev create` and `dev token --rotate` warn when the link isn't https and isn't localhost; the trial runs only over HTTPS (README, "Running it for the trial").
- `docs/disclosure-policy.md` HR-1 changes from fail open to fail closed; `prompts/safety_check.md` is unchanged.
