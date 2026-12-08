-- 0010 · skipped rating questions (Person B, decision 0024, amended 2026-12-07). See docs/schema.md, "rating_skip".
-- One row when the person presses Skip on a rating question, so it isn't shown again and the skip rate can be
-- measured. Kept apart from `rating` so that table stays scores only: a skip is never read as a score.
-- At most one answer per turn: a rating or a skip, never both (src/study/ratings.py checks both tables).
CREATE TABLE rating_skip (
    id               TEXT PRIMARY KEY,        -- rs_...
    participant_id   TEXT NOT NULL REFERENCES participant(id),
    episode_id       TEXT NOT NULL UNIQUE,    -- joins back to director_log.episode_id
    at               TEXT NOT NULL,
    trigger_kind     TEXT NOT NULL CHECK (trigger_kind IN ('raised', 'random'))   -- copied from director_log.rating_asked
);
