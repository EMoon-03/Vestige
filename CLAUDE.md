# Vestige

Risk-ranked access reviews for identity security, built on synthetic data.
See README.md for the architecture, detection approach and roadmap.

## Commands

Run from the repository root. These call the venv directly, so they work in any shell.

```bash
.venv/bin/python -m pytest -q          # tests
.venv/bin/ruff check .                 # lint
.venv/bin/ruff format .                # format
.venv/bin/vestige generate             # rewrites data/sample (gitignored)
.venv/bin/vestige analyze              # needs VESTIGE_DSN; see the README for all steps
```

Before calling a change done, run the tests, `ruff check .` and `ruff format --check .`.

Database tests are skipped unless `VESTIGE_TEST_DSN` is set. If a change touches
`schema.sql`, `tables.py`, `loader.py` or SQL and they were skipped, say so.

## Evaluation integrity

Breaking one of these makes the results meaningless, often without failing a test.

- **Never read labels in detection code.** Rules, features and models read only the `iam`
  schema. Only the generator, loader, `evaluation.py` and tests may touch `truth` (or `data/*/truth`).
- **Never tune on held-out types.** `grant_burst` and `usage_spike` are scored once, at the
  end. Do not write rules, features or thresholds aimed at them, or report their scores early.
- **Legitimate exceptions are not anomalies.** Flagging `project_loan`, `approved_sod` or
  `seasonal_access` counts as a false positive. Do not special-case them using labels or
  knowledge of how the generator creates them.
- **Measure time from `iam.snapshot.as_of`,** never from today's date.
- **Tune on seeds 1 to 5 only.** Seeds 101 to 105 are for the final test (#28).
- **Do not weaken a test or change injection rates to improve a score.**

## Generator

- The same arguments must always give the same data. Use `self.rng`, never the global
  `random` module or the clock, and do not let set iteration order affect output.
- Adding, removing or reordering `self.rng` calls changes the data for every seed. Mention it
  when a change does this, because earlier results are no longer comparable.
- Every row that meets a rule's definition must be labeled as an anomaly or an exception.
- Nothing in `iam` may reveal a label, including ids and row order.

## Database

- `vestige load` and the database tests **replace everything** in the target database's `iam`
  and `truth` schemas. Check the DSN first, and use only a scratch database for
  `VESTIGE_TEST_DSN`.
- `vestige load` must never touch `review`, and `review` must not reference `iam`: ids are
  reused by every load. `review.decisions` is append-only.
- `tables.py` and `db/schema.sql` describe the same columns. Change them together, and keep
  `tables.py` ordered so that a table comes after the tables it references.
- `iam.accounts.employee_ref` has no foreign key on purpose: unmatched references are what
  reconciliation has to find.

## Conventions

- Support Python 3.11+, even though the local venv may be newer.
- The base package has no runtime dependencies. Put new ones in an optional extra in
  `pyproject.toml`, and ask before adding one.
- Keep policy in versioned TOML (`policies/`, `generator/catalog.toml`), not in Python code.
- New data sources implement the `Connector` protocol in `connectors.py`.
- Detectors return `Signal`s. Add one in `pipeline.py` and give it points in `scoring.toml`.
- Every flag needs a plain-language reason that a reviewer can act on.
- Use synthetic data only. Never add real employee, account or company data.

## Ownership

Two people work on this repository. The README's Team section lists who owns what.

- Edward: data pipeline, features, models, scoring, API.
- Dhruv: anomaly definitions, rule logic, risk policy, review workflow, validation.
- Shared: schema, evaluation, dashboard, documentation.

Point out when a change alters something the other person owns, such as `policies/sod.toml`
or an anomaly definition, so they can agree on it first.
