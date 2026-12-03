"""ASGI entrypoint for the internal AI review draft queue.

The service exposes internal endpoints only; it is not a delivery channel and
never sends a draft anywhere by itself.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.review_drafts import router as review_drafts_router
from app.config import validate_runtime_config


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Fail fast: missing DATABASE_URL or REVIEW_SERVICE_TOKEN aborts start-up."""
    validate_runtime_config()
    yield


app = FastAPI(
    title="AI Review Draft Queue",
    version="1.0.0",
    description=(
        "Internal draft enqueue API, gw_request_id idempotency, level state machine "
        "and ai_draft_events outbox for the model gateway review queue."
    ),
    lifespan=lifespan,
)
app.include_router(review_drafts_router)


@app.get("/healthz", tags=["ops"])
def healthz() -> dict[str, str]:
    return {"status": "ok"}
