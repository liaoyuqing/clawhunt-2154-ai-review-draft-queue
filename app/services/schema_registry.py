"""Structured-output schemas for ai_content and the validator used before enqueue.

A draft is rejected with HTTP 422 unless ai_content validates against the exact
(schema_id, schema_version) pair the caller names. The registry is intentionally
explicit: an unknown pair is a contract error, not a silent pass.
"""

from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

SCHEMA_REGISTRY: dict[tuple[str, int], dict[str, Any]] = {}


def _register(schema_id: str, version: int, schema: dict[str, Any]) -> None:
    SCHEMA_REGISTRY[(schema_id, version)] = schema


def _object(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "additionalProperties": False,
        "required": required,
        "properties": properties,
    }


_CONFIDENCE = {"type": "number", "minimum": 0, "maximum": 1}
_SUMMARY = {"type": "string", "minLength": 20, "maxLength": 2000}
_BULLETS = {
    "type": "array",
    "minItems": 2,
    "maxItems": 10,
    "items": {"type": "string", "minLength": 5, "maxLength": 200},
}

_register(
    "ai_review.draft",
    1,
    _object(
        {
            "summary": _SUMMARY,
            "bullets": _BULLETS,
            "confidence": _CONFIDENCE,
            "risk_tags": {
                "type": "array",
                "maxItems": 4,
                "items": {"enum": ["pricing", "contract", "privacy", "technical"]},
            },
        },
        ["summary", "bullets", "confidence"],
    ),
)

_register(
    "ai_review.draft",
    2,
    _object(
        {
            "summary": _SUMMARY,
            "bullets": _BULLETS,
            "confidence": _CONFIDENCE,
            "sources": {
                "type": "array",
                "minItems": 1,
                "maxItems": 8,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["kind", "ref"],
                    "properties": {
                        "kind": {"enum": ["kb", "crm", "ticket"]},
                        "ref": {"type": "string", "minLength": 1, "maxLength": 128},
                    },
                },
            },
        },
        ["summary", "bullets", "confidence", "sources"],
    ),
)

_register(
    "ai_review.summary",
    1,
    _object(
        {
            "headline": {"type": "string", "minLength": 8, "maxLength": 160},
            "body": {"type": "string", "minLength": 40, "maxLength": 4000},
            "confidence": _CONFIDENCE,
            "highlights": {"type": "array", "maxItems": 6, "items": {"type": "string"}},
        },
        ["headline", "body", "confidence"],
    ),
)


class SchemaViolation(Exception):
    """Raised when ai_content cannot be accepted for the named schema."""

    def __init__(self, code: str, message: str, errors: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.errors = errors or []


def _describe(error: ValidationError) -> dict[str, Any]:
    path = "/".join(str(part) for part in error.absolute_path) or "(root)"
    return {"path": path, "validator": str(error.validator), "reason": error.message}


def supported_schemas() -> list[dict[str, Any]]:
    return [
        {"schema_id": schema_id, "schema_version": version}
        for (schema_id, version) in sorted(SCHEMA_REGISTRY)
    ]


def validate_ai_content(schema_id: str, schema_version: int, ai_content: dict[str, Any]) -> None:
    """Validate ai_content, raising SchemaViolation with a machine-readable code."""
    schema = SCHEMA_REGISTRY.get((schema_id, schema_version))
    if schema is None:
        known_ids = sorted({key[0] for key in SCHEMA_REGISTRY})
        if schema_id not in known_ids:
            raise SchemaViolation(
                "schema_not_found",
                f"unknown schema_id: {schema_id}",
                [{"path": "(root)", "validator": "schema_id", "reason": "not registered"}],
            )
        versions = sorted(version for (sid, version) in SCHEMA_REGISTRY if sid == schema_id)
        raise SchemaViolation(
            "schema_version_not_found",
            f"unknown schema_version {schema_version} for {schema_id}; supported: {versions}",
            [{"path": "(root)", "validator": "schema_version", "reason": "not registered"}],
        )
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(ai_content), key=lambda item: list(item.absolute_path))
    if errors:
        raise SchemaViolation(
            "schema_validation_failed",
            "ai_content does not match the named structured-output schema",
            [_describe(error) for error in errors[:20]],
        )
