"""Reference subscriber for ai_draft_events deliveries.

The queue delivers at least once, so the subscriber must be idempotent. This
module keeps a claim set keyed by draft_id: the first envelope for a draft is
applied, a redelivery of the same draft is counted as a duplicate and dropped.
A draft produces at most one terminal event (effective, rejected or expired),
which is why draft_id alone is a safe dedupe key.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

Outcome = Literal["processed", "duplicate"]


class DedupeStore(Protocol):
    def claim(self, draft_id: str) -> bool: ...

    def release(self, draft_id: str) -> None: ...


class InMemoryDedupeStore:
    """Process-local store; production subscribers should use a unique index."""

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def claim(self, draft_id: str) -> bool:
        if draft_id in self._seen:
            return False
        self._seen.add(draft_id)
        return True

    def release(self, draft_id: str) -> None:
        self._seen.discard(draft_id)


@dataclass
class ReceiverStats:
    processed: int = 0
    duplicates: int = 0


class ReviewDraftReceiver:
    """Applies a draft event to the subscriber projection exactly once per draft."""

    def __init__(
        self,
        store: DedupeStore,
        apply: Callable[[dict[str, Any]], None],
    ) -> None:
        self._store = store
        self._apply = apply
        self.stats = ReceiverStats()

    def handle(self, envelope: dict[str, Any]) -> Outcome:
        draft_id = str(envelope.get("draft_id") or "")
        if not draft_id:
            raise ValueError("envelope without draft_id")
        if not self._store.claim(draft_id):
            self.stats.duplicates += 1
            return "duplicate"
        try:
            self._apply(envelope)
        except Exception:
            self._store.release(draft_id)
            raise
        self.stats.processed += 1
        return "processed"
