"""Service credential check for internal calls.

The expected token lives in the REVIEW_SERVICE_TOKEN environment variable and is
compared in constant time. Callers present it in the X-Service-Token header.
There is no default credential: a server without REVIEW_SERVICE_TOKEN answers
503 instead of accepting a well-known value, and the start-up gate in
application.config refuses to start such a process at all.
"""

from __future__ import annotations

import hmac

from fastapi import Header, HTTPException

from app.config import get_settings


def verify_service_token(x_service_token: str | None = Header(default=None)) -> str:
    settings = get_settings()
    if not settings.auth_configured:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "service_token_not_configured",
                "message": "REVIEW_SERVICE_TOKEN is not set on the server",
            },
        )
    supplied = x_service_token or ""
    if not supplied or not hmac.compare_digest(supplied, settings.service_token):
        raise HTTPException(status_code=401, detail={"code": "invalid_service_token"})
    return "service"
