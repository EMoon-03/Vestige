-- Compares this report with the ones before it, and keeps when each problem was
-- first seen and when it was gone. Every file has the same extraction date, which
-- counts as today.

-- 1. Undo what an earlier run for the same day wrote, so that running again with a
--    corrected file gives the same history as getting it right the first time.
DELETE FROM recon.history WHERE first_seen = (SELECT max(extracted_on) FROM recon.accounts);

UPDATE recon.history SET closed_on = NULL
WHERE closed_on = (SELECT max(extracted_on) FROM recon.accounts);

-- 2. Problems that were open and are no longer in the report are closed today.
UPDATE recon.history h SET closed_on = (SELECT max(extracted_on) FROM recon.accounts)
WHERE h.closed_on IS NULL
  AND NOT EXISTS (
      SELECT 1 FROM recon.results r WHERE r.issue = h.issue AND r.subject = h.subject
  );

-- 3. Problems in the report that were not open are new today. One that comes back
--    after it was closed gets a second row.
INSERT INTO recon.history (issue, subject, first_seen)
SELECT r.issue, r.subject, (SELECT max(extracted_on) FROM recon.accounts)
FROM recon.results r
WHERE r.issue <> 'matched'
  AND NOT EXISTS (
      SELECT 1 FROM recon.history h
      WHERE h.issue = r.issue AND h.subject = r.subject AND h.closed_on IS NULL
  );
