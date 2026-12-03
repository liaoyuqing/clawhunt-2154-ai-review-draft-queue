"""Unit tests for the level state machine behind the final_level response field."""

from __future__ import annotations

import pytest

from app.services.levels import decide


@pytest.mark.parametrize(
    ("feature_code", "requested", "confidence", "final_level", "status", "reason"),
    [
        ("review.queue", "L1", 0.92, "L1", "effective", "auto_effective"),
        ("review.queue", "L3", 0.92, "L3", "pending_review", "level_above_auto_threshold"),
        ("review.digest", "L2", 0.80, "L2", "effective", "auto_effective"),
        ("review.sop_draft", "L1", 0.80, "L2", "effective", "auto_effective"),
        ("review.sop_draft", "L2", 0.40, "L2", "pending_review", "confidence_below_floor"),
        ("review.contract_note", "L1", 0.99, "L3", "pending_review", "human_review_required"),
        ("review.unknown_feature", "L1", 0.70, "L1", "effective", "auto_effective"),
    ],
)
def test_level_decision(feature_code, requested, confidence, final_level, status, reason):
    decision = decide(feature_code, requested, {"confidence": confidence})
    assert decision.final_level == final_level
    assert decision.status == status
    assert decision.reason == reason


def test_missing_confidence_never_auto_activates():
    decision = decide("review.queue", "L1", {"summary": "no confidence field"})
    assert decision.status == "pending_review"
    assert decision.reason == "confidence_missing"


def test_requested_level_is_never_downgraded():
    decision = decide("review.queue", "L2", {"confidence": 0.99})
    assert decision.final_level == "L2"
    assert decision.status == "pending_review"
