"""The report, in the browser. Start it with `vestige dashboard`.

Streamlit runs this file from top to bottom each time the reader changes a filter.
"""

from __future__ import annotations

import os

import altair as alt
import pandas as pd
import psycopg
import streamlit as st

from vestige.reconcile import ISSUES

BLUE = "#257de0"


def load_results() -> pd.DataFrame:
    with psycopg.connect(os.environ["VESTIGE_DSN"]) as connection:
        cursor = connection.execute(
            "SELECT r.issue, application, username, person, department, detail, first_seen, "
            "first_seen = (SELECT max(extracted_on) FROM recon.accounts) AS is_new "
            "FROM recon.results r LEFT JOIN recon.history h "
            "ON h.issue = r.issue AND h.subject = r.subject AND h.closed_on IS NULL "
            "ORDER BY result_id"
        )
        return pd.DataFrame(cursor.fetchall(), columns=[c.name for c in cursor.description])


def load_closed() -> dict[str, int]:
    """How many problems of each kind were in the last report, but not in this one."""
    with psycopg.connect(os.environ["VESTIGE_DSN"]) as connection:
        cursor = connection.execute(
            "SELECT issue, count(*) FROM recon.history "
            "WHERE closed_on = (SELECT max(extracted_on) FROM recon.accounts) GROUP BY issue"
        )
        return dict(cursor.fetchall())


def show_summary(results: pd.DataFrame, issues: pd.DataFrame) -> None:
    accounts = results[results["issue"] != "missing"]  # a missing account cannot be checked
    matched = (accounts["issue"] == "matched").sum()
    high = issues["issue"].map(lambda key: ISSUES[key].severity == "High").sum()
    numbers = {
        "Active accounts checked": f"{len(accounts):,}",
        "Match HR": f"{matched / len(accounts):.1%}",
        "Issues to fix": f"{len(issues):,}",
        "High severity": f"{high:,}",
    }
    for column, (label, value) in zip(st.columns(4), numbers.items(), strict=True):
        column.metric(label, value)


def show_issue_types(issues: pd.DataFrame, closed: dict[str, int]) -> None:
    counts = issues["issue"].value_counts()
    new = issues.loc[issues["is_new"].astype(bool), "issue"].value_counts()
    st.subheader("What was found")
    st.dataframe(
        [
            {
                "Issue": issue.title,
                "Severity": issue.severity,
                "Found": int(counts.get(key, 0)),
                "New": int(new.get(key, 0)),
                "Closed": closed.get(key, 0),
                "What to do": issue.action,
            }
            for key, issue in ISSUES.items()
        ],
        hide_index=True,
    )
    st.caption("New and closed compare this report with the one before it.")


def show_applications(issues: pd.DataFrame) -> None:
    st.subheader("Where the issues are")
    counts = issues["application"].value_counts().rename_axis("Application").reset_index(name="n")
    ink = "white" if st.context.theme.type == "dark" else "black"
    bars = alt.Chart(counts).encode(
        x=alt.X("n:Q", axis=None),
        y=alt.Y(
            "Application:N",
            sort="-x",
            title=None,
            axis=alt.Axis(ticks=False, domain=False, labelLimit=200),
        ),
        tooltip=["Application", alt.Tooltip("n:Q", title="Issues")],
    )
    chart = bars.mark_bar(color=BLUE, cornerRadiusEnd=4, size=16) + bars.mark_text(
        align="left", dx=6, color=ink
    ).encode(text="n:Q")
    st.altair_chart(chart.properties(height=230))


def show_details(issues: pd.DataFrame) -> None:
    st.subheader("Issues to fix")
    left, right = st.columns(2)
    kinds = left.multiselect("Issue", list(ISSUES), format_func=lambda key: ISSUES[key].title)
    applications = right.multiselect("Application", sorted(issues["application"].unique()))
    if kinds:
        issues = issues[issues["issue"].isin(kinds)]
    if applications:
        issues = issues[issues["application"].isin(applications)]

    order = {key: position for position, key in enumerate(ISSUES)}  # most serious first
    issues = issues.sort_values("issue", key=lambda keys: keys.map(order), kind="stable")
    table = pd.DataFrame(
        {
            "Severity": issues["issue"].map(lambda key: ISSUES[key].severity),
            "Issue": issues["issue"].map(lambda key: ISSUES[key].title),
            "Application": issues["application"],
            "Username": issues["username"].fillna("-"),
            "Person": issues["person"].fillna("Unknown"),
            "Why": issues["detail"],
            "First seen": issues["first_seen"],
        }
    )
    st.dataframe(table, hide_index=True)
    st.download_button("Download as CSV", table.to_csv(index=False), "vestige-issues.csv")


def main() -> None:
    st.set_page_config(page_title="Vestige", layout="wide")
    st.title("Access reconciliation")
    st.caption("Accounts in every application, compared with HR records. All data is fictional.")
    try:
        results, closed = load_results(), load_closed()
    except (psycopg.OperationalError, psycopg.errors.UndefinedTable):
        st.error("There is no report to show. Check that PostgreSQL runs, then use `vestige run`.")
        return
    if results.empty:
        st.info("The report is empty. Load some data with `vestige run`.")
        return
    issues = results[results["issue"] != "matched"]
    show_summary(results, issues)
    left, right = st.columns([3, 2], gap="large")
    with left:
        show_issue_types(issues, closed)
    with right:
        show_applications(issues)
    show_details(issues)


if __name__ == "__main__":
    main()
