"""Deterministic offline self-check for the contracts that need no database.

Runs with the standard library plus the already-installed SQLAlchemy, jsonschema
and alembic: no connection string, no container runtime, no network. Every
assertion below is a property of the source tree, so the same input always
produces the same verdict.

Covered here: the idempotent INSERT ... ON CONFLICT statement and the constraints
it relies on, the ai_content schema gate, the level state machine, the outbox
payload contract and the alembic revision graph. The end-to-end idempotency test
and the transaction rollback test still need a real PostgreSQL 16 because they
exercise a unique index and a real transaction; this file and those tests are two
layers, not substitutes.

Exit code 0 when every check passes, 1 otherwise. The last line is always
"RESULT: ..." so the verdict is greppable.
"""

from __future__ import annotations

import sys
import traceback
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


VALUES: dict[str, Any] = {
    "id": uuid.UUID("11111111-1111-1111-1111-111111111111"),
    "org_id": uuid.UUID("22222222-2222-2222-2222-222222222222"),
    "site_id": uuid.UUID("33333333-3333-3333-3333-333333333333"),
    "feature_code": "review.queue",
    "source_type": "kb_article",
    "source_id": "kb-8842",
    "title": "Quarterly pricing page review",
    "ai_content": {"summary": "s", "bullets": ["a", "b"], "confidence": 0.92},
    "schema_id": "ai_review.draft",
    "schema_version": 1,
    "gw_request_id": "gw-request-fixed",
    "drafter_id": "drafter-7",
    "requested_level": "L1",
    "final_level": "L1",
    "status": "effective",
    "level_reason": "auto_effective",
    "created_by": "drafter-7",
}


def check_insert_contract() -> list[str]:
    """AC1 offline core: the duplicate is resolved by the unique index in SQL."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex, CreateTable

    from app.models import Draft
    from app.services.drafts import build_insert_statement

    dialect = postgresql.dialect()
    compiled = str(build_insert_statement(VALUES).compile(dialect=dialect))
    upper = compiled.upper()
    assert "ON CONFLICT (GW_REQUEST_ID) DO NOTHING" in upper, compiled
    assert "RETURNING DRAFTS.ID" in upper, compiled
    assert "SAVEPOINT" not in upper, compiled
    assert "%(GW_REQUEST_ID)S" in upper, compiled

    table = Draft.__table__
    unique_names = {c.name for c in table.constraints if c.name == "uq_drafts_gw_request_id"}
    assert unique_names == {"uq_drafts_gw_request_id"}, sorted(unique_names)
    ddl = str(CreateTable(table).compile(dialect=dialect))
    assert "UNIQUE (gw_request_id)" in ddl, ddl
    indexes = "\n".join(str(CreateIndex(i).compile(dialect=dialect)) for i in table.indexes)
    assert "ix_drafts_source" in indexes, indexes
    return [
        "build_insert_statement compiles to INSERT ... ON CONFLICT (gw_request_id) DO NOTHING",
        "the statement returns drafts.id (a conflict returns no row)",
        "no SAVEPOINT anywhere in the compiled statement",
        "gw_request_id travels as a bound parameter, never as concatenated text",
        "table DDL carries UNIQUE (gw_request_id) as constraint uq_drafts_gw_request_id",
    ]


def check_outbox_table_contract() -> list[str]:
    """The outbox table exposes the pending queue exactly once, with a partial index."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex, CreateTable

    from app.models import AiDraftEvent

    dialect = postgresql.dialect()
    table = AiDraftEvent.__table__
    ddl = str(CreateTable(table).compile(dialect=dialect))
    assert "FOREIGN KEY(draft_id) REFERENCES drafts (id) ON DELETE RESTRICT" in ddl, ddl
    pending = [i for i in table.indexes if i.name == "ix_ai_draft_events_pending"]
    assert len(pending) == 1, sorted(i.name for i in table.indexes)
    index_sql = str(CreateIndex(pending[0]).compile(dialect=dialect))
    assert "WHERE published_at IS NULL" in index_sql, index_sql
    return [
        "ai_draft_events.draft_id is a foreign key to drafts.id with ON DELETE RESTRICT",
        "ix_ai_draft_events_pending is partial: WHERE (published_at IS NULL)",
    ]


def check_schema_gate() -> list[str]:
    """AC2 offline core: the gate rejects bad ai_content before any row is written."""
    from app.services.schema_registry import SchemaViolation, validate_ai_content

    good: dict[str, Any] = {
        "summary": "Pricing terms moved to annual billing for the review queue.",
        "bullets": ["Annual billing replaces monthly", "Notice period is 30 days"],
        "confidence": 0.82,
        "risk_tags": ["pricing"],
    }
    validate_ai_content("ai_review.draft", 1, good)

    missing = dict(good)
    missing.pop("bullets")
    try:
        validate_ai_content("ai_review.draft", 1, missing)
    except SchemaViolation as exc:
        assert exc.code == "schema_validation_failed", exc.code
    else:
        raise AssertionError("missing required field was accepted")

    extra = dict(good)
    extra["undeclared_field"] = 1
    try:
        validate_ai_content("ai_review.draft", 1, extra)
    except SchemaViolation as exc:
        assert exc.code == "schema_validation_failed", exc.code
    else:
        raise AssertionError("undeclared field was accepted")

    try:
        validate_ai_content("ai_review.unknown", 1, good)
    except SchemaViolation as exc:
        assert exc.code == "schema_not_found", exc.code
    else:
        raise AssertionError("unknown schema_id was accepted")

    return [
        "a compliant ai_review.draft v1 payload raises nothing",
        "dropping required field bullets raises SchemaViolation(schema_validation_failed)",
        "adding an undeclared field raises SchemaViolation(schema_validation_failed)",
        "an unregistered schema_id raises SchemaViolation(schema_not_found)",
    ]


def check_level_decisions() -> list[str]:
    """The final_level/status/reason triples used by the acceptance tests."""
    from app.services.levels import decide

    cases = [
        ("review.queue", "L1", 0.92, "L1", "effective", "auto_effective"),
        ("review.queue", "L3", 0.92, "L3", "pending_review", "level_above_auto_threshold"),
        ("review.digest", "L2", 0.80, "L2", "effective", "auto_effective"),
        ("review.sop_draft", "L1", 0.80, "L2", "effective", "auto_effective"),
        ("review.sop_draft", "L2", 0.40, "L2", "pending_review", "confidence_below_floor"),
        ("review.contract_note", "L1", 0.99, "L3", "pending_review", "human_review_required"),
        ("review.unknown_feature", "L1", 0.70, "L1", "effective", "auto_effective"),
    ]
    for feature_code, requested, confidence, final_level, status, reason in cases:
        decision = decide(feature_code, requested, {"confidence": confidence})
        got = (decision.final_level, decision.status, decision.reason)
        want = (final_level, status, reason)
        assert got == want, f"{feature_code}/{requested}/{confidence}: {got} != {want}"
    return [
        f"{len(cases)} (feature_code, requested_level, confidence) combinations match",
        "the expected (final_level, status, reason) triples",
    ]


def check_outbox_payload() -> list[str]:
    """The three event types and the four payload keys the subscriber relies on."""
    from app.models import Draft
    from app.services.outbox import EVENT_FOR_STATUS, build_payload

    assert EVENT_FOR_STATUS == {
        "effective": "ai.draft.effective",
        "rejected": "ai.draft.rejected",
        "expired": "ai.draft.expired",
    }, EVENT_FOR_STATUS

    draft = Draft(
        id=VALUES["id"],
        org_id=VALUES["org_id"],
        site_id=VALUES["site_id"],
        feature_code=VALUES["feature_code"],
        source_type=VALUES["source_type"],
        source_id=VALUES["source_id"],
        title=VALUES["title"],
        ai_content=VALUES["ai_content"],
        schema_id=VALUES["schema_id"],
        schema_version=VALUES["schema_version"],
        gw_request_id=VALUES["gw_request_id"],
        drafter_id=VALUES["drafter_id"],
        requested_level=VALUES["requested_level"],
        final_level=VALUES["final_level"],
        status=VALUES["status"],
        level_reason=VALUES["level_reason"],
        created_by=VALUES["created_by"],
    )
    for event_type in EVENT_FOR_STATUS.values():
        payload = build_payload(draft, event_type, datetime.now(UTC))
        for key in ("draft_id", "feature_code", "source_type", "source_id"):
            assert payload[key], (event_type, key)
        assert payload["draft_id"] == str(draft.id)
        assert payload["event_type"] == event_type
    return [
        "EVENT_FOR_STATUS maps effective/rejected/expired to ai.draft.effective/rejected/expired",
        "every payload carries non-empty draft_id, feature_code, source_type, source_id",
        "payload draft_id equals the draft id, so a subscriber can deduplicate on it",
    ]


def check_migration_graph() -> list[str]:
    """Load alembic/versions offline and prove 0001 is the single root revision."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    script = ScriptDirectory.from_config(config)
    revision = script.get_revision("0001")
    assert revision is not None, "revision 0001 not found"
    assert revision.down_revision is None, revision.down_revision
    assert script.get_current_head() == "0001", script.get_current_head()
    revisions = [r.revision for r in script.walk_revisions()]
    assert "0001" in revisions, revisions
    return [
        "alembic/versions resolves revision 0001 without a database connection",
        "revision 0001 has down_revision None (single root of the graph)",
        "the script directory head is 0001",
    ]


def check_imports_without_env() -> list[str]:
    """Importing the application needs no database URL and no service token."""
    import os

    keys = ("DATABASE_URL", "TEST_DATABASE_URL", "REVIEW_SERVICE_TOKEN")
    saved = {k: os.environ.pop(k) for k in keys if k in os.environ}
    try:
        from app.main import app as fastapi_app
    finally:
        os.environ.update(saved)
    assert len(fastapi_app.routes) == 9, len(fastapi_app.routes)
    return [
        "app.main imports with DATABASE_URL, TEST_DATABASE_URL and REVIEW_SERVICE_TOKEN unset",
        "the imported application exposes 9 routes",
    ]


def check_error_envelopes() -> list[str]:
    """The 409 body is a fixed shape and shares `code` with every other error body."""
    from app.api.review_drafts import not_effective_detail
    from app.services.schema_registry import SchemaViolation, validate_ai_content

    for status in ("pending_review", "rejected", "expired"):
        detail = not_effective_detail(status)
        assert detail == {"code": "draft_not_effective", "status": status}, detail
        assert list(detail) == ["code", "status"], detail

    try:
        validate_ai_content("ai_review.draft", 1, {})
    except SchemaViolation as exc:
        assert exc.code == "schema_validation_failed", exc.code
        assert isinstance(exc.errors, list) and exc.errors, exc.errors
    else:
        raise AssertionError("empty ai_content was accepted")

    return [
        "not_effective_detail(pending_review|rejected|expired) yields exactly {code, status}",
        "the 409 detail is asserted field by field, not just by status code",
        "the 422 body is keyed by code as well and carries a non-empty errors list",
    ]


def check_request_contract() -> list[str]:
    """Only the ten declared fields are accepted; no payload passthrough exists."""
    from pydantic import ValidationError

    from app.schemas import DraftEnqueueRequest

    fields = set(DraftEnqueueRequest.model_fields)
    expected = {
        "feature_code",
        "source_type",
        "source_id",
        "title",
        "ai_content",
        "schema_id",
        "schema_version",
        "gw_request_id",
        "drafter_id",
        "requested_level",
    }
    assert fields == expected, sorted(fields)
    assert "payload" not in fields, sorted(fields)

    body = {
        "feature_code": "review.queue",
        "source_type": "kb_article",
        "source_id": "kb-8842",
        "title": "Quarterly pricing page review",
        "ai_content": VALUES["ai_content"],
        "schema_id": "ai_review.draft",
        "schema_version": 1,
        "gw_request_id": "gw-request-fixed",
        "drafter_id": "drafter-7",
        "requested_level": "L1",
    }
    DraftEnqueueRequest(**body)
    try:
        DraftEnqueueRequest(**body, payload={"draft_id": "injected"})
    except ValidationError:
        pass
    else:
        raise AssertionError("undeclared payload field was accepted")

    return [
        "DraftEnqueueRequest declares exactly the ten request fields",
        "no payload/blob/user-session field is part of the request model",
        'an extra payload field is rejected by extra="forbid"',
    ]


CHECKS: list[tuple[str, Callable[[], list[str]]]] = [
    ("imports-without-env", check_imports_without_env),
    ("idempotent-insert-sql", check_insert_contract),
    ("outbox-table-sql", check_outbox_table_contract),
    ("ai-content-schema-gate", check_schema_gate),
    ("level-decisions", check_level_decisions),
    ("outbox-payload", check_outbox_payload),
    ("migration-graph", check_migration_graph),
    ("error-envelopes", check_error_envelopes),
    ("request-contract", check_request_contract),
]


def main() -> int:
    print("offline self-check: no database, no container runtime, no network")
    passed = 0
    failed = 0
    assertions = 0
    for number, (name, fn) in enumerate(CHECKS, start=1):
        print(f"[{number}/{len(CHECKS)}] {name}")
        try:
            facts = fn()
        except Exception as exc:  # noqa: BLE001 - the verdict must survive any failure
            failed += 1
            print(f"  FAIL {type(exc).__name__}: {exc}")
            traceback.print_exc(limit=2)
            continue
        for fact in facts:
            assertions += 1
            print(f"  ok  {fact}")
        passed += 1
        print("  PASS")
    print(
        f"SUMMARY: {len(CHECKS)} checks, {passed} passed, {failed} failed, {assertions} assertions"
    )
    if failed:
        print(f"RESULT: offline self-check failed ({failed} failed check(s))")
        return 1
    print("RESULT: offline self-check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
