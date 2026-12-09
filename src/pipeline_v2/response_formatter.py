"""Deterministic responses for simple scalar queries."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from ..adaptive_contract import Review


_INSIGHT_TERMS = (
    "phân tích", "nhận xét", "đánh giá", "xu hướng", "điểm nổi bật",
    "giải thích", "đề xuất", "tại sao", "insight", "trend", "recommend",
)


def wants_narrative(question: str) -> bool:
    folded = question.casefold()
    return any(term in folded for term in _INSIGHT_TERMS)


def _number(value) -> str:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return str(value)
    if number == number.to_integral_value():
        return f"{int(number):,}".replace(",", ".")
    rendered = f"{number:,.4f}".rstrip("0").rstrip(".")
    return rendered.replace(",", "_").replace(".", ",").replace("_", ".")


def format_simple_scalar(question: str, review: Review, result: dict) -> str | None:
    if wants_narrative(question) or result.get("truncated"):
        return None
    rows = result.get("rows", [])
    if len(rows) != 1 or len(rows[0]) != 1 or len(review.columns) != 1:
        return None
    column = review.columns[0]
    value = rows[0].get(column.name)
    if value is None:
        return None
    rendered = _number(value)
    if column.semantic_type == "currency":
        rendered += " VND"
    elif column.semantic_type == "percentage":
        rendered += "%"
    return f"**Kết quả:** **{rendered}**."
