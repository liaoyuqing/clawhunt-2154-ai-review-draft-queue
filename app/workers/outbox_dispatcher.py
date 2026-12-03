"""At-least-once outbox delivery worker.

One run claims unpublished ai_draft_events rows with FOR UPDATE SKIP LOCKED, posts
the stored envelope to the subscriber webhook, then marks the row published. A
failed delivery stays unpublished, increments attempt_count and pushes
available_at forward with exponential backoff. Because a crash between the HTTP
call and the commit redelivers the same event, subscribers must dedupe by
draft_id; app.subscribers.reference_receiver shows one way to do that.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_session_factory
from app.models import AiDraftEvent

log = logging.getLogger("app.outbox")


class DeliveryError(RuntimeError):
    """The subscriber did not accept the envelope."""


class EventSender(Protocol):
    def send(self, envelope: dict[str, Any]) -> None: ...


class HttpEventSender:
    """POSTs the stored envelope as JSON to the configured subscriber webhook."""

    def __init__(
        self,
        url: str,
        timeout: float = 5.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._url = url
        self._timeout = timeout
        self._transport = transport

    def send(self, envelope: dict[str, Any]) -> None:
        headers = {
            "X-Event-Source": "ai-review-draft-queue",
            "X-Event-Id": str(envelope.get("event_id", "")),
            "X-Event-Type": str(envelope.get("event_type", "")),
        }
        with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
            response = client.post(self._url, json=envelope, headers=headers)
        if response.status_code < 200 or response.status_code >= 300:
            raise DeliveryError(f"subscriber answered {response.status_code}")


@dataclass
class DispatchStats:
    claimed: int = 0
    delivered: int = 0
    failed: int = 0


def dispatch_once(
    session: Session,
    sender: EventSender,
    batch_size: int = 50,
    max_attempts: int = 8,
    backoff_seconds: int = 5,
    now: datetime | None = None,
) -> DispatchStats:
    moment = now or datetime.now(UTC)
    statement = (
        select(AiDraftEvent)
        .where(
            AiDraftEvent.published_at.is_(None),
            AiDraftEvent.attempt_count < max_attempts,
            AiDraftEvent.available_at <= moment,
        )
        .order_by(AiDraftEvent.created_at)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    events = list(session.execute(statement).scalars())
    stats = DispatchStats(claimed=len(events))
    for event in events:
        try:
            sender.send(dict(event.payload))
        except DeliveryError as exc:
            event.attempt_count += 1
            event.last_error = str(exc)[:500]
            delay = backoff_seconds * (2 ** (event.attempt_count - 1))
            event.available_at = moment + timedelta(seconds=delay)
            stats.failed += 1
            log.warning("delivery failed for event %s: %s", event.id, exc)
        else:
            event.published_at = moment
            event.last_error = None
            stats.delivered += 1
    session.commit()
    return stats


def run_once(limit: int | None = None) -> DispatchStats:
    settings = get_settings()
    if not settings.subscriber_url:
        raise RuntimeError("OUTBOX_SUBSCRIBER_URL is not set")
    sender = HttpEventSender(settings.subscriber_url)
    session = get_session_factory()()
    try:
        return dispatch_once(
            session,
            sender,
            batch_size=limit or settings.outbox_batch_size,
            max_attempts=settings.outbox_max_attempts,
            backoff_seconds=settings.outbox_backoff_seconds,
        )
    finally:
        session.close()


def run_forever(interval: float, limit: int | None = None) -> None:
    while True:
        stats = run_once(limit)
        log.info(
            "dispatch claimed=%s delivered=%s failed=%s",
            stats.claimed,
            stats.delivered,
            stats.failed,
        )
        if stats.claimed == 0:
            time.sleep(interval)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deliver ai_draft_events to the subscriber")
    parser.add_argument("--once", action="store_true", help="run a single batch and exit")
    parser.add_argument("--loop", action="store_true", help="keep polling")
    parser.add_argument("--interval", type=float, default=5.0, help="seconds between empty polls")
    parser.add_argument("--limit", type=int, default=None, help="max events per batch")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    try:
        if args.loop:
            run_forever(args.interval, args.limit)
            return 0
        stats = run_once(args.limit)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"claimed={stats.claimed} delivered={stats.delivered} failed={stats.failed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
