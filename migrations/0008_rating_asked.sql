-- 0008 · in-the-moment ratings (Person B, decision 0024). See docs/schema.md, "rating".
-- director_log.rating_asked: whether this turn asked the person for a rating, and why: 'raised' (Mirror raised a
-- belief this turn, including a check-in opener) or 'random' (the 1 in 5 sample of other turns); null = not asked
-- (and never in a SAFETY turn). Together with `rating` this gives the response rate, not only the answers.
ALTER TABLE director_log ADD COLUMN rating_asked TEXT CHECK (rating_asked IS NULL OR rating_asked IN ('raised', 'random'));
