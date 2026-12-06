-- 0002 · understanding tables (Person A, decision 0016). See docs/schema.md.
-- episode, shared_fact, hypothesis, revision, reaction, agenda_item.
--
-- Conventions:
-- - ids are prefixed text (ep_, f_, h_, rev_, rx_, ag_).
-- - Timestamps are ISO-8601 text from src/clock.py. Never CURRENT_TIMESTAMP.
-- - Nested structures are JSON text columns, checked with json_valid().
-- - Booleans are INTEGER 0/1.
-- - No table has a visibility column (CLAUDE.md principle 2: visibility is computed).
-- - Only episode carries participant_id: one file per participant makes it redundant elsewhere.

-- --------------------------------------------------------------------------- episode
-- Matches Episode in src/contract.py. Stored as received, never edited or deleted.
CREATE TABLE episode (
    id                 TEXT PRIMARY KEY,
    participant_id     TEXT NOT NULL REFERENCES participant(id),
    conversation_id    TEXT NOT NULL,
    turn_index         INTEGER NOT NULL CHECK (turn_index >= 0),
    user_text          TEXT NOT NULL,
    assistant_text     TEXT NOT NULL,
    response_mode      TEXT NOT NULL CHECK (response_mode IN (
                           'listen', 'reflect', 'ask', 'offer_hypothesis', 'suggest_action',
                           'practical_help', 'repair', 'check_in', 'safety')),
    surfaced_item_ids  TEXT NOT NULL DEFAULT '[]'
                           CHECK (CASE WHEN json_valid(surfaced_item_ids) THEN json_type(surfaced_item_ids) IS 'array' ELSE 0 END),
    initiated_by       TEXT NOT NULL DEFAULT 'user' CHECK (initiated_by IN ('user', 'mirror')),
    at                 TEXT NOT NULL,
    UNIQUE (conversation_id, turn_index)
);
CREATE INDEX episode_conversation ON episode (conversation_id, turn_index);
CREATE INDEX episode_at ON episode (at);

CREATE TRIGGER episode_no_update BEFORE UPDATE ON episode
BEGIN SELECT RAISE(ABORT, 'episode is never edited'); END;
CREATE TRIGGER episode_no_delete BEFORE DELETE ON episode
BEGIN SELECT RAISE(ABORT, 'episode is never deleted (delete the participant file instead)'); END;

-- --------------------------------------------------------------------------- shared_fact
-- Matches SharedFact in src/contract.py, plus superseded_by. Plain facts, no interpretation.
CREATE TABLE shared_fact (
    id                 TEXT PRIMARY KEY,
    subject            TEXT NOT NULL,          -- e.g. "Mei (sister)"
    fact               TEXT NOT NULL,          -- e.g. "Starting a new job in January"
    source_episode_id  TEXT NOT NULL REFERENCES episode(id),
    mentioned_at       TEXT NOT NULL,
    private            INTEGER NOT NULL DEFAULT 0 CHECK (private IN (0, 1)),
    superseded_by      TEXT REFERENCES shared_fact(id),   -- the newer fact; the old one stays
    CHECK (superseded_by IS NULL OR superseded_by <> id)
);
CREATE INDEX shared_fact_subject ON shared_fact (subject);

-- --------------------------------------------------------------------------- hypothesis (Layer 2)
-- Status is lifecycle only; confidence is strength (decision 0015).
CREATE TABLE hypothesis (
    id                     TEXT PRIMARY KEY,
    created_at             TEXT NOT NULL,
    last_revised_at        TEXT NOT NULL,
    type                   TEXT NOT NULL,      -- epistemological; free text until the list is fixed
    category               TEXT NOT NULL,      -- organizational; free text until the list is fixed
    content                TEXT NOT NULL,      -- `statement` in the contract
    confidence             INTEGER CHECK (confidence BETWEEN 1 AND 5),
    basis                  TEXT,
    -- CASE + IS: a missing JSON key gives NULL, and a NULL CHECK would pass, so these must fail explicitly.
    sensitivity            TEXT CHECK (
                               sensitivity IS NULL OR CASE WHEN json_valid(sensitivity) THEN
                                   json_type(sensitivity, '$.description') IS 'text'
                                   AND json_type(sensitivity, '$.types') IS 'array'
                                   AND COALESCE(json_array_length(sensitivity, '$.types'), 0) >= 1
                                   AND COALESCE(json_extract(sensitivity, '$.trajectory'), '')
                                       IN ('easing', 'stable', 'intensifying', 'unclear')
                               ELSE 0 END),
    private                INTEGER NOT NULL DEFAULT 0 CHECK (private IN (0, 1)),
    supporting_evidence    TEXT NOT NULL DEFAULT '[]'
                               CHECK (CASE WHEN json_valid(supporting_evidence) THEN json_type(supporting_evidence) IS 'array' ELSE 0 END),
    complicating_evidence  TEXT NOT NULL DEFAULT '[]'
                               CHECK (CASE WHEN json_valid(complicating_evidence) THEN json_type(complicating_evidence) IS 'array' ELSE 0 END),
    status                 TEXT NOT NULL DEFAULT 'proposed'
                               CHECK (status IN ('proposed', 'active', 'superseded', 'retracted')),
    superseded_by          TEXT REFERENCES hypothesis(id),
    schema_version         INTEGER NOT NULL DEFAULT 1,

    -- proposed: generated, not yet evaluated, so no confidence yet.
    CHECK (status <> 'proposed' OR confidence IS NULL),
    -- active: evaluated and believed, so confidence and a basis are both required.
    CHECK (status <> 'active' OR (confidence IS NOT NULL AND basis IS NOT NULL AND trim(basis) <> '')),
    -- superseded/retracted: the basis says why.
    CHECK (status NOT IN ('superseded', 'retracted') OR (basis IS NOT NULL AND trim(basis) <> '')),
    -- superseded_by is set exactly when status = superseded.
    CHECK ((status = 'superseded') = (superseded_by IS NOT NULL)),
    CHECK (superseded_by IS NULL OR superseded_by <> id)
);
CREATE INDEX hypothesis_status ON hypothesis (status);

-- Hypotheses are revised, never deleted (principle 5). Deletion = deleting the participant file.
CREATE TRIGGER hypothesis_no_delete BEFORE DELETE ON hypothesis
BEGIN SELECT RAISE(ABORT, 'hypothesis is never deleted; lower confidence or change status instead'); END;

-- --------------------------------------------------------------------------- revision (append-only)
-- One row per changed field (a delta, not a snapshot). Every status transition writes one.
CREATE TABLE revision (
    id            TEXT PRIMARY KEY,
    item_id       TEXT NOT NULL REFERENCES hypothesis(id),
    at            TEXT NOT NULL,
    field         TEXT NOT NULL,       -- e.g. 'confidence', 'status', 'basis', or 'created'
    old           TEXT CHECK (old IS NULL OR json_valid(old)),   -- JSON-encoded old value
    new           TEXT CHECK (new IS NULL OR json_valid(new)),   -- JSON-encoded new value
    trigger_kind  TEXT NOT NULL CHECK (trigger_kind IN ('episode', 'reaction', 'evaluation', 'reflection')),
    trigger_id    TEXT,                -- episode id or reaction id; null for evaluation/reflection runs
    note          TEXT,
    CHECK (trigger_kind NOT IN ('episode', 'reaction') OR trigger_id IS NOT NULL)
);
CREATE INDEX revision_item ON revision (item_id, at);

CREATE TRIGGER revision_no_update BEFORE UPDATE ON revision
BEGIN SELECT RAISE(ABORT, 'revision is append-only'); END;
CREATE TRIGGER revision_no_delete BEFORE DELETE ON revision
BEGIN SELECT RAISE(ABORT, 'revision is append-only'); END;

-- --------------------------------------------------------------------------- reaction (append-only)
-- Written by record_response(). Evidence, not a verdict. Feeds times_raised in the contract,
-- together with episode.surfaced_item_ids (a raise with no reaction yet has no row here).
CREATE TABLE reaction (
    id               TEXT PRIMARY KEY,
    hypothesis_id    TEXT NOT NULL REFERENCES hypothesis(id),
    -- The turn where the item was raised. Null when the user flagged it from the beliefs view
    -- without it being raised in chat (labeled_by = 'user').
    episode_id       TEXT REFERENCES episode(id),
    conversation_id  TEXT NOT NULL,
    kind             TEXT NOT NULL CHECK (kind IN (
                         'accepted', 'partly', 'rejected', 'deflected', 'ignored', 'unclear')),
    user_words       TEXT NOT NULL,    -- verbatim; this is the evidence
    labeled_by       TEXT NOT NULL DEFAULT 'llm' CHECK (labeled_by IN ('llm', 'user')),
    at               TEXT NOT NULL,
    CHECK (labeled_by = 'user' OR episode_id IS NOT NULL)
);
CREATE INDEX reaction_hypothesis ON reaction (hypothesis_id, at);

CREATE TRIGGER reaction_no_update BEFORE UPDATE ON reaction
BEGIN SELECT RAISE(ABORT, 'reaction is append-only'); END;
CREATE TRIGGER reaction_no_delete BEFORE DELETE ON reaction
BEGIN SELECT RAISE(ABORT, 'reaction is append-only'); END;

-- --------------------------------------------------------------------------- agenda_item
-- Matches AgendaItem in src/contract.py, plus status and closed_at.
-- No generic TTL: time-bounded items expire, persistent items get reviewed.
CREATE TABLE agenda_item (
    id               TEXT PRIMARY KEY,
    description      TEXT NOT NULL,
    lifecycle_mode   TEXT NOT NULL CHECK (lifecycle_mode IN (
                         'time-bounded', 'opportunity-bounded', 'persistent', 'recurrent')),
    due_at           TEXT,
    expires_at       TEXT,
    review_at        TEXT,
    linked_item_ids  TEXT NOT NULL DEFAULT '[]'
                         CHECK (CASE WHEN json_valid(linked_item_ids) THEN json_type(linked_item_ids) IS 'array' ELSE 0 END),
    created_at       TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done', 'expired')),
    closed_at        TEXT,

    CHECK (lifecycle_mode <> 'time-bounded' OR expires_at IS NOT NULL),
    CHECK (expires_at IS NULL OR lifecycle_mode = 'time-bounded'),
    CHECK (lifecycle_mode <> 'persistent' OR review_at IS NOT NULL),
    CHECK (review_at IS NULL OR lifecycle_mode = 'persistent'),
    CHECK ((status = 'open') = (closed_at IS NULL))
);
CREATE INDEX agenda_item_open_due ON agenda_item (status, due_at);
