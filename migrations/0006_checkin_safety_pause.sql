-- 0006 · check-ins after Phase 3 (Person B, decision 0022). See docs/schema.md, "Interaction side".
-- 1. checkin.status gains 'skipped_recent_safety': no check-in within 48 h of a SAFETY turn (REVIEW: 48 h).
--    SQLite can't change a CHECK in place, so the table is rebuilt and its rows copied.
-- 2. interaction_state.last_reflection_at: when nightly reflection last ran for this participant (the scheduler
--    runs it once per local night).
-- 3. An index for the pending check-ins the page lists (sent, not yet answered).

CREATE TABLE checkin_new (
    id               TEXT PRIMARY KEY,        -- ci_...
    participant_id   TEXT NOT NULL REFERENCES participant(id),
    agenda_id        TEXT NOT NULL,           -- an AgendaItem id from the contract (no FK: A's table)
    due_at           TEXT,                    -- from the agenda item; null = due as soon as possible
    status           TEXT NOT NULL CHECK (status IN (
                         'sent', 'skipped_quiet_hours', 'skipped_daily_limit', 'skipped_disabled',
                         'skipped_recent_safety', 'expired')),
    sent_at          TEXT,
    conversation_id  TEXT,
    user_replied_at  TEXT,
    at               TEXT NOT NULL,           -- when the scheduler made this decision
    CHECK ((status = 'sent') = (sent_at IS NOT NULL)),
    CHECK (status = 'sent' OR (conversation_id IS NULL AND user_replied_at IS NULL))
);
INSERT INTO checkin_new (id, participant_id, agenda_id, due_at, status, sent_at, conversation_id, user_replied_at, at)
    SELECT id, participant_id, agenda_id, due_at, status, sent_at, conversation_id, user_replied_at, at FROM checkin;
DROP TABLE checkin;
ALTER TABLE checkin_new RENAME TO checkin;
CREATE INDEX checkin_sent ON checkin (status, sent_at);
CREATE INDEX checkin_conversation ON checkin (conversation_id) WHERE conversation_id IS NOT NULL;

ALTER TABLE interaction_state ADD COLUMN last_reflection_at TEXT;
