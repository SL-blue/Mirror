-- 0007 · access tokens (Person B, decision 0024). See docs/schema.md, "access_token".
-- One row per participant: the SHA-256 (hex) of the token in their personal link. The token itself is never
-- stored. It lives in the participant's own file, so deleting the file (withdrawal) deletes it too.
-- Rotating a token replaces the row; the old link stops working.

CREATE TABLE access_token (
    participant_id   TEXT PRIMARY KEY REFERENCES participant(id),
    token_sha256     TEXT NOT NULL CHECK (length(token_sha256) = 64),
    created_at       TEXT NOT NULL
);
