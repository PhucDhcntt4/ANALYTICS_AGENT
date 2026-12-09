"""Deterministic clarification checks for materially ambiguous time scopes.

The gate intentionally stays small.  It does not try to understand arbitrary
natural language or generate SQL; it only blocks a few high-impact ambiguity
classes where silently choosing a scope changes the result materially.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata
from typing import Any


@dataclass(frozen=True)
class ClarificationDecision:
    question: str
    reasons: tuple[str, ...]


def _fold(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value or "")
    return "".join(
        character
        for character in normalized
        if not unicodedata.combining(character)
    ).casefold()


def _clauses(text: str) -> list[str]:
    # Commas and contrast conjunctions usually delimit independent business
    # scopes in Vietnamese analytical requests.
    return [
        part.strip()
        for part in re.split(r"[,;.!?]|\bnhung\b|\btrong khi\b", _fold(text))
        if part.strip()
    ]


def _has_explicit_scope(clause: str) -> bool:
    return bool(
        re.search(r"\b(?:19|20)\d{2}\b", clause)
        or re.search(r"\b(?:ngay|thang|quy|nam)\s+\d{1,2}(?:/\d{2,4})?\b", clause)
        or any(
            phrase in clause
            for phrase in (
                "toan bo lich su",
                "suot lich su",
                "tu truoc den nay",
                "den hien tai",
                "du lieu hien co",
                "tinh den",
                "tai ngay",
                "tai thoi diem",
                "trong ky",
                "cung ky",
            )
        )
    )


def _is_clarification_followup(history: list[dict[str, Any]] | None) -> bool:
    if not history:
        return False
    last = history[-1]
    return (
        str(last.get("role", "")).casefold() == "assistant"
        and str(last.get("status", "")).casefold() == "clarify"
    )


def detect_material_ambiguity(
    question: str,
    *,
    history: list[dict[str, Any]] | None = None,
) -> ClarificationDecision | None:
    """Return one concise clarification for unresolved cross-period scopes.

    A single year elsewhere in a sentence often naturally scopes a metric.
    Ambiguity becomes material when the request contains multiple years and a
    threshold metric or first/last event clause has no scope of its own.
    """

    if _is_clarification_followup(history):
        return None

    folded = _fold(question)
    years = set(re.findall(r"\b(?:19|20)\d{2}\b", folded))
    if len(years) < 2:
        return None

    clauses = _clauses(question)
    revenue_scope_missing = False
    latest_scope_missing = False

    threshold_pattern = re.compile(
        r"\b(?:tren|duoi|it nhat|toi thieu|toi da|khong duoi|khong qua|vuot)\b|[<>]=?"
    )
    for clause in clauses:
        if (
            any(term in clause for term in ("doanh thu", "revenue", "sales amount"))
            and threshold_pattern.search(clause)
            and not _has_explicit_scope(clause)
        ):
            revenue_scope_missing = True

        if (
            any(
                term in clause
                for term in (
                    "lan mua gan nhat",
                    "giao dich gan nhat",
                    "don gan nhat",
                    "last purchase",
                    "latest purchase",
                    "last transaction",
                )
            )
            and not _has_explicit_scope(clause)
        ):
            latest_scope_missing = True

    if not revenue_scope_missing and not latest_scope_missing:
        return None

    reasons: list[str] = []
    parts: list[str] = []
    if revenue_scope_missing:
        reasons.append("metric_threshold_without_time_scope")
        parts.append("doanh thu theo kỳ nào")
    if latest_scope_missing:
        reasons.append("latest_event_without_as_of_scope")
        parts.append("lần mua gần nhất được xét đến thời điểm nào")

    joined = " và ".join(parts)
    return ClarificationDecision(
        question=(
            f"Bạn muốn {joined}? "
            "Vui lòng nêu rõ phạm vi để hệ thống không tự chọn cách hiểu làm thay đổi kết quả."
        ),
        reasons=tuple(reasons),
    )
