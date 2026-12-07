-- registry 0002 · when the participant's readable copy was made (Person B, decision 0025).
-- The copy lives outside the participant's file (data/exports/), so the registry records that it exists; it is
-- deleted with everything else by the retention date in the consent text.
ALTER TABLE registry ADD COLUMN export_made_at TEXT;
