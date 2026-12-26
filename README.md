# Vestige

**Finds accounts that should not exist.** Vestige compares the accounts in a company's applications with its HR records and reports every one that does not add up.

![The dashboard: four totals, the kinds of issues found, issues per application, and the list to fix](docs/images/dashboard.png)

## The problem

When someone leaves a company or changes jobs, their accounts often stay behind. Nobody notices, because HR knows who works there and each application knows who can log in, but nothing compares the two. Forgotten accounts are an easy way in for an attacker, and auditors ask companies to prove they have none.

That comparison is called **access reconciliation**. It is a standard control in identity security.

## How it works

```mermaid
flowchart LR
    A[HR records<br/>CSV] --> C[(PostgreSQL)]
    B[Application accounts<br/>CSV] --> C
    C --> D[Reconcile<br/>one SQL query]
    D --> E[Report<br/>dashboard and CSV]
    D --> F[(History<br/>first seen, closed)]
    F --> E
```

HR is the source of truth. Every active account gets exactly one result, and the most serious one wins:

| Result | Meaning | Severity |
| --- | --- | --- |
| Former employee still has access | The person has left, but the account is active | High |
| Account belongs to nobody | The account matches no one in HR | High |
| Access from another department | The application is for a department the person is not in | Medium |
| Not used for 180 days or more | Nobody would miss it | Medium |
| Needed account is missing | The person should have an account, but has no active one | Low |
| Matches HR | Nothing to do | |

## Try it

You need Python 3.11+ and PostgreSQL 15+.

```bash
python -m venv .venv
. .venv/bin/activate          # fish: source .venv/bin/activate.fish
pip install -e ".[dev]"
createdb vestige

vestige generate              # write a fictional company to data/
vestige run                   # load it and reconcile it
vestige dashboard             # open the report
```

To see what changes between runs, move the same company on by 30 days:

```bash
vestige generate --next-month
vestige run
```

To use another database, set `VESTIGE_DSN`. `vestige run` replaces the tables in its `recon` schema, except the history. The history only moves forward, so to start over with older data, run `dropdb vestige && createdb vestige`.

To try the browser demo on your own computer, you also need npm:

```bash
demo/build.sh
python -m http.server -d site  # open http://localhost:8000
```

## The code

| File | What it does |
| --- | --- |
| [`mock_data.py`](src/vestige/mock_data.py) | Builds a fictional company and plants known problems in it |
| [`schema.sql`](src/vestige/schema.sql) | The three input tables, the results and the history |
| [`reconcile.sql`](src/vestige/reconcile.sql) | **The core:** matches accounts to people and decides each result |
| [`track.sql`](src/vestige/track.sql) | Compares the report with earlier ones: what is new, still open or closed |
| [`reconcile.py`](src/vestige/reconcile.py) | Loads and checks the files, then runs both SQL files in one transaction |
| [`dashboard.py`](src/vestige/dashboard.py) | Shows the report |
| [`demo/`](demo) | A web page that runs the same SQL files on PostgreSQL inside the browser |

## Design decisions

- **Set-based SQL, not a loop.** The database compares all accounts at once, and the logic fits on one page.
- **Both directions.** Looking only at accounts would never show the ones that are missing.
- **Ids are cleaned before matching.** Otherwise ` e1042` and `E1042` would look like two people, and Vestige would raise a false alarm.
- **All or nothing.** A bad file rolls everything back, so the last good report stays.
- **An incomplete file is a bad file.** Half an HR file would make half the company look like strangers whose accounts should be disabled. An empty accounts file would report no problems at all. So Vestige stops when a file is empty, is more than 10% smaller than last time, has lost every account of an application, has unclean ids in HR, mixes extraction dates, or is older than the last run. If a smaller file is right, use `vestige run --allow-smaller`.
- **History keeps dates, not copies.** One row for each time a problem was open, with the day it was first seen and the day it closed. That answers "how long has this been open?" without storing every report.
- **Running again is safe.** A second run for the same day first undoes what the earlier one wrote to the history, so a corrected file gives the same history as getting it right the first time.
- **The demo needs no server.** [PGlite](https://pglite.dev) is PostgreSQL compiled to run in a browser, so the page runs the project's real SQL files, not a copy in JavaScript. It leaves out the checks for incomplete files, which are in Python.
- **"Today" comes from the data.** An old extract gives the same report next year.

## Tests

The generator knows which problems it planted, so the tests check that Vestige finds exactly those: none missed and no false alarms. The data also has cases that only look like problems, such as someone who has resigned but not left yet. A second test uses a company small enough to check by hand. Others feed Vestige incomplete files and check that it refuses them.

**Known limits:** "closed" means that a problem is no longer found. Usually it was fixed, but an unused account whose owner then leaves is closed as unused and opened as a former employee's. And if only part of a small application is missing from the accounts file, the total may shrink by less than 10%. Those accounts are then reported as missing.

This proves the logic does what it says. It does not measure performance on real, messier data.

```bash
VESTIGE_TEST_DSN=postgresql:///vestige_test pytest    # needs a scratch database
```

## Team

- **Edward Moon** ([@EMoon-03](https://github.com/EMoon-03)): data pipeline, reconciliation and dashboard
- **Dhruv P** ([@dpat0103](https://github.com/dpat0103)): identity security, issue definitions and severities

## Disclaimer

Vestige is an independent educational project. It is not affiliated with, endorsed by, or built using data, systems, or internal information from any employer. All data is generated synthetically.

## License

[MIT](LICENSE)
