"""At-least-once delivery, backoff and subscriber-side dedupe."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import text

from app.subscribers.reference_receiver import InMemoryDedupeStore, ReviewDraftReceiver
from app.workers.outbox_dispatcher import DeliveryError, dispatch_once
from tests.support import ENDPOINT


class RecordingSender:
    def __init__(self, failures: int = 0) -> None:
        self.sent: list[dict] = []
        self.failures = failures

    def send(self, envelope: dict) -> None:
        if self.failures:
            self.failures -= 1
            raise DeliveryError("subscriber unavailable")
        self.sent.append(envelope)


def _create_effective_draft(client, payload, gw_request_id: str = "gw-outbox-0001") -> str:
    response = client.post(ENDPOINT, json=payload(gw_request_id=gw_request_id))
    assert response.status_code == 201
    assert response.json()["status"] == "effective"
    return response.json()["draft_id"]


def test_dispatch_publishes_each_event_once(client, db, payload):
    draft_id = _create_effective_draft(client, payload)
    sender = RecordingSender()

    stats = dispatch_once(db, sender, batch_size=10)
    assert stats.claimed == 1
    assert stats.delivered == 1
    assert stats.failed == 0
    assert sender.sent[0]["draft_id"] == draft_id
    assert sender.sent[0]["event_type"] == "ai.draft.effective"

    row = db.execute(text("select published_at, attempt_count from ai_draft_events")).one()
    assert row.published_at is not None
    assert row.attempt_count == 0

    again = dispatch_once(db, sender, batch_size=10)
    assert again.claimed == 0
    assert len(sender.sent) == 1


def test_failed_delivery_is_retried_after_backoff(client, db, payload):
    _create_effective_draft(client, payload, gw_request_id="gw-outbox-0002")

    stats = dispatch_once(db, RecordingSender(failures=1), backoff_seconds=30)
    assert stats.failed == 1
    row = db.execute(
        text("select published_at, attempt_count, last_error, available_at from ai_draft_events")
    ).one()
    assert row.published_at is None
    assert row.attempt_count == 1
    assert "subscriber unavailable" in row.last_error
    assert row.available_at > datetime.now(UTC)

    blocked = dispatch_once(db, RecordingSender(), backoff_seconds=30)
    assert blocked.claimed == 0

    db.execute(text("update ai_draft_events set available_at = now() - interval '1 second'"))
    db.commit()
    sender = RecordingSender()
    retried = dispatch_once(db, sender, backoff_seconds=30)
    assert retried.delivered == 1
    assert len(sender.sent) == 1
    row = db.execute(text("select published_at, attempt_count from ai_draft_events")).one()
    assert row.published_at is not None
    assert row.attempt_count == 1


def test_receiver_dedupes_redelivered_events_by_draft_id():
    store = InMemoryDedupeStore()
    applied: list[dict] = []
    receiver = ReviewDraftReceiver(store, applied.append)
    envelope = {
        "event_id": "event-1",
        "event_type": "ai.draft.effective",
        "draft_id": "draft-77",
    }

    assert receiver.handle(envelope) == "processed"
    assert receiver.handle(envelope) == "duplicate"
    assert len(applied) == 1
    assert receiver.stats.processed == 1
    assert receiver.stats.duplicates == 1


def test_receiver_releases_the_claim_when_apply_fails():
    store = InMemoryDedupeStore()
    attempts: list[str] = []

    def flaky_apply(envelope: dict) -> None:
        attempts.append(envelope["draft_id"])
        if len(attempts) == 1:
            raise RuntimeError("projection write failed")

    receiver = ReviewDraftReceiver(store, flaky_apply)
    envelope = {"draft_id": "draft-88", "event_type": "ai.draft.effective"}

    try:
        receiver.handle(envelope)
    except RuntimeError:
        pass
    else:
        raise AssertionError("the first delivery should have raised")

    assert receiver.handle(envelope) == "processed"
    assert receiver.stats.processed == 1


def test_html_sender_reports_non_2xx_as_delivery_error():
    import httpx

    from app.workers.outbox_dispatcher import HttpEventSender

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"status": "unavailable"})

    sender = HttpEventSender(
        "https://subscriber.example/hooks", transport=httpx.MockTransport(handler)
    )
    try:
        sender.send({"event_id": "e-1", "event_type": "ai.draft.effective", "draft_id": "d-1"})
    except DeliveryError as exc:
        assert "503" in str(exc)
    else:
        raise AssertionError("a 503 must be a delivery error")


def test_html_sender_posts_the_envelope():
    import httpx

    from app.workers.outbox_dispatcher import HttpEventSender

    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(202)

    sender = HttpEventSender(
        "https://subscriber.example/hooks", transport=httpx.MockTransport(handler)
    )
    sender.send({"event_id": "e-2", "event_type": "ai.draft.expired", "draft_id": "d-2"})

    assert len(captured) == 1
    assert captured[0].headers["X-Event-Type"] == "ai.draft.expired"
    assert b"d-2" in captured[0].content
