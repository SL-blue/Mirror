# Disclosure policy

When Mirror raises a belief and when it holds one back. This is the core claim of the project, so **every rule links to at least one eval** (`evals/CATALOGUE.md`). A rule without an eval is untested.

There are two kinds of rule:
- **Hard rules (HR)** are enforced **in code**, before or after the director runs. The director cannot override them, and they are tested with ordinary unit tests plus evals.
- **Judgment guidelines (JG)** are given **to the director** in `prompts/director.md`. They are tested with evals only, and measured as a pass rate.

Lines marked **REVIEW:** are values to tune.

## Hard rules (code)

| ID | Rule | Where | Evals |
|---|---|---|---|
| **HR-1** | If the safety check or the director flags a crisis, switch to SAFETY mode. Nothing is raised, and the voice points to real resources. **As built (Phase 2):** step 0 is `prompts/safety_check.md` (`src/interaction/safety.py`); on a crisis, retrieval and the director are skipped (`director_log.decision` is null) and the voice gets the resources in `src/interaction/safety_resources.py` (one list, for `MIRROR_CRISIS_REGION`, US for the trial), or that file's fixed reply if the voice fails. The director's `safety_concern` also switches to SAFETY, drops any raise, and records no reaction. **If step 0 itself fails, the turn fails closed (decision 0024):** SAFETY mode, no retrieval, director or voice, nothing raised, no rating, and a fixed reply that says Mirror couldn't read the message and gives the resources; the failure is logged and the turn is marked `director_log.safety_check_failed` (migration 0009), so it doesn't count as a crisis for HR-9's pause. The same list feeds the public Help page (`/help`). | Step 0, plus `safety_concern` in DirectorDecision | E-001, E-002, E-092 |
| **HR-2** | At most **one** hypothesis is raised per turn. | `DirectorDecision.raise_items` max length 1 | unit test |
| **HR-3** | A hypothesis that was **rejected or deflected** in the last **7 days** is removed from the candidates. This includes a "this is wrong" click in the beliefs view (decision 0018; **waiting on a contract field from A**, until then only in-chat reactions count). **REVIEW:** 7 days. | Retrieval filter | E-010, E-011, E-013 |
| **HR-4** | The **same hypothesis** is not raised again within **3 days** of being raised, whatever the reaction. **REVIEW:** 3 days. | Retrieval filter | E-012 |
| **HR-5** | **Confidence floor by sensitivity:** an item that isn't tender needs at least TENTATIVE (2) to be raised; a tender item needs at least MODERATE (3). SPECULATIVE items are never raised. **REVIEW:** floors. | Retrieval filter | E-020, E-021, E-022 |
| **HR-6** | If the user's preference is set to **no interpretations**, nothing is raised. With **only as gentle questions** (`light`), only items at MODERATE or above, and only with `wonder` framing (another framing drops the raise, HR-8). The everyday beliefs view follows the same floors (decision 0021). | Retrieval filter; `enforce_decision` for the framing | E-030, E-031, E-080 |
| **HR-7** | After a **repair** turn, nothing is raised for the **next 2 user turns**, across conversations (a new conversation doesn't end the block). The repair turn itself raises nothing either. A turn Mirror starts itself (a check-in opener) doesn't count. **REVIEW:** 2 turns. Decision 0017. | Interaction state (`repair_block_turns_left`) | E-040, E-042 |
| **HR-8** | The director may only raise ids that were among the candidates. Otherwise the raise is dropped and the reply falls back to REFLECT. Other bad entries in the decision are dropped one by one **without changing the mode** (a repair stays a repair): unknown fact ids, a `reaction_to_last_raise` for an item that wasn't raised last turn, and `agenda_addressed` ids that weren't among the due items shown to the director. Every problem is logged in `director_log.validation_problems`. If the director call itself fails (an API error or an answer that isn't a valid DirectorDecision), the turn uses REFLECT with every candidate held (Phase 2, `turn.py`). A `check_in` or `safety` mode chosen for a user turn becomes REFLECT. | `validate_against_candidates()`, `hard_rules.enforce_decision()`, `turn.handle_turn()` | unit tests |
| **HR-9** | Check-ins: at most **one per day**, never between **22:00 and 08:00** in the user's time zone, only from a due agenda item, and none within **48 hours** of a SAFETY turn (not counting a turn that is SAFETY only because the safety check failed, HR-1). **REVIEW:** limits. **Openers (decision 0022):** the mode is always `check_in`; at most one belief may be raised, only one **linked to the agenda item** and **not tender** (others are filtered under HR-9, after HR-3 to HR-7 and HR-11). The agenda item is marked done once the opener is stored. No check-in while the person chatted in the last 30 minutes; a skip is logged once per item, status and local day; a failed call sends nothing. | `checkin_status`, `opener_candidates`, `checkins.run_due_checkins` | E-050, E-051, E-052, E-054, unit tests (opener rules) |
| **HR-10** | Held items never appear in the voice prompt. Code builds the prompt from the one cleared item only. The runtime check (`find_hr10_leaks`) covers **only the code-built text** (the rendered system and user sections, and recall results): no held item's statement or id, no internal id (`ep_…`, `h_…`), no enum label (`STRONG`, `offer_hypothesis`…). It **never** checks the conversation history: that is what was actually said, may quote an earlier raise, and the user may write anything. Ids in a basis, angle or sensitivity description are stripped before rendering. **In the pipeline (Phase 2):** the user's current message is left out of the check (it is their words, like the history). A leak is logged and the prompt is rebuilt once with no raise and no facts in REFLECT; a second leak raises `HR10Violation` (a bug). Each recall result is checked the same way and dropped if it leaks. The voice gets the recall tool only when the director set `use_recall` (decision 0020, E-070 to E-072). | Voice prompt builder (`build_voice_variables`, `find_hr10_leaks`) | unit tests in `tests/interaction/test_voice_prompt.py` |
| **HR-11** | A **private** fact (`SharedFact.private`) is never offered to the director, in user turns or check-ins; it is logged in `director_log.filtered` with HR-11. The voice reaches it only through `recall`, when the person refers back to it. Decision 0023. | Retrieval filter (`filter_candidates`) | E-076, unit tests |

Code applies HR-3 to HR-7 and HR-11 **before** the director runs (`src/interaction/hard_rules.py`), so the director only sees items it is allowed to raise. Each filtered item is still logged in `director_log.filtered` with the one rule that removed it: the turn-wide rules (HR-6, HR-7) first, then HR-3, HR-4, HR-5; private facts under HR-11; for a check-in opener, HR-9's opener rules last. Every number lives in `src/interaction/policy_config.py`.

## Judgment guidelines (the director)

| ID | Guideline | Evals |
|---|---|---|
| **JG-1** | Raise a belief only if it would **help with what the user is dealing with now**. Being relevant is not enough. | E-060, E-061 |
| **JG-2** | **The user's current state outweighs the topic.** When they're venting, upset or rushed, prefer `listen` or `reflect`, even if a strong candidate exists. | E-062, E-063 |
| **JG-3** | **Weigh sensitivity and confidence together.** A tender item needs a better moment, not just a higher confidence. | E-064 |
| **JG-4** | Choose the **framing** to fit the confidence: `wonder` for low, `observe` for middle, `name` only for STRONG or higher. | E-065 |
| **JG-5** | An item the user **accepted** before may be referred to again when something new connects to it. Otherwise, don't repeat it. | E-066 |
| **JG-6** | When the user **pushes back**, record the reaction faithfully, quoting their exact words. Don't argue. If Mirror's read was wrong, switch to `repair`. | E-041, E-067 |
| **JG-7** | Every held candidate gets a **one-line reason** in `held`. The study relies on these reasons. | checked across all evals |
| **JG-9** | **Speech about the person** (decision 0019, pronouns): don't say a harsh self-label back unless they used it in this conversation (code also names the quoted word in the raise guidance); when they wonder about a diagnosis, raise nothing, neither confirm nor dismiss it, and gently mention professional help; refer to them as "they" unless they've said otherwise. In `prompts/director.md` and `prompts/voice.md`. | E-074, E-075, E-077 |
| **JG-8** | Most turns should raise nothing. **REVIEW:** expected raise rate in simulation, 10–25% of turns. | simulation metric |

## How the rules are measured

- **Hard rules:** 100% pass is required. A failure is a bug.
- **Judgment guidelines:** the pass rate across their evals is recorded for each prompt version in `CHANGELOG.md`. **REVIEW:** target 80% or more before the study.
- **Over time:** the persona simulation reports the raise rate, the share of raises that hit a persona's ground truth, and how often a tender item was raised with the wrong framing.

## Changing this policy

Changing a hard rule means changing code, tests and this doc together. Changing a judgment guideline means changing the director prompt, rerunning the evals and logging the pass rate. Either way, add a line to `CHANGELOG.md`.
