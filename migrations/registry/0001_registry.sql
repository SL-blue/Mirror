-- registry 0001 · the study registry (Person B). See docs/schema.md, "consent".
-- Lives in data/registry.sqlite, OUTSIDE every participant file, because withdrawing deletes that file
-- and the deletion itself must still be on record. Applied by src/study/registry.py, not by the
-- participant migration runner (this folder is not scanned by db.open_participant_db).
-- Holds no study content: only who consented to which version, and when they withdrew and were deleted.

CREATE TABLE registry (
    participant_id   TEXT PRIMARY KEY CHECK (participant_id GLOB 'p_*'),
    consent_version  TEXT NOT NULL,
    consented_at     TEXT NOT NULL,
    withdrawn_at     TEXT,
    data_deleted_at  TEXT,
    CHECK (withdrawn_at IS NULL OR withdrawn_at >= consented_at),
    CHECK (data_deleted_at IS NULL OR withdrawn_at IS NOT NULL)
);

CREATE TRIGGER registry_no_delete BEFORE DELETE ON registry
BEGIN SELECT RAISE(ABORT, 'the registry keeps every row: it is the record that a deletion happened'); END;
