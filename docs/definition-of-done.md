# Definition of done

What "Done" and "Tested" mean in the build tracker, so the checkboxes mean the same thing for both of you.

**Status:** draft. **Decide on day 1** together with freezing the contract, which takes about 20 minutes. **Revisit on day 3** at integration, once the first eval runs show realistic pass rates. **Lock it by day 5**, before the simulation.

## Done

A task is **Done** when:
- the code is merged to `main`, and CI is green;
- the docs it affects are updated in the same change (see the PR template);
- if it touched the contract or a prompt, the other person has reviewed it.

## Tested, by kind of task

| Kind of task | Tested means |
|---|---|
| Deterministic code (schema, filters, scheduler, state) | Unit tests cover the normal case and at least one edge case, and they pass. |
| A hard rule (HR-n) | Its unit test **and** every linked eval pass **100%**. |
| An LLM judgment (director, hypothesis generation, revision) | Its linked evals pass at or above the target rate, and the rate is logged in `CHANGELOG.md`. **REVIEW:** target 80% over 5 runs per case. |
| The voice (reply quality) | Its judge evals pass at the target rate, **and** one person other than the author has read 10 sample replies and found none that break a principle. |
| UI (chat, beliefs view, settings) | Walked through by hand on a laptop and a phone-width window, with no errors in the console. |
| Study infrastructure (consent, export, deletion) | Tested end to end on a throwaway participant: their data is exported, deleted, and confirmed gone. |

## Not required for the prototype

Load testing, cross-browser testing beyond one browser, and full coverage targets.
