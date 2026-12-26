# Vestige

Compares application accounts with HR records and reports what does not match. It is a
portfolio project: **keep it small enough to explain in an interview.** See README.md.

## Keep it simple

- Four steps: mock data, load, reconcile, report. Ask before adding a fifth, a new
  dependency, a service or a model.
- The matching logic stays in `reconcile.sql`, as one readable query. `track.sql` only compares
  its results with earlier runs.
- `demo/` runs the SQL files as they are, on made-up data. Never copy the matching logic into
  JavaScript.
- Prefer deleting code to adding options.

## Commands

```bash
VESTIGE_TEST_DSN=postgresql:///vestige_test .venv/bin/python -m pytest -q
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

Database tests are skipped without `VESTIGE_TEST_DSN`. Use only a scratch database: they
replace its `recon` schema, and `vestige run` does the same to `VESTIGE_DSN`.

## Rules

- Synthetic data only. Never add real employee, account or company data.
- The same seed must always give the same files. Use the local `rng`, never the clock.
- A new kind of issue needs a condition in `reconcile.sql`, an entry in `ISSUES`, planted
  cases in `mock_data.py`, and a row in the hand-checked test.
- Running twice for the same day must leave the same history as running once.
- Measure time from `extracted_on`, never from today's date.
- Dhruv owns issue definitions and severities. Point out changes to them.
