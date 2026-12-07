-- 0009 · fail-closed turns marked on their own (Person B, decision 0024). See docs/schema.md, "director_log".
-- director_log.safety_check_failed: 1 when the step-0 safety check itself failed (API error or unreadable answer)
-- and the turn became SAFETY only because Mirror fails closed. Such a turn is not a crisis signal: it doesn't start
-- the 48-hour check-in pause, and `dev safety-turns` lists it apart from real safety turns.
-- No backfill: director_log refuses UPDATE, and no study data exists before this migration (the trial hasn't started).
ALTER TABLE director_log ADD COLUMN safety_check_failed INTEGER NOT NULL DEFAULT 0
    CHECK (safety_check_failed IN (0, 1) AND (safety_check_failed = 0 OR safety_step0 = 1));
