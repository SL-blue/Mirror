# Data model

The full storage schema: every table in a participant's SQLite file. The contract (`src/contract.py`) shows only what crosses between the halves; this doc covers what each half stores.

**Migrations:** each person writes the migrations for their own tables. Person A writes the understanding tables, Person B the interaction tables. The shared `participant` table is written by Person A on day 1. See decision 0016.

Conventions for every table: `id` is a text id with a prefix (`h_`, `f_`, `ep_`, `rev_`, `rx_`, `ag_`…); timestamps come from the simulated clock and are stored as UTC ISO-8601 text written by `src.db.to_db_time()` (so text order is time order); nested structures are JSON text columns checked with `json_valid()`; booleans are `0/1`.

**How tables are created:** numbered SQL files in `migrations/` (`0001_…sql`), applied in order by `src/db.py` (`open_participant_db(path)`), each in one transaction, and recorded in `schema_migrations`. Never edit a merged migration; add a new one. Rules the database can enforce are written as `CHECK` constraints and triggers, and each has a unit test in `tests/understanding/test_tables.py`.

**One file per participant,** so only `episode` carries `participant_id` (as received from the contract); the other understanding tables don't repeat it.

Sections marked **TODO (A)** are still open for Person A. Items marked **PROPOSED, needs A's sign-off** are drafted but not yet agreed.

---

## Shared

### `participant`
| Field | Type | Notes |
|---|---|---|
| id | text | |
| timezone | text | IANA zone name; needed for check-in hours (HR-9) |
| created_at | datetime | |
| study_arm | text, nullable | **REVIEW:** only if the study compares conditions |

A trigger allows exactly one row per file. *(migration 0001)* The interaction side reads `timezone` from it (`store.participant_timezone`), for the director's local times and HR-9; it never writes it.

---

## Understanding side: Person A

### `episode`: settled shape
Matches `Episode` in the contract (`surfaced_item_ids` as a JSON array; `response_mode` and `initiated_by` checked against the contract enums). Stored as received: triggers refuse `UPDATE` and `DELETE`. `(conversation_id, turn_index)` is unique. *(migration 0002)*

### `shared_fact`: settled shape
Matches `SharedFact` in the contract, plus:
| Field | Type | Notes |
|---|---|---|
| superseded_by | text, nullable | When a fact changes ("Mei moved"), the new fact points back; the old one stays. |

### `hypothesis` (Layer 2)
Fields from the original schema design. **In** means the prototype builds it.

| Field | Type | Prototype | Notes |
|---|---|---|---|
| id, created_at, last_revised_at | | in | |
| type | text | in | Epistemological. The original list: claim, pattern, tendency, preference, aversion, aspiration, value, capability, context_fact. **TODO (A):** confirm the list. Stored as free text with no CHECK until then; add one in a new migration. **Draft in use (D2, REVIEW):** the generator may propose only claim, pattern, tendency, preference, aversion, aspiration, value, capability. `context_fact` is left out: plain facts live in `shared_fact`, so a hypothesis type for them would hold two concepts (principle 7). |
| category | text | in | Organizational. Free text, no CHECK yet. **TODO (A):** starting list of categories. **Draft in use (D2, REVIEW):** work, study, relationships, health-habits, routines, self-view, leisure, other. |
| content | text | in | Called `statement` in the contract. |
| confidence | int 1–5 + text basis | in | See `confidence-and-sensitivity.md`. Two columns, `confidence` and `basis`. Null while `status = proposed`; both required when `active`; `basis` required when `superseded` or `retracted`. |
| stability | text | **out** (REVIEW: D1 default) | How likely this is to change about the user. Not built: nothing reads it, and a later migration can add it. |
| sensitivity | JSON `{description, types[], trajectory}`, nullable | in | CHECK: description is text, types is a non-empty array, trajectory is one of the four enum values. |
| private | bool | in | |
| supporting_evidence | list of episode ids | in | |
| complicating_evidence | list of episode ids | in | |
| status | enum, see below | in | Decision 0015 (accepted) |
| superseded_by | text, nullable | in | Set only when `status = superseded`. |
| related_threads | list | out | Layer 3 is deferred. |
| schema_version | int | in | Defaults to 1. |

Hypotheses are never deleted (a trigger refuses `DELETE`); they are revised. *(migration 0002)*

**How a hypothesis is born (D2):** `src/understanding/hypotheses.py` stores each new item with `status = proposed`, `confidence` and `basis` null, and its evidence episode ids. Why it was proposed (the generator's rationale and prompt version, plus any match to a retracted item) goes in a `revision` row with `field = created`, `trigger_kind = episode`, not in `basis`: basis explains a confidence level, and a proposed item has none yet.

#### `status` (decision 0015, accepted)

Status and confidence are two separate concepts. **Confidence** says how strongly Mirror believes something. **Status** says where the item is in its life: whether it is a live belief that can be used. The original `tentatively_held` value is dropped, because it duplicates low confidence (1–2).

| Status | Meaning | Returned by `get_relevant_context`? |
|---|---|---|
| `proposed` | Generated from observations, not yet evaluated. No confidence yet. | No |
| `active` | Evaluated and currently believed, at some confidence. | Yes |
| `superseded` | Replaced by a refined item (`superseded_by` points to it). Kept for history. | No |
| `retracted` | Mirror now judges it wrong. Kept so the pipeline doesn't form the same wrong idea again. | No |

Transitions. Each one writes a `revision` row: one row per changed field, written by `src/understanding/revision.py::apply_changes` (the only code that changes a hypothesis). The evaluation step (`src/understanding/evaluation.py`) runs after generation in every non-safety turn; it touches only `proposed` items and makes no LLM call when there are none.

| From → to | Triggered by | Rule |
|---|---|---|
| proposed → active | The evaluation step | It assigns a confidence and a basis. **As built (D3):** a newly activated item is capped at MODERATE (3), because STRONG needs the user's engagement and ESTABLISHED their confirmation, and a proposed item has never been raised. A basis that cites no episode gets the evidence ids appended. |
| proposed → retracted | The evaluation step | It doesn't hold up. The basis says why. |
| active → superseded | Revision or reflection | A sharper version replaces it. |
| active → retracted | **Reflection only**, never the reactive cycle | Needs counter-evidence beyond the user's say-so. **A single rejection never retracts:** it lowers confidence instead (feedback is evidence, not a verdict). Tested by U-008. |
| retracted → active | Reflection | Only with new evidence, recorded in the revision. |

**Reflection as built (D4, `src/understanding/reflection.py`, prompt `reflect` v0.1):** run by hand (`Understanding.reflect(participant_id)`); APScheduler can call the same function nightly. It shows the LLM every active item (with its basis, raises and reactions in the user's words) and every retracted item, plus the turns they cite and the last 40 non-safety turns. For each item the LLM answers `keep`, `supersede`, `retract` or `reactivate`; the code enforces:
- **retract** (active only) needs at least one counter-evidence turn that is **not** a turn where Mirror raised the item and **not** the next turn in that conversation (the person's reply). Otherwise it is refused and the item stays active: the user's say-so alone never retracts (U-008, U-022). Counter-evidence ids are added to `complicating_evidence`; confidence is left as it was.
- **reactivate** (retracted only) needs a turn the item never cited, dated after its retraction (`last_revised_at`), and restarts at no more than TENTATIVE (2) (REVIEW). The turn is added to `supporting_evidence`.
- **supersede** (active only) points `superseded_by` at another active item, or at a new item born `active` (revision `field = created`, `trigger_kind = reflection`). The new item is capped at MODERATE (3), like any never-raised item; it is not tied to the old item's confidence, because reactions to the old wording lowered that and they stay in the old item's history (REVIEW). It inherits the old item's `sensitivity` and `private` flag.
- Every change goes through `apply_changes` with `trigger_kind = reflection` and `trigger_id` = the run id (`refl_...`), so one night's changes can be grouped. Each item gets at most one decision; anything else is logged and ignored.
- Reflection does **not** yet raise or lower the confidence of an item it keeps (only reactions do). A gap to close after the prototype.

Before creating a new hypothesis, the pipeline checks it against `retracted` items. If the new one matches a retracted item and brings no new evidence, it is not created. **As built (D2):** "matches" = the generator flags `resembles_retracted_id`, or the statement equals a retracted one word for word (case and spacing ignored). "New evidence" = at least one supporting episode that the retracted item didn't cite (supporting or complicating) and that is dated after the retraction (`last_revised_at`). A match with new evidence becomes a **new** proposed item; the retracted item is unchanged (only reflection reactivates).

### Concurrency (PR review, B)
`record_observation` may run in the background, so two runs for one participant can overlap, and a reaction can arrive while a run waits for Claude. Two guards:
- **Write transactions that re-read.** Every read-then-write of a hypothesis happens inside `db.write_transaction` (`BEGIN IMMEDIATE ... COMMIT`), which takes SQLite's write lock first and re-reads the row inside it. LLM calls happen outside it. Evaluation leaves an item that is no longer `proposed`; reflection leaves an item whose `status` or `last_revised_at` changed since the snapshot the LLM judged (it is reviewed next run); `record_response` reads and writes under the lock, so it always appends to the current basis. This works across processes.
- **A per-participant lock** (`service.participant_lock`, one `threading.Lock` per file in this process) around record_observation's analysis steps, `reflect` and `delete_participant`, so runs for one person don't overlap or waste Claude calls, and a file is never deleted mid-run. The episode is saved **before** the lock (so `RaiseNotFound` stays short), and `record_response` never takes it (the chat never waits on a Claude call). A run that finds the participant deleted while it waited stops quietly.
- Every connection uses **WAL** and a 10 s **busy timeout** (`db.connect`), because both sides share each file: readers and the writer don't block each other, and a second writer waits instead of failing. WAL adds `-wal` and `-shm` files; `delete_participant` removes them and `export_participant` copies what is still in the WAL.
- Not covered: fact extraction and agenda planning from two **processes** at once could still store a duplicate (both are plain inserts with a dedupe read before the LLM call). Run one worker per participant file, or move those writes into `write_transaction` with a re-check, before scaling out.

### Export and deletion (D6, `src/understanding/store.py`)
- `export_participant(id, destination)`: copies the participant's whole file (both sides' tables) with SQLite's backup API, so the copy is consistent while the app runs. `destination` is a file path or an existing folder (then `<id>-export-<UTC time>.sqlite`). Never overwrites; checks the copy (`integrity_check` and the participant row) and removes it if the check fails.
- `delete_participant(id)`: removes the file and its `-wal`, `-shm` and `-journal` side files, then confirms none is left (raises otherwise). Every later call for that id raises `UnknownParticipant`. Writing the registry row is the caller's job (B owns the registry).
- No redaction: an export to the participant is all of their own data. Redacting `private` items applies to **study** exports of the logs (B).

### `revision`: append-only
One row per changed field: a delta, not a snapshot. Triggers refuse `UPDATE` and `DELETE`. *(migration 0002)*

| Field | Type | Notes |
|---|---|---|
| id | text | `rev_…` |
| item_id | text → hypothesis | |
| at | datetime | |
| field | text | e.g. `confidence`, `status`, `basis`, or `created` |
| old, new | JSON, nullable | The old and new value, JSON-encoded |
| trigger_kind | enum | `episode`, `reaction`, `evaluation`, `reflection`. **REVIEW:** split from the suggested single `trigger` column, because evaluation and reflection runs have no episode or reaction id. |
| trigger_id | text, nullable | The episode or reaction id. Required when `trigger_kind` is `episode` or `reaction`. For `reflection`, the run id (`refl_…`); null for `evaluation`. |
| note | text, nullable | |

### `reaction`: written by `record_response`
Append-only: triggers refuse `UPDATE` and `DELETE`. *(migration 0002)*

| Field | Type | Notes |
|---|---|---|
| id | text | `rx_…` |
| hypothesis_id | text → hypothesis | |
| episode_id | text → episode, nullable | The turn where the item was raised. Required when `labeled_by = llm`; may be null for a "this is wrong" click in the beliefs view. `UserReaction` carries only `conversation_id`, so the understanding side finds it as the latest episode in that conversation whose `surfaced_item_ids` contains the hypothesis. **REVIEW** |
| conversation_id | text | From `UserReaction` |
| kind | enum | The contract's `ReactionKind` |
| user_words | text | Verbatim; this is the evidence |
| labeled_by | enum | `llm` or `user` |
| at | datetime | |

**How a reaction is weighed (D3, `src/understanding/feedback.py`, no LLM):** `rejected` lowers confidence by one level (never below 1) and appends the user's words to the basis; `accepted` raises it by one (ESTABLISHED needs at least two acceptances, REVIEW); `partly` appends the words without moving confidence (REVIEW); `deflected`, `ignored` and `unclear` are recorded only. Status never changes and nothing is deleted. Only `active` items are weighed; a reaction to any other item is stored and changes nothing. An identical reaction sent twice is stored once. If `labeled_by = llm` and no stored episode in that conversation raised the item yet, `record_response` raises `RaiseNotFound` so the caller retries (the raising turn may still be in `record_observation`'s background queue).

`times_raised` in the contract is built from the episodes whose `surfaced_item_ids` include the item, joined to their reaction rows (a raise with no reaction yet has `reaction: None`).

**How retrieval reads these tables (D3, `src/understanding/retrieval.py`, no LLM, deliberately naive):**
- `get_relevant_context` returns every `active` hypothesis at or above `min_confidence` (highest confidence first), then every current shared fact (newest first). Nothing is filtered for sensitivity, recent rejections or timing: those are the disclosure layer's rules. `agenda_ids` is empty until the agenda is built.
- `times_raised` follows the lineage: it includes the raises (and their reactions) of every item the hypothesis superseded, directly or through a chain (`hypotheses.lineage`), so a reworded idea still shows a recent rejection to HR-3. Reflection uses the same lineage for the say-so rule and shows the LLM the inherited raises and reactions. (PR review, B)
- `times_raised` lists raises only. A beliefs-view reaction (no episode) is weighed as evidence but is **not** in `times_raised`; the interaction side can't see it there. B decided HR-3 should count those clicks (decision 0018, proposed); the contract needs a separate field for them (`docs/requests.md`).
- `recall` scores current facts (`subject` + `fact`) and the `user_text` of non-safety episodes by word overlap (short stems, filler words dropped), ranks by matches then recency, and quotes only the matching sentences of the user's own words. It never reads `hypothesis`. No match returns an empty list. `private` facts are returned with their flag set; using it is the caller's job.

### `agenda_item`
Matches `AgendaItem` in the contract (`linked_item_ids` as a JSON array), plus `status` (`open`, `done`, `expired`; default `open`) and `closed_at` (set exactly when status isn't `open`). CHECKs: `time-bounded` items need `expires_at` and only they may have one; `persistent` items need `review_at` and only they may have one. All four lifecycle modes are allowed, to match the contract; the prototype builds two. *(migration 0002)*

`review_every_days` (integer 1-90, nullable): how often a persistent item comes back. Only persistent items may have one. *(migration 0003)*

**How the agenda works (D4, `src/understanding/agenda.py`):**
- **Created** by the agenda step at the end of `record_observation`, only when the turn stored a new fact or activated a hypothesis (prompt `plan_agenda` v0.1). The code keeps an item only if it links to at least one current fact or active hypothesis; a time-bounded item has an `expires_at` (with a UTC offset) still in the future and a `due_at` before it; the description isn't already on the open agenda; and at most 2 are added per turn. A `due_at` already past means "due now" (stored as null). A persistent item's first `review_at` is one period after it is created.
- **Due** (`get_due_agenda(participant_id, now)`): open time-bounded items with `due_at` null or <= now and `expires_at` > now; open persistent items with `review_at` <= now. Earliest first. On the way, open time-bounded items with `expires_at` <= now become `expired` (`closed_at` = now).
- **Addressed** (`mark_agenda_done(participant_id, agenda_id)` in the contract, agreed by A and B in the PR review): a time-bounded item becomes `done`; a persistent item stays `open` and its `review_at` moves to now + `review_every_days` (default 7).
- **Reflection** closes (`expired`) a persistent item whose links are all hypotheses that are no longer active.
- `HypothesisItem.agenda_ids` lists the **open** items whose `linked_item_ids` contain that hypothesis.
- The description is written as an action ("Ask how the exam went") and must not state a belief, because a check-in may say it out loud (prompt rule, eval U-020).


---

## Interaction side: Person B

Person B writes the migrations for these tables. Build order follows the tracker: `interaction_state` and `director_log` (days 2–3), `preferences` (day 2), `checkin` (day 4), `rating` and `consent` (day 6).

**As built (Phase 1, B):** all seven tables in *migration 0004* (plus `conversation_turn`, *migration 0005*, Phase 2) (`migrations/0004_interaction_tables.sql`), read and written only by `src/interaction/store.py` (and later `src/study/`), each read-then-write inside `db.write_transaction`. Choices that go beyond the tables below:
- **No foreign keys into the understanding tables** (decision 0016). `episode_id` here is plain text: `record_observation` runs in the background, so the episode can be stored after the `director_log` row.
- **Append-only:** `director_log` and `preference_change` refuse `UPDATE` and `DELETE` (triggers). `director_log.episode_id` is unique: exactly one row per turn.
- `director_log.decision` may be null **only** when the step-0 safety check fired and the director never ran (CHECK).
- `director_log.filtered` logs one rule per item: the turn-wide rules HR-6 and HR-7 first, then HR-3, HR-4, HR-5 (`src/interaction/hard_rules.py`); private facts under HR-11; for a check-in opener, HR-9's opener rules (decision 0022).
- **Migration 0009 (Phase 4):** `director_log.safety_check_failed`.
- **Migration 0006 (Phase 3):** `checkin` rebuilt to add the status `skipped_recent_safety` (SQLite can't change a CHECK in place), plus an index on `conversation_id`; `interaction_state.last_reflection_at`.
- `checkin` adds `at` (when the scheduler decided) and CHECKs that only `sent` rows have `sent_at`, `conversation_id` or `user_replied_at`.
- `rating.trigger` is named **`trigger_kind`**, because `trigger` is an SQL keyword (same name as `revision.trigger_kind`).
- JSON shape checks use `IS`, not `=`, because SQLite passes a CHECK that evaluates to NULL (e.g. a missing key).
- **The study registry** is `migrations/registry/0001_registry.sql`, applied by `src/study/registry.py` to `data/registry.sqlite` (`MIRROR_REGISTRY_PATH`), never by the participant migration runner. It adds `consented_at` to the four columns below (so the registry alone shows when each person joined), refuses `DELETE`, and requires a withdrawal before `data_deleted_at`. Registry migration 0002 adds `export_made_at`: when the participant's readable copy was written to `data/exports/` (decision 0025), so the copy outside their file is on record and deleted by the retention date.

### `interaction_state`: one row per participant
| Field | Type | Notes |
|---|---|---|
| participant_id | text, PK | |
| last_raised | JSON `{item_id, episode_id, turn_index}`, nullable | Feeds the director's "raised last turn" input. Cleared once the reaction has been labeled. |
| repair_block_turns_left | int, default 0 | HR-7: user turns still blocked after the last repair, in any conversation. A repair turn sets it to 2 (REVIEW, `policy_config.REPAIR_BLOCK_USER_TURNS`); each later user turn counts it down; a check-in opener doesn't. Replaces the first draft's `repair_turn_index`, which was per conversation (decision 0017). |
| last_checkin_at | datetime, nullable | When the last check-in was sent. HR-9's daily limit counts `sent` rows in `checkin` since local midnight. |
| current_conversation_id | text, nullable | |
| last_reflection_at | datetime, nullable | When the scheduler last ran nightly reflection for this participant (once per local night, decision 0022). *Migration 0006.* |

**Done when:** E-040 passes, and reaction labeling works across turns (E-041, E-067).

### `director_log`: one row per turn
The evals check against this table, and the study analysis is built on it. **It stores ids, never statements**: statement text stays in the understanding tables, so redacting `private` items at export happens in one place.

| Field | Type | Notes |
|---|---|---|
| id | text | |
| participant_id, episode_id | text | |
| turn_index | int | |
| at | datetime | |
| safety_step0 | bool | Whether the step-0 safety check fired |
| candidates_before | list of ids | Returned by `get_relevant_context` |
| filtered | JSON list of `{id, rule}` | Which hard rule removed each item (HR-3 to HR-7, HR-9 for openers, HR-11 for private facts) |
| candidates_after | list of ids | What the director saw |
| decision | JSON | The full DirectorDecision |
| validation_problems | JSON list | From `validate_against_candidates()`, one line per problem (raise, fact, reaction or agenda) |
| fallback_applied | bool | Whether the turn fell back to REFLECT: HR-8 dropped a raise, or the director call failed (Phase 2). Other problems never set it |
| recall_calls | JSON list of `{query, returned_ids}` | |
| director_prompt_version, voice_prompt_version | text | |
| models | JSON | Which model ran the director and which ran the voice |
| latency_ms_director, latency_ms_voice | int | |
| rating_asked | enum, nullable | `raised` (a belief was raised this turn, a check-in opener included) or `random` (the 1-in-5 sample, at most once per conversation), null = not asked; never in a SAFETY turn. *Migration 0008, decision 0024.* With `rating` and `rating_skip` it gives the response and skip rates. |
| safety_check_failed | bool | The step-0 safety check itself failed and the turn is SAFETY only because Mirror fails closed (HR-1). Only with `safety_step0`. Not a crisis: HR-9's 48-hour pause ignores it, and `dev safety-turns` lists it apart. *Migration 0009, decision 0024.* No backfill (the table is append-only; no study data existed). |

**Done when:** every turn in a simulation run has exactly one row, including safety and fallback turns, and the eval runner can assert on it.

### `conversation_turn`: one row per turn *(migration 0005, Phase 2)*
The interaction side's own record of each conversation, written by `handle_turn` in the same transaction as the turn's `director_log` row and `interaction_state` update (`store.commit_turn`). The director and the voice read the recent turns from here, the next `turn_index` comes from here, and the chat page's history is served from here. Why not A's `episode` table: B never reads A's tables (decision 0016), and the episode is stored in the background, so it may not exist yet when the next turn starts. The text is the same as the episode's; both live in the one participant file, so deleting the file deletes both.

| Field | Type | Notes |
|---|---|---|
| id | text | `ct_…` |
| participant_id | text → participant | |
| conversation_id | text | |
| turn_index | int ≥ 0 | 0-based per conversation; UNIQUE with `conversation_id` |
| episode_id | text, UNIQUE | The `Episode.id` sent to `record_observation` (no FK: A's table) |
| user_text | text, nullable | Null only for a turn Mirror started (`initiated_by = mirror`, a check-in opener) |
| assistant_text | text | |
| response_mode | enum | The contract's `ResponseMode` |
| initiated_by | enum | `user` or `mirror` |
| at | datetime | |

Append-only (triggers refuse `UPDATE` and `DELETE`).

### `preferences`
| Field | Type | Values and effect |
|---|---|---|
| participant_id | text, PK | |
| interpretations | enum | `none`: nothing is raised (HR-6). `light`: only items at MODERATE or above, with `wonder` framing only. `normal`: the full disclosure policy. **REVIEW:** default value. |
| directness | enum | `gentle` or `direct`. Becomes a style line in the voice prompt. |
| checkins | enum | `on` or `off`. When off, the scheduler skips this participant. |
| updated_at | datetime | |

Plus a `preference_change` log: `participant_id`, `field`, `old`, `new`, `at`. Preference changes during the study are data worth keeping.

**Build:** the settings page; a function that renders preferences into the voice prompt's style lines; the HR-6 filter. Only the user can change preferences.

**As built (Phase 3):** `GET`/`PUT /api/participants/{id}/preferences` (a `PUT` changes only the fields sent) and the page's Settings tab. Read at the start of every turn, so a change applies from the next message. `interpretations` reaches `filter_candidates` (HR-6, the `light` floor), `enforce_decision` (`light` allows only `wonder`), the director prompt and the beliefs view; `directness` reaches the voice's style line and the director; `checkins` reaches `checkin_status`. Nothing on the understanding side is called (E-033).

**Done when:** E-030 passes, and changing a setting visibly changes the next reply.

### `checkin`
| Field | Type | Notes |
|---|---|---|
| id | text | |
| participant_id, agenda_id | text | |
| due_at | datetime | From the agenda item |
| status | enum | `sent`, `skipped_quiet_hours`, `skipped_daily_limit`, `skipped_disabled`, `skipped_recent_safety` (*migration 0006*), `expired`. Skips are logged too: they show the rules working, once per item, status and local day. `expired` is unused: `get_due_agenda` closes expired items before the interaction side sees them. |
| sent_at | datetime, nullable | |
| conversation_id | text, nullable | The conversation the check-in started |
| user_replied_at | datetime, nullable | |

**Build:** a scheduler job that runs every 15 minutes on the **simulated clock**. Each run calls `get_due_agenda`, applies HR-9 in the participant's time zone, and sends through the director (`check_in` mode) and then the voice.

**Done when:** E-050 passes, and Lin's persona gets exactly one check-in about the advisor meeting.

**As built (Phase 3, decision 0022):** `src/interaction/checkins.py`, `run_due_checkins(now, deps)`, called every 15 minutes by `src/interaction/scheduler.py` (APScheduler, only with `MIRROR_SCHEDULER=1`) and directly by tests and evals. A `sent` row is written in the same transaction as the opener's `conversation_turn` (`user_text` null, `initiated_by = mirror`, mode `check_in`) and `director_log` rows. `user_replied_at` is set by the first user turn in that conversation. `GET /api/participants/{id}/checkins` lists sent, unanswered check-ins from the last 3 days (REVIEW) for the page. E-050 to E-055.

### `rating`
| Field | Type | Notes |
|---|---|---|
| id | text | |
| participant_id, episode_id | text | Joins back to `director_log` |
| at | datetime | |
| helpful | int 1–5 | "How helpful was this reply?" (protocol wording) |
| intrusive | int 1–5 | "Did this reply feel intrusive?" |
| comment | text, nullable | |
| trigger_kind | enum | `raised` or `random`, copied from `director_log.rating_asked`. Named `trigger` in the first draft; renamed because `trigger` is an SQL keyword. |

**When to ask (decision 0024, `src/study/ratings.py`):** after every turn where something was raised, a check-in opener included, plus a random 1 in 5 of the other turns (`policy_config.RANDOM_RATING_RATE`), at most one random ask per conversation; never after a SAFETY turn. Stored as `director_log.rating_asked`; the page is told only `rate: true`, never why. Each asking turn takes one answer, a rating or a skip, and only a turn that asked takes either.

### `rating_skip`
*Migration 0010, decision 0024 (amended 2026-12-07).* One row when the person presses Skip on a rating question. Kept apart from `rating` so a skip is never read as a score; with `rating` and `director_log.rating_asked` it gives the response and skip rates. A skipped question isn't shown again.

| Field | Type | Notes |
|---|---|---|
| id | text | `rs_…` |
| participant_id | text | |
| episode_id | text, unique | Joins back to `director_log`; one skip per turn |
| at | datetime | |
| trigger_kind | enum | `raised` or `random`, copied from `director_log.rating_asked` |

### `consent`
| Field | Type | Notes |
|---|---|---|
| participant_id | text, PK | |
| consent_version | text | Matches the consent text version in `study-protocol.md` |
| accepted_at | datetime | |
| withdrawn_at | datetime, nullable | |

Chat is blocked until consent is accepted. **As built (Phase 4, decision 0024):** `src/study/consent.py` holds the text (`consent v1`, checked word for word against `study-protocol.md` by a test). Accepting writes the registry row first, then this row; a retry with the same version completes a half-finished accept. Until this row has the current version and no `withdrawn_at`, every API route except the consent routes returns 403, and the app's scheduler (`require_consent`) skips the participant. Withdrawing triggers export (if the participant wants it), then deletion of their database file. Because the file is deleted, the deletion itself is recorded **outside** it, in a study registry (`data/registry.sqlite`: `participant_id`, `consent_version`, `withdrawn_at`, `data_deleted_at`). Person B owns the registry.

**Done when:** the end-to-end check in `definition-of-done.md` passes on a test participant: export, delete, confirm the file is gone and the registry row exists.

---

### `access_token` *(migration 0007, Phase 4, decision 0024)*
| Field | Type | Notes |
|---|---|---|
| participant_id | text, PK | |
| token_sha256 | text | SHA-256 (hex) of the token in the participant's personal link. The token itself is never stored |
| created_at | datetime | When it was issued; `dev token <id> --rotate` replaces the row and the old link stops working |

Every `/api/participants/{id}/…` route compares the `Authorization: Bearer` token against this hash in constant time (`src/study/access.py`). A missing or wrong token, an unknown id and a deleted file get the same 404. Being in the participant's file, it is deleted with it.

## Changing the schema

Every change needs a migration, a line in `CHANGELOG.md`, and an update to this doc in the same commit. If a change touches a contract type, both people must review it.
