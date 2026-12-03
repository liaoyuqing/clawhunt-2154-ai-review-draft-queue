"""Level state machine: requested_level -> final_level -> draft status.

The caller only requests a level. The platform floor raises it, and the draft is
auto-effective only when the resulting level is within the feature policy and the
structured output carries enough confidence. Everything else waits for a human.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

LEVEL_RANK = {"L1": 1, "L2": 2, "L3": 3}


@dataclass(frozen=True)
class FeaturePolicy:
    min_level: str
    auto_effective_up_to: str | None
    confidence_floor: float


DEFAULT_POLICY = FeaturePolicy(min_level="L1", auto_effective_up_to="L1", confidence_floor=0.60)

FEATURE_POLICIES: dict[str, FeaturePolicy] = {
    "review.queue": FeaturePolicy(min_level="L1", auto_effective_up_to="L1", confidence_floor=0.60),
    "review.digest": FeaturePolicy(
        min_level="L1", auto_effective_up_to="L2", confidence_floor=0.70
    ),
    "review.sop_draft": FeaturePolicy(
        min_level="L2", auto_effective_up_to="L2", confidence_floor=0.75
    ),
    "review.contract_note": FeaturePolicy(
        min_level="L3", auto_effective_up_to=None, confidence_floor=0.90
    ),
}


@dataclass(frozen=True)
class LevelDecision:
    final_level: str
    status: str
    reason: str


def confidence_of(ai_content: Mapping[str, Any]) -> float | None:
    value = ai_content.get("confidence")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def decide(feature_code: str, requested_level: str, ai_content: Mapping[str, Any]) -> LevelDecision:
    policy = FEATURE_POLICIES.get(feature_code, DEFAULT_POLICY)
    final_level = requested_level
    if LEVEL_RANK[final_level] < LEVEL_RANK[policy.min_level]:
        final_level = policy.min_level
    if policy.auto_effective_up_to is None:
        return LevelDecision(final_level, "pending_review", "human_review_required")
    if LEVEL_RANK[final_level] > LEVEL_RANK[policy.auto_effective_up_to]:
        return LevelDecision(final_level, "pending_review", "level_above_auto_threshold")
    confidence = confidence_of(ai_content)
    if confidence is None:
        return LevelDecision(final_level, "pending_review", "confidence_missing")
    if confidence < policy.confidence_floor:
        return LevelDecision(final_level, "pending_review", "confidence_below_floor")
    return LevelDecision(final_level, "effective", "auto_effective")
