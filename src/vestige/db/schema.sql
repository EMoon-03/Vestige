-- Vestige database schema (PostgreSQL 14+).
--
-- iam   : what a real deployment would see. Rules and models read only this.
-- truth : labels written by the synthetic generator. Evaluation reads this;
--         features, rules and models must not.

CREATE SCHEMA IF NOT EXISTS iam;
CREATE SCHEMA IF NOT EXISTS truth;

-- The date the extract was taken. "Unused for 180 days" is measured from here,
-- not from today, so results do not change as the data ages.
CREATE TABLE IF NOT EXISTS iam.snapshot (
    only_row  boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    as_of     date    NOT NULL
);

CREATE TABLE IF NOT EXISTS iam.employees (
    employee_id       text PRIMARY KEY,
    full_name         text NOT NULL,
    email             text NOT NULL UNIQUE,
    department        text NOT NULL,
    team              text NOT NULL,
    title             text NOT NULL,
    manager_id        text REFERENCES iam.employees DEFERRABLE INITIALLY DEFERRED,
    status            text NOT NULL CHECK (status IN ('active', 'terminated')),
    hire_date         date NOT NULL,
    termination_date  date,
    CHECK ((status = 'terminated') = (termination_date IS NOT NULL)),
    CHECK (termination_date IS NULL OR termination_date >= hire_date)
);

CREATE TABLE IF NOT EXISTS iam.lifecycle_events (
    event_id         text PRIMARY KEY,
    employee_id      text NOT NULL REFERENCES iam.employees,
    event_type       text NOT NULL CHECK (event_type IN ('joiner', 'mover', 'leaver')),
    event_date       date NOT NULL,
    from_department  text,
    from_title       text,
    to_department    text,
    to_title         text
);

CREATE TABLE IF NOT EXISTS iam.applications (
    application_id  text PRIMARY KEY,
    name            text NOT NULL,
    criticality     text NOT NULL CHECK (criticality IN ('low', 'medium', 'high', 'critical'))
);

CREATE TABLE IF NOT EXISTS iam.entitlements (
    entitlement_id  text PRIMARY KEY,           -- "ERP:payment_approve"
    application_id  text NOT NULL REFERENCES iam.applications,
    name            text NOT NULL,
    privileged      boolean NOT NULL
);

-- employee_ref is what the application claims, copied as is. It has no foreign
-- key on purpose: references that match nobody in HR are what reconciliation
-- has to find.
CREATE TABLE IF NOT EXISTS iam.accounts (
    account_id      text PRIMARY KEY,
    application_id  text NOT NULL REFERENCES iam.applications,
    username        text NOT NULL,
    employee_ref    text,
    account_type    text NOT NULL CHECK (account_type IN ('human', 'service')),
    status          text NOT NULL CHECK (status IN ('active', 'disabled')),
    created_on      date NOT NULL,
    UNIQUE (application_id, username)
);

CREATE TABLE IF NOT EXISTS iam.assignments (
    assignment_id   text PRIMARY KEY,
    account_id      text NOT NULL REFERENCES iam.accounts,
    entitlement_id  text NOT NULL REFERENCES iam.entitlements,
    granted_on      date NOT NULL,
    last_used_on    date,                       -- NULL = never used
    uses_90d        integer NOT NULL CHECK (uses_90d >= 0),
    UNIQUE (account_id, entitlement_id),
    CHECK (last_used_on IS NULL OR last_used_on >= granted_on)
);

CREATE INDEX IF NOT EXISTS accounts_employee_ref_idx ON iam.accounts (employee_ref);
CREATE INDEX IF NOT EXISTS assignments_entitlement_idx ON iam.assignments (entitlement_id);
CREATE INDEX IF NOT EXISTS lifecycle_employee_idx ON iam.lifecycle_events (employee_id, event_date);

-- One case is one injected problem. It can label several rows, so score
-- detection by case as well as by row.
CREATE TABLE IF NOT EXISTS truth.anomalies (
    case_id       text NOT NULL,
    anomaly_type  text NOT NULL,
    object_type   text NOT NULL CHECK (object_type IN ('account', 'assignment')),
    object_id     text NOT NULL,
    held_out      boolean NOT NULL,
    PRIMARY KEY (case_id, object_type, object_id)
);

-- Access that looks wrong but is fine. Flagging it is a false positive.
CREATE TABLE IF NOT EXISTS truth.exceptions (
    case_id         text NOT NULL,
    exception_type  text NOT NULL,
    object_type     text NOT NULL CHECK (object_type IN ('account', 'assignment')),
    object_id       text NOT NULL,
    reason          text NOT NULL,
    PRIMARY KEY (case_id, object_type, object_id)
);
