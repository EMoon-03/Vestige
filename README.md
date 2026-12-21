# Vestige

**Intelligent access review for identity security.** Vestige analyzes who has access to what, flags the access that looks wrong, and ranks it so reviewers spend their time on the riskiest accounts first.

> **Status:** Early development. Two-person project. All current data is synthetic.

![The review dashboard: a ranked queue, with one item open and its reasons](docs/images/dashboard-item.png)

---

## The problem

Large organizations periodically re-certify access: every manager confirms that each person on their team still needs every permission they hold. At scale this means millions of user-to-entitlement records, and reviewers tend to bulk-approve because nothing tells them which rows deserve attention.

The risky records are a small fraction of the total, and they follow recognizable patterns:

| Pattern | Example |
| --- | --- |
| Orphan accounts | An active account with no matching employee record |
| Leftover access after a transfer | Someone moves from accounting to marketing and keeps the finance database |
| Privilege creep | Permissions accumulate over years and are never removed |
| Dormant access | An entitlement unused for 180+ days |
| Separation-of-duties conflicts | One person can both create and approve a payment |
| Peer outliers | Access that nobody else in the same role or team has |

Vestige finds these automatically and explains each flag in plain language.

## What it does

- **Reconciles** HR records against system accounts to surface orphaned and mismatched accounts.
- **Builds peer groups** by clustering users with similar roles and access, then flags entitlements that are unusual for the group.
- **Scores risk** per user-entitlement pair by combining rule-based checks with anomaly detection.
- **Explains every flag** with the specific reasons behind the score, so a reviewer can act on it and an auditor can trace it.
- **Prioritizes the review queue** so the highest-risk items come first.
- **Tracks campaigns** with a dashboard for completion rate, open risks, and remediation status.

## Architecture

```mermaid
flowchart LR
    A[Synthetic data generator] --> B[(PostgreSQL)]
    B --> C[Reconciliation]
    B --> D[Feature engineering]
    C --> E[Rule engine]
    D --> F[Peer-group clustering]
    D --> G[Anomaly detection]
    E --> H[Risk scoring + explanations]
    F --> H
    G --> H
    H --> I[API]
    I --> J[Review dashboard]
```

## Quick start

Requires Python 3.11+. The database steps also need PostgreSQL 14+.

```bash
python -m venv .venv
. .venv/bin/activate                 # fish: source .venv/bin/activate.fish
pip install -e ".[dev]"
createdb vestige

export VESTIGE_DSN=postgresql:///vestige   # fish: set -x VESTIGE_DSN postgresql:///vestige
vestige generate                     # 1. write a fictional company to data/sample
vestige load data/sample             # 2. copy it into PostgreSQL
vestige analyze                      # 3. detect, score and store the review queue
vestige evaluate                     # 4. compare the queue with the answer key
vestige serve                        # 5. run the API: http://127.0.0.1:8000/docs
vestige dashboard                    # 6. in a second terminal: http://127.0.0.1:8501
```

- `vestige load` replaces everything in that database's `iam` and `truth` schemas. It never
  touches `review`, where results and decisions are kept.
- Each `vestige analyze` starts a new review. Earlier reviews and their decisions are kept,
  but the API shows only the newest.
- `vestige check` runs the SQL rules alone, without storing anything.
- The API and dashboard have no sign-in, so they accept connections only from the same computer.

To run every test, set `VESTIGE_TEST_DSN` to a scratch database. The tests replace its `iam`,
`truth` and `review` schemas.

## Data

Vestige runs entirely on **synthetic data**. No real employee, account, or organizational data is used anywhere in this project.

The generator produces a fictional company with:

- Employees, departments, managers, and job titles
- Applications and their entitlements
- User-to-entitlement assignments
- Lifecycle events (joiners, movers, leavers)
- Usage per assignment: last-used date and a 90-day count

It then injects labeled anomalies at rates set in [`catalog.toml`](src/vestige/generator/catalog.toml), so detection quality can be measured against ground truth.

Injecting the same patterns the rules look for would make the rules look perfect, so the data also includes:

- **Legitimate exceptions** that resemble anomalies: temporary project access, approved separation-of-duties exceptions, and entitlements used once a year. Flagging these is a false positive.
- **Held-out anomaly types** (`grant_burst` and `usage_spike`) that no rule or model should be tuned on. They are scored once, at the end.

Labels live in a separate `truth` schema. Rules, features, and models read only the `iam` schema.

## Detection approach

| Layer | Method | Catches |
| --- | --- | --- |
| Rules | SQL and Python checks | Orphans, dormant access, separation-of-duties conflicts |
| Peer analysis | Clustering on role and entitlement vectors | Access unusual for a user's peer group |
| Anomaly detection | Isolation Forest (baseline), with others to compare | Patterns the rules do not encode |
| Scoring | Weighted combination, calibrated on labeled synthetic data | Final ranking of the review queue |
| Explanation | Rule reasons plus feature attributions | Why each item was flagged |

### Evaluation

Measured against the injected anomalies:

- Precision and recall per anomaly type
- Precision@k on the ranked review queue
- Share of total risk captured in the top 5% of items reviewed
- Comparison of rules only, ML only, and the combined score

Results will be published here once the pipeline is running.

## Tech stack

| Layer | Tools |
| --- | --- |
| Language | Python 3.11+, SQL |
| Storage | PostgreSQL |
| Data and ML | pandas, scikit-learn |
| API | FastAPI |
| Dashboard | Streamlit |
| Testing | pytest |
| Later, if profiling justifies it | C++20 peer-similarity engine with Python bindings |

## Repository layout

```
vestige/
├── src/vestige/
│   ├── generator/        # synthetic company, catalog.toml, anomaly injection
│   ├── policies/         # rules, thresholds and score weights (TOML)
│   ├── db/               # schema.sql (iam, truth) and review.sql (review)
│   ├── connectors.py     # data source interface and CSV connector
│   ├── loader.py         # copies a data source into PostgreSQL
│   ├── policy.py         # reads and validates the policies
│   ├── features.py       # model features per person and per assignment
│   ├── rules.py          # detector: SQL rule checks
│   ├── peers.py          # detector: access that similar people do not have
│   ├── anomaly.py        # detector: Isolation Forest
│   ├── wording.py        # turns ids into words for reviewers
│   ├── signals.py        # the common shape detectors report in
│   ├── scoring.py        # combines signals into one ranked list
│   ├── pipeline.py       # runs all of the above in order
│   ├── store.py          # saves a review
│   ├── evaluation.py     # compares a review with the labels
│   ├── api.py            # review queue and decisions over HTTP
│   ├── dashboard.py      # review page in the browser, built on the API
│   ├── database.py       # PostgreSQL connection
│   └── cli.py            # the vestige command
├── tests/
└── README.md
```

## Roadmap

### v1.0: Working access review

- [x] **Data foundation.** Schema, CSV connector, synthetic generator with labeled anomalies, held-out types, and legitimate exceptions
- [ ] **Reconciliation and rules.** Orphans, former employees, dormant access, and separation of duties, with policies in versioned config files
- [ ] **Peer groups and scoring.** Clustering, Isolation Forest baseline, combined score with explanations
- [ ] **Review workflow.** Ranked queue, approve/revoke decisions, append-only audit log, dashboard
- [ ] **Evaluation.** Rules vs. ML vs. combined, by anomaly type, with precision@k

### v1.5: Depth

- [ ] **Access graph.** Link prediction on the user-entitlement graph, compared with the v1.0 baseline
- [ ] **IAM controls.** NIST 800-53 mapping (AC-2, AC-5, AC-6), rubber-stamp reviewer detection, audit evidence export
- [ ] **Mock SCIM connector**
- [ ] **Scale tests.** Time, memory, and query latency at 10K, 100K, and 1M identities

### v2.0: Native engine, only if profiling justifies it

- [ ] **Vestige Core.** C++20 peer-similarity engine via pybind11, tested for identical results against the Python version

## Team

| | Role | Owns |
| --- | --- | --- |
| **Edward Moon** ([@EMoon-03](https://github.com/EMoon-03)) | ML and data engineering | Data pipeline, feature engineering, models, scoring, API |
| **Dhruv P** ([@dpat0103](https://github.com/dpat0103)) | IAM domain and security analysis | Anomaly definitions, rule logic, risk policy, review workflow, validation of results |

Shared: schema design, evaluation, dashboard, documentation.

## Disclaimer

Vestige is an independent educational project. It is not affiliated with, endorsed by, or built using data, systems, or internal information from any employer. All data is generated synthetically.

## License

[MIT](LICENSE)
