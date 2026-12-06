-- 0004 · interaction tables (Person B, decision 0016). See docs/schema.md, "Interaction side".
-- interaction_state, director_log, preferences, preference_change, checkin, rating, consent.
-- The study registry is NOT here: it lives outside the participant file (migrations/registry/).
--
-- Conventions (same as 0002):
-- - Timestamps are ISO-8601 UTC text from src/db.to_db_time(src.clock.now()). Never CURRENT_TIMESTAMP.
-- - Nested structures are JSON text columns, checked with json_valid().
-- - Booleans are INTEGER 0/1.
-- - No visibility column anywhere (CLAUDE.md principle 2).
-- - No foreign keys into the understanding tables (decision 0016): episode ids are plain text here,
--   and the episode may be written after the director_log row, because record_observation runs in the background.
-- - director_log stores ids, never statement text, so redacting `private` items at export happens in one place.

-- --------------------------------------------------------------------------- interaction_state
-- One row per participant. Feeds the director's "raised last turn" input and HR-7 / HR-9.
CREATE TABLE interaction_state (
    participant_id           TEXT PRIMARY KEY REFERENCES participant(id),
    -- {item_id, episode_id, turn_index}; cleared once the reaction has been labeled.
    last_raised              TEXT CHECK (last_raised IS NULL OR (
                                 json_valid(last_raised) AND json_type(last_raised) IS 'object'
                                 AND json_type(last_raised, '$.item_id') IS 'text'
                                 AND json_type(last_raised, '$.episode_id') IS 'text'
                                 AND json_type(last_raised, '$.turn_index') IS 'integer')),
    -- HR-7: user turns still blocked after the last repair, in any conversation. Set by a repair turn,
    -- counted down by each later user turn (src/interaction/hard_rules.py, next_repair_block).
    repair_block_turns_left  INTEGER NOT NULL DEFAULT 0 CHECK (repair_block_turns_left >= 0),
    last_checkin_at          TEXT,                                                                -- HR-9
    current_conversation_id  TEXT
);

-- --------------------------------------------------------------------------- director_log (append-only)
-- Exactly one row per turn, including safety and fallback turns. Evals and the study analysis read it.
CREATE TABLE director_log (
    id                       TEXT PRIMARY KEY,        -- dl_...
    participant_id           TEXT NOT NULL REFERENCES participant(id),
    episode_id               TEXT NOT NULL UNIQUE,    -- one row per turn
    turn_index               INTEGER NOT NULL CHECK (turn_index >= 0),
    at                       TEXT NOT NULL,
    safety_step0             INTEGER NOT NULL CHECK (safety_step0 IN (0, 1)),
    candidates_before        TEXT NOT NULL DEFAULT '[]'
                                 CHECK (CASE WHEN json_valid(candidates_before) THEN json_type(candidates_before) IS 'array' ELSE 0 END),
    filtered                 TEXT NOT NULL DEFAULT '[]'      -- [{id, rule}], rule in HR-3..HR-7
                                 CHECK (CASE WHEN json_valid(filtered) THEN json_type(filtered) IS 'array' ELSE 0 END),
    candidates_after         TEXT NOT NULL DEFAULT '[]'
                                 CHECK (CASE WHEN json_valid(candidates_after) THEN json_type(candidates_after) IS 'array' ELSE 0 END),
    decision                 TEXT CHECK (decision IS NULL OR (json_valid(decision) AND json_type(decision) IS 'object')),
                                 -- null only when the director never ran (a step-0 safety turn)
    validation_problems      TEXT NOT NULL DEFAULT '[]'
                                 CHECK (CASE WHEN json_valid(validation_problems) THEN json_type(validation_problems) IS 'array' ELSE 0 END),
    fallback_applied         INTEGER NOT NULL DEFAULT 0 CHECK (fallback_applied IN (0, 1)),   -- HR-8
    recall_calls             TEXT NOT NULL DEFAULT '[]'      -- [{query, returned_ids}]
                                 CHECK (CASE WHEN json_valid(recall_calls) THEN json_type(recall_calls) IS 'array' ELSE 0 END),
    director_prompt_version  TEXT,
    voice_prompt_version     TEXT,
    models                   TEXT NOT NULL DEFAULT '{}'      -- {director, voice}
                                 CHECK (CASE WHEN json_valid(models) THEN json_type(models) IS 'object' ELSE 0 END),
    latency_ms_director      INTEGER CHECK (latency_ms_director IS NULL OR latency_ms_director >= 0),
    latency_ms_voice         INTEGER CHECK (latency_ms_voice IS NULL OR latency_ms_voice >= 0),
    CHECK (decision IS NOT NULL OR safety_step0 = 1)
);
CREATE INDEX director_log_at ON director_log (at);

CREATE TRIGGER director_log_no_update BEFORE UPDATE ON director_log
BEGIN SELECT RAISE(ABORT, 'director_log is append-only'); END;
CREATE TRIGGER director_log_no_delete BEFORE DELETE ON director_log
BEGIN SELECT RAISE(ABORT, 'director_log is append-only (delete the participant file instead)'); END;

-- --------------------------------------------------------------------------- preferences
-- Only the user changes these. Every change also writes a preference_change row (src/interaction/store.py).
CREATE TABLE preferences (
    participant_id   TEXT PRIMARY KEY REFERENCES participant(id),
    interpretations  TEXT NOT NULL CHECK (interpretations IN ('none', 'light', 'normal')),   -- HR-6
    directness       TEXT NOT NULL CHECK (directness IN ('gentle', 'direct')),
    checkins         TEXT NOT NULL CHECK (checkins IN ('on', 'off')),
    updated_at       TEXT NOT NULL
);

-- --------------------------------------------------------------------------- preference_change (append-only)
CREATE TABLE preference_change (
    id              TEXT PRIMARY KEY,         -- pc_...
    participant_id  TEXT NOT NULL REFERENCES participant(id),
    field           TEXT NOT NULL CHECK (field IN ('interpretations', 'directness', 'checkins')),
    old             TEXT,                     -- null on the first setting
    new             TEXT NOT NULL,
    at              TEXT NOT NULL
);
CREATE INDEX preference_change_at ON preference_change (at);

CREATE TRIGGER preference_change_no_update BEFORE UPDATE ON preference_change
BEGIN SELECT RAISE(ABORT, 'preference_change is append-only'); END;
CREATE TRIGGER preference_change_no_delete BEFORE DELETE ON preference_change
BEGIN SELECT RAISE(ABORT, 'preference_change is append-only'); END;

-- --------------------------------------------------------------------------- checkin
-- Every scheduler decision about a due agenda item, including skips: they show HR-9 working.
CREATE TABLE checkin (
    id               TEXT PRIMARY KEY,        -- ci_...
    participant_id   TEXT NOT NULL REFERENCES participant(id),
    agenda_id        TEXT NOT NULL,           -- an AgendaItem id from the contract (no FK: A's table)
    due_at           TEXT,                    -- from the agenda item; null = due as soon as possible
    status           TEXT NOT NULL CHECK (status IN (
                         'sent', 'skipped_quiet_hours', 'skipped_daily_limit', 'skipped_disabled', 'expired')),
    sent_at          TEXT,
    conversation_id  TEXT,
    user_replied_at  TEXT,
    at               TEXT NOT NULL,           -- when the scheduler made this decision
    CHECK ((status = 'sent') = (sent_at IS NOT NULL)),
    CHECK (status = 'sent' OR (conversation_id IS NULL AND user_replied_at IS NULL))
);
CREATE INDEX checkin_sent ON checkin (status, sent_at);

-- --------------------------------------------------------------------------- rating
CREATE TABLE rating (
    id               TEXT PRIMARY KEY,        -- rt_...
    participant_id   TEXT NOT NULL REFERENCES participant(id),
    episode_id       TEXT NOT NULL,           -- joins back to director_log.episode_id
    at               TEXT NOT NULL,
    helpful          INTEGER NOT NULL CHECK (helpful BETWEEN 1 AND 5),     -- "How helpful was this?"
    intrusive        INTEGER NOT NULL CHECK (intrusive BETWEEN 1 AND 5),   -- "Did this feel intrusive?"
    comment          TEXT,
    trigger_kind     TEXT NOT NULL CHECK (trigger_kind IN ('raised', 'random'))   -- `trigger` is an SQL keyword
);
CREATE INDEX rating_episode ON rating (episode_id);

-- --------------------------------------------------------------------------- consent
CREATE TABLE consent (
    participant_id   TEXT PRIMARY KEY REFERENCES participant(id),
    consent_version  TEXT NOT NULL,
    accepted_at      TEXT NOT NULL,
    withdrawn_at     TEXT,
    CHECK (withdrawn_at IS NULL OR withdrawn_at >= accepted_at)
);
