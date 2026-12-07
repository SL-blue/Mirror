# 0022 · How check-ins are sent, what an opener may raise, and when the agenda item is done

- **Date:** 2026-12-06
- **Status:** accepted
- **Decided by:** B (Lan)

## Context
Phase 3 adds Mirror's one proactive behavior: a check-in sent from a due agenda item (CLAUDE.md section 6, item 5; HR-9). Several questions were open: when the agenda item counts as done, whether the opening message may raise a belief, what happens after a crisis, how often skips are logged, and when nightly reflection runs.

## Decision
1. **`mark_agenda_done` is called once the opener has been stored**, not when the person replies. The opener is the turn that addresses the item; the reply reaches the understanding side as an Episode.
2. **An opener may raise one belief**, under all the usual hard rules (HR-3 to HR-7, HR-11) plus two more for openers only:
   - the belief must be **linked to the agenda item** being checked in on (`AgendaItem.linked_item_ids` or `HypothesisItem.agenda_ids`), and
   - it must **not be tender** (a tender belief may still come up later in that conversation, once the person has replied).
   The mode of an opener is always `check_in`; a raise is allowed in `check_in` as well as `offer_hypothesis`. The raise is listed in the Episode's `surfaced_item_ids`, so HR-4 and the next turn's reaction labeling work as in chat.
3. **No check-in for 48 hours after a SAFETY turn** (REVIEW: 48 h). Logged as `skipped_recent_safety` (migration 0006).
4. **No check-in while the person is chatting:** if they sent a message in the last 30 minutes (REVIEW), the scheduler waits and logs nothing. The director in that conversation already sees the due item and can address it.
5. **Skips are logged once per agenda item, status and local day**, not every 15 minutes.
6. **If the director or the voice fails, nothing is sent** and nothing is logged; the next run tries again.
7. **Nightly reflection** runs from the same scheduler: once per participant per local night, from 03:00 (REVIEW), never while a turn for that participant is running.

## Why
1. Waiting for a reply would leave an unanswered time-bounded item due the next day, and Mirror would check in about the same thing twice. A persistent item just moves its review forward.
2. The person sees only what the everyday beliefs view allows (decision 0021), and the item is the reason for the check-in. Limiting openers to linked, non-tender beliefs keeps the one unprompted message from opening a tender topic out of nowhere.
3. A light "how did the meeting go?" soon after a crisis would feel careless.
4. Two Mirror messages competing in one sitting would be confusing.
5. Quiet hours alone would otherwise write about 40 identical rows a night.

## Consequences
- `src/interaction/checkins.py` (`run_due_checkins`), `src/interaction/scheduler.py` (APScheduler, `MIRROR_SCHEDULER=1`), migration 0006, `DirectorDecision` and `build_voice_variables` accept a raise in `check_in`, `prompts/director.md` gets a check-in section.
- HR-9 in `docs/disclosure-policy.md` lists the opener rules; evals E-050 to E-055.
