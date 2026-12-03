"""AC1: the same gw_request_id submitted twice yields one draft and one draft_id."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from tests.support import ENDPOINT, TEST_TOKEN, build_payload, count_rows


def test_second_submit_returns_the_same_draft_id(client, db, payload):
    body = payload(gw_request_id="gw-ac1-0001")
    first = client.post(ENDPOINT, json=body)
    second = client.post(ENDPOINT, json=body)

    assert first.status_code == 201
    assert second.status_code == 200
    assert first.json()["draft_id"] == second.json()["draft_id"]
    assert first.json()["idempotent_replay"] is False
    assert second.json()["idempotent_replay"] is True
    assert count_rows(db, "drafts") == 1
    assert count_rows(db, "ai_draft_events") == 1


def test_replay_does_not_add_a_second_event(client, db, payload):
    body = payload(gw_request_id="gw-ac1-0002")
    client.post(ENDPOINT, json=body)
    client.post(ENDPOINT, json=body)
    client.post(ENDPOINT, json=body)

    assert count_rows(db, "drafts") == 1
    assert count_rows(db, "ai_draft_events") == 1
    event = db.execute(text("select draft_id from ai_draft_events")).one()
    draft = db.execute(text("select id from drafts")).one()
    assert str(event.draft_id) == str(draft.id)


def test_insert_statement_uses_on_conflict_do_nothing():
    """The duplicate is resolved by the unique index, not by a savepoint."""
    from app.services.drafts import build_insert_statement

    compiled = str(
        build_insert_statement({"gw_request_id": "gw-ac1-sql"}).compile(
            dialect=postgresql.dialect()
        )
    ).upper()
    assert "ON CONFLICT (GW_REQUEST_ID) DO NOTHING" in compiled
    assert "RETURNING" in compiled
    assert "SAVEPOINT" not in compiled


def test_replay_keeps_the_transaction_usable(db, payload):
    """A conflicting insert must not abort the surrounding transaction."""
    from app.schemas import DraftEnqueueRequest
    from app.services import drafts as draft_service

    request = DraftEnqueueRequest(**payload(gw_request_id="gw-ac1-usable"))

    with db.begin():
        created = draft_service.enqueue_draft(db, request)
        replayed = draft_service.enqueue_draft(db, request)
        assert created.created is True
        assert replayed.created is False
        assert replayed.draft.id == created.draft.id

    assert count_rows(db, "drafts") == 1


def test_failure_after_insert_rolls_the_row_back_and_the_retry_succeeds(db, payload):
    """No savepoint means a later failure rolls back the insert with everything else."""
    from app.schemas import DraftEnqueueRequest
    from app.services import drafts as draft_service

    request = DraftEnqueueRequest(**payload(gw_request_id="gw-ac1-retry"))

    with pytest.raises(RuntimeError, match="simulated crash"):
        with db.begin():
            draft_service.enqueue_draft(db, request)
            raise RuntimeError("simulated crash after the insert")

    assert count_rows(db, "drafts") == 0

    db.rollback()  # the count above opened a read transaction; close it first
    with db.begin():
        retried = draft_service.enqueue_draft(db, request)
    assert retried.created is True
    assert count_rows(db, "drafts") == 1


def test_distinct_request_ids_create_distinct_drafts(client, db, payload):
    client.post(ENDPOINT, json=payload(gw_request_id="gw-ac1-0003"))
    client.post(ENDPOINT, json=payload(gw_request_id="gw-ac1-0004"))
    assert count_rows(db, "drafts") == 2
    assert count_rows(db, "ai_draft_events") == 2


def test_unique_index_is_present_and_enforced_by_postgres(db):
    index_rows = db.execute(
        text(
            "select indexname from pg_indexes where tablename = 'drafts' "
            "and indexname = 'uq_drafts_gw_request_id'"
        )
    ).all()
    assert [row.indexname for row in index_rows] == ["uq_drafts_gw_request_id"]

    insert_sql = text(
        "insert into drafts (id, feature_code, source_type, source_id, title, ai_content, "
        "schema_id, schema_version, gw_request_id, drafter_id, requested_level, final_level, "
        "status, level_reason) values (gen_random_uuid(), :feature, :stype, :sid, :title, "
        "'{}'::jsonb, :schema_id, 1, :gw, :drafter, 'L1', 'L1', 'pending_review', 'auto_effective')"
    )
    params = {
        "feature": "review.queue",
        "stype": "review_task",
        "sid": "task-1",
        "title": "first row",
        "schema_id": "ai_review.draft",
        "gw": "gw-ac1-index",
        "drafter": "drafter-1",
    }
    db.execute(insert_sql, params)
    db.commit()
    with pytest.raises(IntegrityError):
        db.execute(insert_sql, {**params, "title": "second row"})
        db.commit()
    db.rollback()
    assert count_rows(db, "drafts") == 1


def test_parallel_submits_still_create_one_draft(prepared_database, db):
    body = build_payload(gw_request_id="gw-ac1-parallel")
    from app.main import app

    def submit(_: int) -> tuple[int, str]:
        with TestClient(app) as worker_client:
            worker_client.headers.update({"X-Service-Token": TEST_TOKEN})
            response = worker_client.post(ENDPOINT, json=body)
            return response.status_code, response.json()["draft_id"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(submit, range(6)))

    statuses = [status for status, _ in results]
    draft_ids = {draft_id for _, draft_id in results}
    assert set(statuses) <= {200, 201}
    assert len(draft_ids) == 1
    assert count_rows(db, "drafts") == 1
    assert count_rows(db, "ai_draft_events") == 1
