-- Results and decisions. `vestige load` never touches this schema.
--
-- Rows copy what they need from iam instead of using foreign keys, because
-- iam is replaced on every load and its ids are reused. Old reviews therefore
-- stay readable.

CREATE SCHEMA IF NOT EXISTS review;

-- One analysis of one snapshot. The newest run is the current review.
CREATE TABLE IF NOT EXISTS review.runs (
    run_id       integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at   timestamptz NOT NULL DEFAULT now(),
    as_of        date NOT NULL,
    fingerprint  text NOT NULL,          -- identifies the exact data analyzed
    policies     jsonb NOT NULL          -- every rule, threshold and weight used
);

CREATE TABLE IF NOT EXISTS review.items (
    run_id              integer NOT NULL REFERENCES review.runs,
    object_type         text NOT NULL CHECK (object_type IN ('account', 'assignment')),
    object_id           text NOT NULL,
    position            integer NOT NULL,       -- 1 is the riskiest
    score               numeric(4, 1) NOT NULL CHECK (score BETWEEN 0 AND 100),
    rule_points         numeric(4, 1) NOT NULL,
    peer_points         numeric(4, 1) NOT NULL,
    anomaly_points      numeric(4, 1) NOT NULL,
    sensitivity_points  numeric(4, 1) NOT NULL,
    person              text NOT NULL,
    department          text,
    application         text NOT NULL,
    access              text NOT NULL,
    reviewer_id         text NOT NULL,          -- an employee id, or "SECURITY"
    reviewer            text NOT NULL,
    PRIMARY KEY (run_id, object_type, object_id),
    UNIQUE (run_id, position)
);

-- Why an item was flagged. An item has one row per rule or model that matched.
CREATE TABLE IF NOT EXISTS review.findings (
    run_id       integer NOT NULL,
    object_type  text NOT NULL,
    object_id    text NOT NULL,
    position     integer NOT NULL,       -- 1 is the strongest reason
    detector     text NOT NULL CHECK (detector IN ('rules', 'peers', 'anomaly')),
    code         text NOT NULL,
    strength     double precision NOT NULL CHECK (strength BETWEEN 0 AND 1),
    reason       text NOT NULL,
    PRIMARY KEY (run_id, object_type, object_id, position),
    FOREIGN KEY (run_id, object_type, object_id) REFERENCES review.items
);

-- The audit log. Changing a decision adds a row; the latest one counts.
CREATE TABLE IF NOT EXISTS review.decisions (
    decision_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id       integer NOT NULL,
    object_type  text NOT NULL,
    object_id    text NOT NULL,
    decision     text NOT NULL CHECK (decision IN ('approve', 'revoke')),
    decided_by   text NOT NULL,
    comment      text,
    decided_at   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (run_id, object_type, object_id) REFERENCES review.items
);
CREATE INDEX IF NOT EXISTS decisions_item_idx
    ON review.decisions (run_id, object_type, object_id, decision_id DESC);

CREATE OR REPLACE FUNCTION review.reject_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'review.decisions is append-only';
END $$;

CREATE OR REPLACE TRIGGER decisions_append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON review.decisions
    FOR EACH STATEMENT EXECUTE FUNCTION review.reject_change();

-- The current review: items of the newest run with their latest decision, and
-- their risk level by the limits that run used.
CREATE OR REPLACE VIEW review.queue AS
SELECT i.*, coalesce(d.decision, 'pending') AS status,
       CASE
           WHEN i.score >= (r.policies #>> '{scoring,levels,high}')::numeric THEN 'high'
           WHEN i.score >= (r.policies #>> '{scoring,levels,medium}')::numeric THEN 'medium'
           ELSE 'low'
       END AS level
FROM review.items i
JOIN review.runs r USING (run_id)
LEFT JOIN LATERAL (
    SELECT decision FROM review.decisions d
    WHERE (d.run_id, d.object_type, d.object_id) = (i.run_id, i.object_type, i.object_id)
    ORDER BY decision_id DESC LIMIT 1
) d ON true
WHERE i.run_id = (SELECT max(run_id) FROM review.runs);
