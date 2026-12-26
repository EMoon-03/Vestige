-- Compares the accounts people have with the accounts HR says they should have.

WITH today AS (
    SELECT max(extracted_on) AS day FROM recon.accounts
),

-- 1. Active accounts, matched to HR. Application data is typed by hand, so ids
--    are cleaned first. Without that, " e1042" would look like nobody's account.
actual AS (
    SELECT a.*, e.employee_id AS hr_id, e.full_name, e.department, e.termination_date,
           p.department AS serves,
           coalesce(a.last_login_on, a.created_on) AS last_activity
    FROM recon.accounts a
    JOIN recon.applications p USING (application)
    LEFT JOIN recon.employees e ON e.employee_id = upper(trim(a.employee_id))
    WHERE a.status = 'active'
),

-- 2. Give every account one result. The first condition that fits wins, so
--    they go from most to least serious.
checked AS (
    SELECT actual.*, day,
           CASE
               WHEN hr_id IS NULL                    THEN 'orphan'
               WHEN termination_date <= day          THEN 'leaver'
               WHEN serves <> department             THEN 'wrong_department'
               WHEN last_activity <= day - 180       THEN 'unused'
               ELSE 'matched'
           END AS issue
    FROM actual CROSS JOIN today
),

-- 3. The other direction: what current employees need but do not have.
missing AS (
    SELECT p.application, e.*
    FROM recon.employees e
    JOIN recon.applications p ON p.department IS NULL OR p.department = e.department
    CROSS JOIN today
    WHERE e.hire_date <= day
      AND (e.termination_date IS NULL OR e.termination_date > day)
      AND NOT EXISTS (
          SELECT 1 FROM actual a
          WHERE a.hr_id = e.employee_id AND a.application = p.application
      )
)

INSERT INTO recon.results
    (issue, subject, application, username, employee_id, person, department, detail)
SELECT issue, account_id, application, username, coalesce(hr_id, employee_id), full_name,
       department,
       CASE issue
           WHEN 'orphan' THEN
               coalesce('Employee ' || employee_id || ' is not in HR', 'No employee is recorded')
           WHEN 'leaver' THEN 'Left on ' || termination_date
           WHEN 'wrong_department' THEN 'Works in ' || department || ', but this is for ' || serves
           WHEN 'unused' THEN
               CASE WHEN last_login_on IS NULL THEN 'Never used since ' ELSE 'Last used on ' END
               || last_activity
           ELSE 'Matches HR'
       END
FROM checked
UNION ALL
SELECT 'missing', employee_id || ' needs ' || application, application, NULL, employee_id,
       full_name, department,
       'Needs this account, but has no active one'
FROM missing;
