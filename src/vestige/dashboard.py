"""The review dashboard. Start it with `vestige dashboard`.

Streamlit runs this file from top to bottom after every click, so the page is
always drawn from what the API says now. `st.session_state` holds the few
things that must survive a click: the open item, the page, and a message.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
import streamlit as st

API_URL = os.environ.get("VESTIGE_API_URL", "http://127.0.0.1:8000")
PAGE_SIZE = 10
QUEUE_HEIGHT = 680  # pixels
MAX_ROWS = 200  # the most the API returns at once
STATUSES = {"Pending": "pending", "Approved": "approve", "Revoked": "revoke", "All": None}
STATUS_NAMES = {"pending": "Pending", "approve": "Approved", "revoke": "Revoked"}
PARTS = {
    "rule_points": "Rules broken",
    "peer_points": "Rare among similar people",
    "sensitivity_points": "Damage it could do",
    "anomaly_points": "Unusual overall",
}


class ApiError(Exception):
    """A problem to show to the reviewer, in words they can act on."""


def call(method: str, path: str, **options: Any) -> Any:
    try:
        response = httpx.request(method, f"{API_URL}{path}", timeout=10, **options)
    except httpx.HTTPError as error:
        raise ApiError(
            f"The Vestige API is not answering at {API_URL}. Start it with `vestige serve`."
        ) from error
    if response.is_success:
        return response.json()
    try:
        detail = response.json()["detail"]
    except (ValueError, KeyError, TypeError):
        detail = None
    # Validation errors are lists meant for developers.
    raise ApiError(detail if isinstance(detail, str) else "The API could not handle this request.")


def item_path(item: dict[str, Any]) -> str:
    return f"/items/{item['object_type']}/{item['object_id']}"


def text(value: str) -> str:
    """Show names and reasons as written, not as Markdown."""
    return "".join(f"\\{c}" if c in r"\`*_{}[]()<>#+-.!|~$:" else c for c in value)


def go_to_page(page: int) -> None:
    st.session_state.page = page
    st.session_state.open_item = None


def open_item(item: dict[str, Any]) -> None:
    st.session_state.open_item = (item["run_id"], item_path(item))


def decide(item: dict[str, Any], decision: str, reviewer: str, comment_key: str) -> None:
    body = {
        "run_id": item["run_id"],
        "decision": decision,
        "decided_by": reviewer,
        "comment": st.session_state[comment_key].strip() or None,
    }
    # Close the item either way, so a second click cannot decide another one.
    st.session_state.open_item = None
    try:
        call("POST", f"{item_path(item)}/decisions", json=body)
    except ApiError as error:
        st.session_state.message = ("error", f"The decision was not saved. {error}")
    else:
        done = f"{STATUS_NAMES[decision]}: {item['access']} for {item['person']}"
        st.session_state.message = ("success", text(done))


def show_sidebar(progress: list[dict], risk_types: list[dict]) -> tuple[dict | None, dict]:
    """Return the chosen reviewer, or None for everyone, and the queue filters."""
    people = {p["reviewer_id"]: p for p in sorted(progress, key=lambda p: p["reviewer"])}
    names = {r["code"]: f"{r['name']} ({r['count']})" for r in risk_types}
    reset = {"on_change": go_to_page, "args": (0,)}
    with st.sidebar:
        reviewer_id = st.selectbox(
            "Reviewing as",
            [None, *people],
            format_func=lambda key: people[key]["reviewer"] if key else "Everyone (view only)",
            help="This is a choice, not a sign-in. Vestige runs on synthetic data.",
            **reset,
        )
        status = st.radio("Show", list(STATUSES), **reset)
        code = st.selectbox(
            "Risk type", [None, *names], format_func=lambda key: names.get(key, "All"), **reset
        )
    filters = {"reviewer_id": reviewer_id, "status": STATUSES[status], "code": code}
    return people.get(reviewer_id), {k: v for k, v in filters.items() if v is not None}


def show_progress(rows: list[dict]) -> None:
    total = sum(r["total"] for r in rows)
    done = total - sum(r["pending"] for r in rows)
    st.progress(done / total if total else 1.0, text=f"{done} of {total} items reviewed")


def show_queue(filters: dict[str, Any]) -> None:
    page = st.session_state.page
    params = filters | {"limit": PAGE_SIZE, "offset": page * PAGE_SIZE}
    result = call("GET", "/items", params=params)
    items, total = result["items"], result["total"]
    if not items and page:
        # The last item on this page was just decided.
        go_to_page(page - 1)
        st.rerun()
    if not items:
        st.info("Nothing to show here. Try another filter, or enjoy the empty queue.")
        return

    # The list scrolls on its own, so the open item stays in view next to it.
    with st.container(height=QUEUE_HEIGHT, border=False):
        for item in items:
            with st.container(border=True):
                score, body, button = st.columns([1, 5, 1.4], vertical_alignment="center")
                score.markdown(f"### {item['score']:.0f}")
                body.markdown(
                    f"**{text(item['person'])}**  \n{text(item['access'])} in "
                    f"{text(item['application'])}"
                )
                body.caption(text(item["main_reason"]))
                if item["status"] != "pending":
                    body.caption(f"**{STATUS_NAMES[item['status']]}**")
                is_open = st.session_state.open_item == (item["run_id"], item_path(item))
                button.button(
                    "Review",
                    key=f"open {item['run_id']} {item_path(item)}",
                    on_click=open_item,
                    args=(item,),
                    type="primary" if is_open else "secondary",
                    width="stretch",
                )

    first = page * PAGE_SIZE + 1
    back, where, forward = st.columns([1, 2, 1], vertical_alignment="center")
    back.button("Previous", disabled=page == 0, on_click=go_to_page, args=(page - 1,))
    where.caption(f"{first} to {first + len(items) - 1} of {total}, riskiest first")
    forward.button(
        "Next", disabled=first + len(items) > total, on_click=go_to_page, args=(page + 1,)
    )


def show_decision_form(item: dict[str, Any], reviewer: dict | None) -> None:
    if reviewer is None:
        st.info('Choose who you are under "Reviewing as" to decide.')
        return
    if reviewer["reviewer_id"] != item["reviewer_id"]:
        st.info(f"This item is assigned to {text(item['reviewer'])}.")
        return
    comment_key = f"comment {item['run_id']} {item_path(item)}"
    st.text_area("Comment (optional)", key=comment_key, max_chars=2000)
    approve, revoke = st.columns(2)
    for column, label, decision in (
        (approve, "Approve access", "approve"),
        (revoke, "Revoke access", "revoke"),
    ):
        column.button(
            label,
            on_click=decide,
            args=(item, decision, reviewer["reviewer"], comment_key),
            width="stretch",
        )
    st.caption("Revoking records your decision. It does not remove the access.")


def show_item(reviewer: dict | None) -> None:
    if st.session_state.open_item is None:
        st.info("Choose Review on an item to see why it was flagged.")
        return
    run_id, path = st.session_state.open_item
    item = call("GET", path)
    if item["run_id"] != run_id:
        st.warning("A newer review has replaced this one. Open the item again from the queue.")
        return

    st.subheader(text(item["access"]))
    where = f"{item['person']}, {item['department'] or 'no department'}"
    st.markdown(f"{text(where)}  \n{text(item['application'])}")
    st.metric("Risk score", f"{item['score']:.0f} of 100")

    st.markdown("**Why it was flagged**")
    st.markdown("\n".join(f"- {text(f['reason'])}" for f in item["findings"]))

    show_decision_form(item, reviewer)

    st.markdown("**Earlier decisions**")
    if not item["decisions"]:
        st.caption("None yet.")
    for d in reversed(item["decisions"]):
        when = d["decided_at"][:16].replace("T", " ")
        comment = f": {d['comment']}" if d["comment"] else ""
        decision = f"{STATUS_NAMES[d['decision']]} by {d['decided_by']} on {when}{comment}"
        st.markdown(f"- {text(decision)}")

    st.markdown("**Where the score comes from**")
    for column, name in PARTS.items():
        label, points = st.columns([3, 1])
        label.markdown(name)
        points.markdown(f"{item[column]:g}")


def show_campaign(progress: list[dict]) -> None:
    """The whole review at a glance, for whoever has to finish it on time."""
    show_progress(progress)
    risks = call("GET", "/open-risks")
    st.markdown("**Still to review, by risk level**")
    for column, level in zip(st.columns(3), ("high", "medium", "low"), strict=True):
        column.metric(f"{level.capitalize()} risk", risks[level])

    st.markdown("**By reviewer**")
    st.dataframe(
        [
            {
                "Reviewer": row["reviewer"],
                "Reviewed": f"{row['total'] - row['pending']} of {row['total']}",
                "Still to review": row["pending"],
                "Approved": row["approved"],
                "Revoked": row["revoked"],
            }
            for row in progress
        ],
        hide_index=True,
        height=320,
    )

    st.markdown("**Revoked, waiting to be removed**")
    revoked = call("GET", "/items", params={"status": "revoke", "limit": MAX_ROWS})
    if not revoked["items"]:
        st.caption("Nothing has been revoked yet.")
        return
    st.dataframe(
        [
            {
                "Person": item["person"],
                "Access": item["access"],
                "Application": item["application"],
                "Risk score": item["score"],
                "Reviewer": item["reviewer"],
            }
            for item in revoked["items"]
        ],
        hide_index=True,
    )
    hidden = revoked["total"] - len(revoked["items"])
    more = f" {hidden} more are not shown." if hidden else ""
    st.caption(f"Vestige records decisions. Access is removed in each application.{more}")


def main() -> None:
    st.set_page_config(page_title="Vestige", layout="wide")
    st.title("Access review")
    st.session_state.setdefault("open_item", None)
    st.session_state.setdefault("page", 0)
    if message := st.session_state.pop("message", None):
        kind, words = message
        (st.success if kind == "success" else st.error)(words)

    try:
        with st.spinner("Loading the review..."):
            progress, risk_types = call("GET", "/progress"), call("GET", "/risk-types")
        reviewer, filters = show_sidebar(progress, risk_types)
        review, campaign = st.tabs(["Review items", "Campaign progress"])
        with review:
            show_progress([reviewer] if reviewer else progress)
            queue, detail = st.columns([3, 2], gap="large")
            with queue:
                show_queue(filters)
            with detail:
                show_item(reviewer)
        with campaign:
            show_campaign(progress)
    except ApiError as error:
        st.error(str(error))
        st.button("Try again")


if __name__ == "__main__":
    main()
