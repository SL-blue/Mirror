# Data model

The full storage schema: every table in a participant's SQLite file. The contract (`src/contract.py`) shows only what crosses between the halves; this doc covers what each half stores.

**Status:** skeleton. Sections marked **TODO (A)** or **TODO (B)** are for that person to finish. Due: **day 1**, before the first migrations, then kept current.

Conventions for every table: `id` is a text id with a prefix (`h_`, `f_`, `ep_`…); timestamps come from the simulated clock; nested structures are JSON columns.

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
| confidence | int 1–5 + text basis | in | See `confidence-and-sensitivity.md`. |
| stability | text | **TODO (A):** in or out? | How likely this is to change about the user. |
| sensitivity | JSON `{description, types[], trajectory}`, nullable | in | |
| private | bool | in | |
| supporting_evidence | list of episode ids | in | |
| complicating_evidence | list of episode ids | in | |
| status | enum: actively_held, tentatively_held, retracted, superseded | in | **TODO (A):** how status relates to confidence. Is `tentatively_held` just confidence ≤ 2? If so, by the two-concepts rule, keep only one of them. |
| superseded_by | text, nullable | in | |
| related_threads | list | out | Layer 3 is deferred. |
| schema_version | int | in | |

### `revision`: append-only
**TODO (A):** fields. Suggested: `item_id`, `at`, `field`, `old`, `new` (a delta, not a snapshot), `trigger` (an episode id or a reaction id), `note`.

### `reaction`: written by `record_response`
**TODO (A):** fields. It must include `hypothesis_id`, `episode_id` (the turn where it was raised), `kind`, `user_words`, `labeled_by` and `at`. This table is where `times_raised` in the contract comes from.

### `agenda_item`
Matches `AgendaItem` in the contract, plus **TODO (A):** `status` (open, done, expired), and what marks an item done (the director's `agenda_addressed`, reported back how?).

> **Open question for both of you:** `agenda_addressed` is decided on the interaction side, but agenda items are stored on the understanding side. Either add a contract function such as `mark_agenda_done(participant_id, agenda_id)`, or pass it inside `Episode`. Decide before freezing the contract.

---

## Interaction side: Person B

### `preferences`
**TODO (B):** the 2–3 settings and their values. One of them must be "interpretations: none / light / normal", because HR-6 depends on it. Who can change them: the user only.

### `director_log`: one row per turn
**TODO (B):** fields. It must include the full DirectorDecision JSON, the candidates **after** filtering, the ids each hard rule filtered out and which rule removed them, the prompt versions, the model used and the latency. Both the evals and the study rely on this table.

### `interaction_state`
**TODO (B):** small per-participant state that the hard rules need, e.g. `repair_cooldown_until_turn` (HR-7) and `last_checkin_at` (HR-9).

### `checkin`
**TODO (B):** fields: agenda id, scheduled_at, sent_at, whether the user replied.

### `rating`: in-the-moment ratings
**TODO (B):** fields: episode id, scale, value, optional comment, at.

### `consent`
**TODO (B):** consent version, accepted_at, withdrawn_at. See `study-protocol.md`.

---

## Changing the schema

Every change needs a migration, a line in `CHANGELOG.md`, and an update to this doc in the same commit. If a change touches a contract type, both people must review it.
