-- 0001 · shared participant table (Person A, decision 0016). See docs/schema.md.
-- One SQLite file per participant, so this table holds exactly one row.
-- Timestamps are ISO-8601 text written by src/clock.py; never use CURRENT_TIMESTAMP.

CREATE TABLE participant (
    id          TEXT PRIMARY KEY,
    timezone    TEXT NOT NULL,          -- IANA zone name, e.g. "America/New_York" (HR-9)
    created_at  TEXT NOT NULL,
    study_arm   TEXT                    -- REVIEW: only if the study compares conditions
);

-- Exactly one participant per file.
CREATE TRIGGER participant_single_row
BEFORE INSERT ON participant
WHEN (SELECT COUNT(*) FROM participant) >= 1
BEGIN
    SELECT RAISE(ABORT, 'a participant file holds exactly one participant');
END;
