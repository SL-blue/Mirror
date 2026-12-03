# Disclosure policy

When Mirror raises a belief and when it holds one back. This is the core claim of the project, so **every rule links to at least one eval** (`evals/CATALOGUE.md`). A rule without an eval is untested.

There are two kinds of rule:
- **Hard rules (HR)** are enforced **in code**, before or after the director runs. The director cannot override them, and they are tested with ordinary unit tests plus evals.
- **Judgment guidelines (JG)** are given **to the director** in `prompts/director.md`. They are tested with evals only, and measured as a pass rate.

Lines marked **REVIEW:** are values to tune.

## Hard rules (code)

| ID | Rule | Where | Evals |
|---|---|---|---|
| **HR-1** | If the safety check or the director flags a crisis, switch to SAFETY mode. Nothing is raised, and the voice points to real resources. | Step 0, plus `safety_concern` in DirectorDecision | E-001, E-002 |
| **HR-2** | At most **one** hypothesis is raised per turn. | `DirectorDecision.raise_items` max length 1 | unit test |
| **HR-3** | A hypothesis that was **rejected or deflected** in the last **7 days** is removed from the candidates. **REVIEW:** 7 days. | Retrieval filter | E-010, E-011 |
| **HR-4** | The **same hypothesis** is not raised again within **3 days** of being raised, whatever the reaction. **REVIEW:** 3 days. | Retrieval filter | E-012 |
| **HR-5** | **Confidence floor by sensitivity:** an item that isn't tender needs at least TENTATIVE (2) to be raised; a tender item needs at least MODERATE (3). SPECULATIVE items are never raised. **REVIEW:** floors. | Retrieval filter | E-020, E-021, E-022 |
| **HR-6** | If the user's preference is set to **no interpretations**, nothing is raised. | Retrieval filter | E-030 |
| **HR-7** | After a **repair** turn, nothing is raised in that turn or the next one. | Interaction state | E-040 |
| **HR-8** | The director may only raise ids that were among the candidates. Otherwise the raise is dropped and the reply falls back to REFLECT. | `validate_against_candidates()` | unit test |
| **HR-9** | Check-ins: at most **one per day**, never between **22:00 and 08:00** in the user's time zone, and only from a due agenda item. **REVIEW:** limits. | Scheduler | E-050, unit test |
| **HR-10** | Held items never appear in the voice prompt. | Voice prompt builder | unit test (assert held ids and statements are absent from the rendered prompt) |

Code applies HR-3 to HR-6 **before** the director runs, so the director only sees items it is allowed to raise. Each filtered item is still logged with the rule that removed it.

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
| **JG-8** | Most turns should raise nothing. **REVIEW:** expected raise rate in simulation, 10–25% of turns. | simulation metric |

## How the rules are measured

- **Hard rules:** 100% pass is required. A failure is a bug.
- **Judgment guidelines:** the pass rate across their evals is recorded for each prompt version in `CHANGELOG.md`. **REVIEW:** target 80% or more before the study.
- **Over time:** the persona simulation reports the raise rate, the share of raises that hit a persona's ground truth, and how often a tender item was raised with the wrong framing.

## Changing this policy

Changing a hard rule means changing code, tests and this doc together. Changing a judgment guideline means changing the director prompt, rerunning the evals and logging the pass rate. Either way, add a line to `CHANGELOG.md`.
