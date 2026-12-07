-- 0005 · conversation_turn (Person B, decision 0016). See docs/schema.md, "Interaction side".
-- The interaction side's own record of each conversation: one row per turn, written by handle_turn together with
-- that turn's director_log row. The director and the voice read the recent turns from here, and the next
-- turn_index comes from here. Episodes (A's table) hold the same text, but B never reads A's tables, and
-- the episode is stored in the background, so it may not exist yet when the next turn starts.
-- Same file, same deletion: deleting the participant file removes both copies.

CREATE TABLE conversation_turn (
    id               TEXT PRIMARY KEY,                 -- ct_...
    participant_id   TEXT NOT NULL REFERENCES participant(id),
    conversation_id  TEXT NOT NULL,
    turn_index       INTEGER NOT NULL CHECK (turn_index >= 0),    -- 0-based, per conversation
    episode_id       TEXT NOT NULL UNIQUE,             -- the Episode sent to record_observation (no FK: A's table)
    user_text        TEXT,                             -- null only for a turn Mirror started (a check-in opener)
    assistant_text   TEXT NOT NULL,
    response_mode    TEXT NOT NULL CHECK (response_mode IN (
                         'listen', 'reflect', 'ask', 'offer_hypothesis', 'suggest_action', 'practical_help',
                         'repair', 'check_in', 'safety')),
    initiated_by     TEXT NOT NULL CHECK (initiated_by IN ('user', 'mirror')),
    at               TEXT NOT NULL,
    UNIQUE (conversation_id, turn_index),
    CHECK (user_text IS NOT NULL OR initiated_by = 'mirror')
);
CREATE INDEX conversation_turn_conv ON conversation_turn (conversation_id, turn_index);

CREATE TRIGGER conversation_turn_no_update BEFORE UPDATE ON conversation_turn
BEGIN SELECT RAISE(ABORT, 'conversation_turn is append-only'); END;
CREATE TRIGGER conversation_turn_no_delete BEFORE DELETE ON conversation_turn
BEGIN SELECT RAISE(ABORT, 'conversation_turn is append-only (delete the participant file instead)'); END;
