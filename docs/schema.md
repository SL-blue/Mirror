# Data model

The full storage schema: every table in a participant's SQLite file. The contract (`src/contract.py`) shows only what crosses between the halves; this doc covers what each half stores.

**Migrations:** each person writes the migrations for their own tables. Person A writes the understanding tables, Person B the interaction tables. The shared `participant` table is written by Person A on day 1. See decision 0016.

Conventions for every table: `id` is a text id with a prefix (`h_`, `f_`, `ep_`…); timestamps come from the simulated clock; nested structures are JSON columns.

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

---

## Understanding side: Person A

### `episode`: settled shape
Matches `Episode` in the contract. Stored as received, never edited.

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
| type | text | in | Epistemological. The original list: claim, pattern, tendency, preference, aversion, aspiration, value, capability, context_fact. **TODO (A):** confirm the list. |
| category | text | in | Organizational. **TODO (A):** starting list of categories. |
| content | text | in | Called `statement` in the contract. |
| confidence | int 1–5 + text basis | in | See `confidence-and-sensitivity.md`. Null while `status = proposed`. |
| stability | text | **TODO (A):** in or out? | How likely this is to change about the user. |
| sensitivity | JSON `{description, types[], trajectory}`, nullable | in | |
| private | bool | in | |
| supporting_evidence | list of episode ids | in | |
| complicating_evidence | list of episode ids | in | |
| status | enum, see below | in | **PROPOSED, needs A's sign-off** (decision 0015) |
| superseded_by | text, nullable | in | Set only when `status = superseded`. |
| related_threads | list | out | Layer 3 is deferred. |
| schema_version | int | in | |

#### `status`: PROPOSED, needs A's sign-off

Status and confidence are two separate concepts. **Confidence** says how strongly Mirror believes something. **Status** says where the item is in its life: whether it is a live belief that can be used. The original `tentatively_held` value is dropped, because it duplicates low confidence (1–2).

| Status | Meaning | Returned by `get_relevant_context`? |
|---|---|---|
| `proposed` | Generated from observations, not yet evaluated. No confidence yet. | No |
| `active` | Evaluated and currently believed, at some confidence. | Yes |
| `superseded` | Replaced by a refined item (`superseded_by` points to it). Kept for history. | No |
| `retracted` | Mirror now judges it wrong. Kept so the pipeline doesn't form the same wrong idea again. | No |

Transitions. Each one writes a `revision` row.

| From → to | Triggered by | Rule |
|---|---|---|
| proposed → active | The evaluation step | It assigns a confidence and a basis. |
| proposed → retracted | The evaluation step | It doesn't hold up. The basis says why. |
| active → superseded | Revision or reflection | A sharper version replaces it. |
| active → retracted | **Reflection only**, never the reactive cycle | Needs counter-evidence beyond the user's say-so. **A single rejection never retracts:** it lowers confidence instead (feedback is evidence, not a verdict). Tested by U-008. |
| retracted → active | Reflection | Only with new evidence, recorded in the revision. |

Before creating a new hypothesis, the pipeline checks it against `retracted` items. If the new one matches a retracted item and brings no new evidence, it is not created.

### `revision`: append-only
**TODO (A):** fields. Suggested: `item_id`, `at`, `field`, `old`, `new` (a delta, not a snapshot), `trigger` (an episode id or a reaction id), `note`.

### `reaction`: written by `record_response`
**TODO (A):** fields. It must include `hypothesis_id`, `episode_id` (the turn where it was raised), `kind`, `user_words`, `labeled_by` and `at`. This table is where `times_raised` in the contract comes from.

### `agenda_item`
Matches `AgendaItem` in the contract, plus **TODO (A):** `status` (open, done, expired), and how an item gets marked done.

> **Open question for both of you:** `agenda_addressed` is decided on the interaction side, but agenda items are stored on the understanding side. Either add a contract function such as `mark_agenda_done(participant_id, agenda_id)`, or pass it inside `Episode`. Decide before freezing the contract.

---

## Interaction side: Person B

Person B writes the migrations for these tables. Build order follows the tracker: `interaction_state` and `director_log` (days 2–3), `preferences` (day 2), `checkin` (day 4), `rating` and `consent` (day 6).

### `interaction_state`: one row per participant
| Field | Type | Notes |
|---|---|---|
| participant_id | text, PK | |
| last_raised | JSON `{item_id, episode_id, turn_index}`, nullable | Feeds the director's "raised last turn" input. Cleared once the reaction has been labeled. |
| repair_turn_index | int, nullable | Turn of the last repair. HR-7 blocks raises in that turn and the next. |
| last_checkin_at | datetime, nullable | For the one-per-day limit (HR-9). |
| current_conversation_id | text, nullable | |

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
| filtered | JSON list of `{id, rule}` | Which hard rule removed each item (HR-3 to HR-7) |
| candidates_after | list of ids | What the director saw |
| decision | JSON | The full DirectorDecision |
| validation_problems | JSON list | From `validate_against_candidates()` |
| fallback_applied | bool | Whether HR-8 dropped a raise and fell back to REFLECT |
| recall_calls | JSON list of `{query, returned_ids}` | |
| director_prompt_version, voice_prompt_version | text | |
| models | JSON | Which model ran the director and which ran the voice |
| latency_ms_director, latency_ms_voice | int | |

**Done when:** every turn in a simulation run has exactly one row, including safety and fallback turns, and the eval runner can assert on it.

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

**Done when:** E-030 passes, and changing a setting visibly changes the next reply.

### `checkin`
| Field | Type | Notes |
|---|---|---|
| id | text | |
| participant_id, agenda_id | text | |
| due_at | datetime | From the agenda item |
| status | enum | `sent`, `skipped_quiet_hours`, `skipped_daily_limit`, `skipped_disabled`, `expired`. Skips are logged too: they show the rules working. |
| sent_at | datetime, nullable | |
| conversation_id | text, nullable | The conversation the check-in started |
| user_replied_at | datetime, nullable | |

**Build:** a scheduler job that runs every 15 minutes on the **simulated clock**. Each run calls `get_due_agenda`, applies HR-9 in the participant's time zone, and sends through the director (`check_in` mode) and then the voice.

**Done when:** E-050 passes, and Lin's persona gets exactly one check-in about the advisor meeting.

### `rating`
| Field | Type | Notes |
|---|---|---|
| id | text | |
| participant_id, episode_id | text | Joins back to `director_log` |
| at | datetime | |
| helpful | int 1–5 | "How helpful was this?" |
| intrusive | int 1–5 | "Did this feel intrusive?" |
| comment | text, nullable | |
| trigger | enum | `raised` or `random` |

**When to ask:** after every turn where something was raised, plus a random 1 in 5 of the other turns. **REVIEW:** the sampling rate and the question wording, together with `study-protocol.md`.

### `consent`
| Field | Type | Notes |
|---|---|---|
| participant_id | text, PK | |
| consent_version | text | Matches the consent text version in `study-protocol.md` |
| accepted_at | datetime | |
| withdrawn_at | datetime, nullable | |

Chat is blocked until consent is accepted. Withdrawing triggers export (if the participant wants it), then deletion of their database file. Because the file is deleted, the deletion itself is recorded **outside** it, in a study registry (`data/registry.sqlite`: `participant_id`, `consent_version`, `withdrawn_at`, `data_deleted_at`). Person B owns the registry.

**Done when:** the end-to-end check in `definition-of-done.md` passes on a test participant: export, delete, confirm the file is gone and the registry row exists.

---

## Changing the schema

Every change needs a migration, a line in `CHANGELOG.md`, and an update to this doc in the same commit. If a change touches a contract type, both people must review it.
