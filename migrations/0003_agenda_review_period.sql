-- 0003: how often a persistent agenda item comes up for review (D4, Person A).
--
-- A persistent item has no end date; it is due whenever review_at has passed. When it is addressed,
-- review_at moves forward by review_every_days and the item stays open. Only persistent items carry it.
-- Not a TTL: time-bounded items still expire at expires_at, and nothing else ages out.

ALTER TABLE agenda_item ADD COLUMN review_every_days INTEGER
    CHECK (review_every_days IS NULL OR (lifecycle_mode = 'persistent' AND review_every_days BETWEEN 1 AND 90));
