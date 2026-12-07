# Decision records

One short file per settled decision, named `NNNN-short-title.md` and based on `0000-template.md`. Write a record **when the decision is made**, not afterwards. Once it's settled, don't reopen a decision without writing a new record that supersedes the old one.

## Decisions to record (backfill from earlier design work)

| # | Decision | Status |
|---|---|---|
| 0001 | Interaction-first; understanding plays a supporting role | TODO |
| 0002 | Belief and speech are separate operations | TODO |
| 0003 | Visibility is computed at runtime, not stored | TODO |
| 0004 | Summarize after reasoning, not before | TODO |
| 0005 | User feedback is evidence, not a verdict | TODO |
| 0006 | Hypotheses have both `type` (epistemological) and `category` (organizational) | TODO |
| 0007 | Five-level anchored confidence scale with a required basis | TODO |
| 0008 | Emotional sensitivity on items; contextual sensitivity judged at runtime; information privacy as a separate flag | TODO |
| 0009 | Revision history stored as deltas in a separate table | TODO |
| 0010 | Agenda items use `lifecycle_mode` instead of a generic expiry | TODO |
| 0011 | SQLite, one file per participant | TODO |
| 0012 | Each turn splits into a director and a voice; held items never reach the voice | TODO |
| 0013 | At most one hypothesis raised per turn | TODO |
| 0014 | The voice's recall tool searches facts and episodes, never hypotheses | TODO |
| 0015 | Hypothesis status is lifecycle, not strength (`proposed / active / superseded / retracted`) | **written; accepted** |
| 0016 | Each person writes the migrations for their own tables | **written; accepted** |
| 0017 | HR-7: after a repair, nothing is raised for the next 2 user turns, across conversations | **written; accepted** |
| 0018 | HR-3 counts a "this is wrong" click in the beliefs view (needs a contract field) | **written; proposed, needs A's sign-off** |
| 0019 | Beliefs may quote the person's harsh self-descriptions; Mirror makes no evaluative or clinical labels; not echoing harsh words is the voice's job | **written; accepted** |
| 0020 | The voice gets the recall tool only when the director sets `use_recall` (the person refers to the past); voice v0.3 builds no pattern from facts or recall | **written; accepted** (B) |
| 0021 | The beliefs view shows only what the disclosure rules allow (never `private`); the full view only in the exit interview, with the researcher present | **written; accepted** (B) |
| 0022 | Check-ins: agenda item done once the opener is stored; an opener may raise one linked, non-tender belief; none for 48 h after a SAFETY turn; nightly reflection from the same scheduler | **written; accepted** (B) |
| 0023 | HR-11: private facts are never offered to the director | **written; accepted** (B) |
