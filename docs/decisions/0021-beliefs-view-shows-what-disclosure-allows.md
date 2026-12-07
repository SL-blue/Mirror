# 0021 · The beliefs view shows what the disclosure rules allow; the full view only in the exit interview

- **Date:** 2026-12-06
- **Status:** accepted
- **Decided by:** B (Lan)

## Context
The beliefs view lists what Mirror believes about the person, each with a "this is wrong" button (CLAUDE.md section 6). Showing a belief is itself a disclosure: a list of every active belief would show SPECULATIVE hunches and tender items that the disclosure policy would never raise in chat. Three options were on the table (mission, Phase 3): (a) every active belief, (b) only what the disclosure rules would allow, (c) (b) in the everyday app and the full view only in the study's exit interview, with the researcher present.

## Decision
**(c).**

- **The everyday view** (the web page, for the participant) shows an active belief only if the rules that describe *what* may be said would let it be raised. Rules about *when* (HR-3, HR-4, HR-7) don't apply to a list the person opens themselves.
  - Nothing at SPECULATIVE. Tender items only at MODERATE or above (HR-5), and with `interpretations = light`, nothing below MODERATE (`hard_rules.confidence_floor`, the same function the chat uses).
  - With `interpretations = none` (HR-6) the view shows no beliefs, with a line saying why and that the setting can be changed.
- **The full view** (every active belief) is only for the exit interview, with the researcher present. It is not a web route: it is a command run on the researcher's machine, `python -m src.api.dev beliefs <participant_id> --full`, so it can't be reached from a participant's link.
- **In both views:** a belief marked `private` is never shown. Each belief shows its statement and how sure Mirror is, in plain words (e.g. "a hunch", "fairly sure"). The basis (it cites episodes and may mention other people), the sensitivity description, ids and enum labels are never shown.
- **"This is wrong"** may be clicked only on a belief the view is currently showing. It calls `record_response` with `kind = rejected`, `labeled_by = "user"`, `conversation_id = "beliefs-view"` and the person's own words, if they typed any. After the click the page hides the belief and thanks them; the belief itself stays (principle 5). Until the contract carries `out_of_chat_reactions` (decision 0018), the server can't tell the belief was clicked, so a reload shows it again.

## Why
- The everyday view is speech, like a chat raise, so it should not say more than chat would. The person opens it themselves, so timing rules don't apply, but the confidence and sensitivity floors do.
- The full view matters for the study (the "memory reveal" in the exit interview, `docs/study-protocol.md`). With a researcher present, a surprising or tender belief can be talked through.
- Rejected (a): a SPECULATIVE hunch about a tender topic shown on a screen is exactly the intrusive disclosure Mirror is built to avoid.
- Rejected (b) alone: the exit interview needs to show what Mirror held back.

## Consequences
- `src/interaction/beliefs_view.py` builds both views from the contract. The contract has no call that lists beliefs, so the view reads `get_relevant_context`, which returns every active belief while retrieval is naive. A request for a `list_beliefs` contract call is filed for A (`docs/requests.md`); switching is a change in one function.
- Statements are A's text, shown as written. Pronouns in them follow A's open pronoun request; harsh self-descriptions in quotes (decision 0019) are shown as quotes.
- Evals: E-080 (what each view shows), E-081 (the click). E-013 stays blocked on decision 0018.
