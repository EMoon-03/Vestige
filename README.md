# Vestige

**Intelligent access review for identity security.** PrivSight analyzes who has access to what, flags the access that looks wrong, and ranks it so reviewers spend their time on the riskiest accounts first.

> **Status:** Early development. Two-person project. All current data is synthetic.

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

PrivSight finds these automatically and explains each flag in plain language.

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

## Data

PrivSight runs entirely on **synthetic data**. No real employee, account, or organizational data is used anywhere in this project.

The generator produces a fictional company with:

- Employees, departments, managers, and job titles
- Applications and their entitlements
- User-to-entitlement assignments
- Lifecycle events (joiners, movers, leavers)
- Login and usage activity

It then injects known anomalies (the patterns in the table above) at configurable rates. Because every injected anomaly is labeled, detection quality can be measured against ground truth.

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
| Stretch | C++ reconciliation core with Python bindings for large record volumes |

## Repository layout

```
privsight/
├── data/
│   └── generator/        # synthetic company + anomaly injection
├── db/
│   └── schema.sql        # tables for identities, accounts, entitlements, events
├── privsight/
│   ├── reconcile/        # HR-to-account matching
│   ├── rules/            # policy checks
│   ├── features/         # feature engineering
│   ├── models/           # clustering and anomaly detection
│   ├── scoring/          # risk score + explanations
│   └── api/              # FastAPI service
├── dashboard/            # review queue and campaign metrics
├── notebooks/            # experiments and evaluation
├── tests/
└── README.md
```

## Roadmap

- [ ] **M1: Data foundation.** Schema, synthetic generator, anomaly injection with labels
- [ ] **M2: Reconciliation and rules.** Orphan detection, dormant access, separation-of-duties checks
- [ ] **M3: Peer groups.** Clustering and outlier-entitlement detection
- [ ] **M4: Risk scoring.** Combined score, explanations, evaluation against ground truth
- [ ] **M5: Review workflow.** API, ranked queue, approve/revoke decisions with an audit trail
- [ ] **M6: Dashboard.** Campaign completion, risk trends, remediation tracking
- [ ] **Stretch.** C++ reconciliation core, access recommendations for new joiners, natural-language risk summaries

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
