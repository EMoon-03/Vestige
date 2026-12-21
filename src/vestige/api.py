"""HTTP API for the review queue and decisions.

There is no sign-in: whoever calls says who they are. Keep it on this computer
until that changes.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated, Any, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from psycopg.types.numeric import FloatLoader
from pydantic import BaseModel, StringConstraints

from vestige.signals import code_names

ObjectType = Literal["account", "assignment"]
Status = Literal["pending", "approve", "revoke"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]

FILTERS = """
    (%(status)s::text IS NULL OR status = %(status)s)
    AND (%(reviewer_id)s::text IS NULL OR reviewer_id = %(reviewer_id)s)
    AND (%(code)s::text IS NULL OR EXISTS (
        SELECT 1 FROM review.findings f
        WHERE (f.run_id, f.object_type, f.object_id) = (q.run_id, q.object_type, q.object_id)
          AND f.code = %(code)s
    ))
"""
ITEM = "run_id = %s AND object_type = %s AND object_id = %s"


def database(request: Request) -> Iterator[psycopg.Connection]:
    """One connection per request."""
    with psycopg.connect(request.app.state.dsn, row_factory=dict_row) as connection:
        # Send scores as JSON numbers. By default, exact decimals become text.
        connection.adapters.register_loader("numeric", FloatLoader)
        yield connection


Database = Annotated[psycopg.Connection, Depends(database)]


class DecisionIn(BaseModel):
    run_id: int  # the run the reviewer was looking at
    decision: Literal["approve", "revoke"]
    decided_by: Name
    comment: Annotated[str, StringConstraints(max_length=2000)] | None = None


def create_app(dsn: str) -> FastAPI:
    app = FastAPI(title="Vestige", description="Risk-ranked access reviews on synthetic data.")
    app.state.dsn = dsn

    @app.exception_handler(psycopg.OperationalError)
    def database_down(request: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": "The database is not reachable."}, status_code=503)

    @app.exception_handler(psycopg.errors.UndefinedColumn)  # stored by an older version
    @app.exception_handler(psycopg.errors.UndefinedTable)
    def nothing_analyzed(request: Request, error: Exception) -> JSONResponse:
        return JSONResponse(
            {"detail": "There is no up-to-date review. Run `vestige analyze` first."},
            status_code=503,
        )

    def find_item(db: psycopg.Connection, object_type: str, object_id: str) -> dict[str, Any]:
        item = db.execute(
            "SELECT * FROM review.queue WHERE object_type = %s AND object_id = %s",
            (object_type, object_id),
        ).fetchone()
        if item is None:
            raise HTTPException(404, "This item is not in the current review.")
        return item

    @app.get("/health")
    def health(db: Database) -> dict[str, str]:
        db.execute("SELECT 1")
        return {"status": "ok"}

    @app.get("/items")
    def list_items(
        db: Database,
        status: Status | None = None,
        reviewer_id: str | None = None,
        code: Annotated[str | None, Query(description="For example SOD-001")] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        """The current review queue, riskiest first."""
        values = {"status": status, "reviewer_id": reviewer_id, "code": code}
        total = db.execute(
            f"SELECT count(*) AS total FROM review.queue q WHERE {FILTERS}", values
        ).fetchone()["total"]
        items = db.execute(
            f"""
            SELECT q.*, (
                SELECT reason FROM review.findings f
                WHERE (f.run_id, f.object_type, f.object_id)
                    = (q.run_id, q.object_type, q.object_id) AND f.position = 1
            ) AS main_reason
            FROM review.queue q WHERE {FILTERS}
            ORDER BY position LIMIT %(limit)s OFFSET %(offset)s
            """,
            values | {"limit": limit, "offset": offset},
        ).fetchall()
        return {"total": total, "items": items}

    @app.get("/items/{object_type}/{object_id}")
    def get_item(db: Database, object_type: ObjectType, object_id: str) -> dict[str, Any]:
        """One item with every reason and every decision made so far."""
        item = find_item(db, object_type, object_id)
        key = (item["run_id"], object_type, object_id)
        item["findings"] = db.execute(
            f"SELECT detector, code, strength, reason FROM review.findings "
            f"WHERE {ITEM} ORDER BY position",
            key,
        ).fetchall()
        item["decisions"] = db.execute(
            f"SELECT decision, decided_by, comment, decided_at FROM review.decisions "
            f"WHERE {ITEM} ORDER BY decision_id",
            key,
        ).fetchall()
        return item

    @app.post("/items/{object_type}/{object_id}/decisions", status_code=201)
    def decide(
        db: Database, object_type: ObjectType, object_id: str, body: DecisionIn
    ) -> dict[str, Any]:
        """Record a decision. An earlier one is kept, and the latest one counts."""
        item = find_item(db, object_type, object_id)
        # Ids are reused by new data, so the same id may now be something else.
        if item["run_id"] != body.run_id:
            raise HTTPException(409, "A newer review has replaced this one. Reload the queue.")
        saved = db.execute(
            "INSERT INTO review.decisions "
            "(run_id, object_type, object_id, decision, decided_by, comment) "
            "VALUES (%s, %s, %s, %s, %s, %s) "
            "RETURNING decision_id, decision, decided_by, comment, decided_at",
            (body.run_id, object_type, object_id, body.decision, body.decided_by, body.comment),
        ).fetchone()
        db.commit()  # before answering, so a confirmed decision is always saved
        return saved

    @app.get("/risk-types")
    def risk_types(db: Database) -> list[dict[str, Any]]:
        """Each rule or model that flagged something in the current review."""
        rows = db.execute(
            """
            SELECT r.policies, f.code, count(*) AS count
            FROM review.findings f JOIN review.runs r USING (run_id)
            WHERE run_id = (SELECT max(run_id) FROM review.runs)
            GROUP BY r.run_id, f.code ORDER BY f.code
            """
        ).fetchall()
        return [
            {
                "code": row["code"],
                "name": code_names(row["policies"]).get(row["code"], row["code"]),
                "count": row["count"],
            }
            for row in rows
        ]

    @app.get("/open-risks")
    def open_risks(db: Database) -> dict[str, int]:
        """How many items still need a decision, by risk level."""
        return db.execute(
            """
            SELECT count(*) FILTER (WHERE level = 'high') AS high,
                   count(*) FILTER (WHERE level = 'medium') AS medium,
                   count(*) FILTER (WHERE level = 'low') AS low
            FROM review.queue WHERE status = 'pending'
            """
        ).fetchone()

    @app.get("/progress")
    def progress(db: Database) -> list[dict[str, Any]]:
        """How far each reviewer is. Reviewers with the most open items come first."""
        return db.execute(
            """
            SELECT reviewer_id, reviewer, count(*) AS total,
                   count(*) FILTER (WHERE status = 'pending') AS pending,
                   count(*) FILTER (WHERE status = 'approve') AS approved,
                   count(*) FILTER (WHERE status = 'revoke') AS revoked
            FROM review.queue GROUP BY reviewer_id, reviewer
            ORDER BY pending DESC, reviewer_id
            """
        ).fetchall()

    return app
