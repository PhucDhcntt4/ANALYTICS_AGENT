"""Deterministic risk policy; prompts do not decide verification coverage."""

from __future__ import annotations

import re

from ..adaptive_contract import Review
from .contracts import RiskAssessment, UnifiedQueryPlan


_HIGH_RISK_METHODS = {
    "aov",
    "cohort",
    "contribution",
    "first_event",
    "first_purchase",
    "growth",
    "last_event",
    "last_purchase",
    "retention",
    "rfm",
    "share",
}


def _method_is_high_risk(method: str) -> bool:
    folded = method.casefold().replace("-", "_").replace(" ", "_")
    return any(token in folded for token in _HIGH_RISK_METHODS)


def assess_risk(
    plan: UnifiedQueryPlan,
    review: Review,
    sql: str,
    result: dict,
    *,
    grouped_limit: int,
) -> RiskAssessment:
    score = 0
    reasons: list[str] = []
    upper = sql.upper()

    if _method_is_high_risk(plan.method):
        score += 3
        reasons.append("high-risk analytical method")
    if re.search(r"\b(OVER|QUALIFY|NTILE|CUME_DIST|PERCENT_RANK|LAG|LEAD)\b", upper):
        score += 2
        reasons.append("window calculation")
    if upper.count(" JOIN ") > 1:
        score += 2
        reasons.append("multiple joins")
    if re.search(r"\b(NOT\s+EXISTS|EXCEPT\s+DISTINCT|ANTI\s+JOIN)\b", upper):
        score += 2
        reasons.append("population exclusion")
    if re.search(r"\b(SAFE_DIVIDE|NULLIF)\s*\(|(?<![*/])/([^/*]|$)", upper):
        score += 2
        reasons.append("ratio or denominator")
    if len(review.checks) >= 3:
        score += 1
        reasons.append("multiple result invariants")

    high = score >= 3
    rows = result.get("rows", [])
    grouped = bool(
        high
        and grouped_limit
        and review.grain
        and not result.get("truncated")
        and len(rows) <= grouped_limit
    )
    scalar = high and not grouped and len(rows) == 1
    return RiskAssessment(
        level="high" if high else "low",
        score=score,
        reasons=reasons,
        verification_mode="grouped" if grouped else "scalar" if scalar else "none",
    )
