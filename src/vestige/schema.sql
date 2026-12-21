-- Input: two extracts that should agree, and which department each application serves.

CREATE SCHEMA IF NOT EXISTS recon;

-- From HR. This is the source of truth about people.
CREATE TABLE IF NOT EXISTS recon.employees (
    employee_id       text PRIMARY KEY,
    full_name         text NOT NULL,
    department        text NOT NULL,
    hire_date         date NOT NULL,
    termination_date  date                -- can be in the future
);

CREATE TABLE IF NOT EXISTS recon.applications (
    application  text PRIMARY KEY,
    department   text                     -- empty = everyone needs it
);

-- From the applications. employee_id is not a foreign key on purpose:
-- accounts that match nobody are what we are looking for.
CREATE TABLE IF NOT EXISTS recon.accounts (
    account_id     text PRIMARY KEY,
    application    text NOT NULL REFERENCES recon.applications,
    username       text NOT NULL,
    employee_id    text,
    status         text NOT NULL CHECK (status IN ('active', 'disabled')),
    created_on     date NOT NULL,
    last_login_on  date,                  -- empty = never used
    extracted_on   date NOT NULL          -- "today" for this data
);

-- Output: one row per active account, plus one per missing account.
CREATE TABLE IF NOT EXISTS recon.results (
    result_id    integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    issue        text NOT NULL,           -- 'matched', or a key of ISSUES in reconcile.py
    application  text NOT NULL,
    username     text,
    employee_id  text,
    person       text,
    department   text,
    detail       text NOT NULL
);
