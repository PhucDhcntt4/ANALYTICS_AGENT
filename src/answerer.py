"""Dùng Gemini diễn giải kết quả BigQuery thành câu trả lời."""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ConfigDict

from .ai_provider import (
    close_ai_client,
    create_ai_client,
    generate_structured,
)
from .config import load_settings
from .sql_plan import SQLPlan
from .prompt_loader import load_prompt
from .semantic import catalog


class AnalysisAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str
    limitations: list[str]


_MEASURE_HINTS = (
    "revenue",
    "doanh_thu",
    "amount",
    "thanh_tien",
    "monetary",
    "tong_tien",
    "sales_value",
)
_MEASURE_EXCLUSIONS = (
    "count",
    "quantity",
    "qty",
    "rate",
    "ratio",
    "percent",
    "pct",
    "point",
    "year",
    "month",
    "day",
)
_PHONE_HINTS = {"phone", "so_dien_thoai", "dien_thoai", "mobile"}
_DATE_HINTS = {"date", "ngay", "time", "timestamp", "datetime", "period", "month"}


def _normalized_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", str(value).strip().lower())


def _is_missing(value: Any) -> bool:
    return value is None or (
        isinstance(value, str)
        and value.strip().lower() in {"", "null", "none", "nan"}
    )


def _decimal_value(value: Any) -> Decimal | None:
    if _is_missing(value) or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not number.is_finite():
        return None
    return number


def _json_number(value: Decimal) -> int | float | str:
    """Giữ độ chính xác số tiền nhưng tạo payload dễ đọc cho LLM."""

    if value == value.to_integral_value():
        return int(value)
    return format(value, "f")


def _build_result_profile(
    rows: list[dict[str, Any]],
    columns: list[str],
    *,
    truncated: bool,
) -> dict[str, Any]:
    """Tính thống kê chắc chắn trên toàn bộ kết quả trước khi gọi LLM.

    Profile chỉ tổng hợp các cột tiền/doanh thu nhận diện rõ ràng. Những cột
    định danh, số lượng và tỷ lệ không được cộng tùy tiện.
    """

    profile: dict[str, Any] = {
        "row_count": len(rows),
        "contains_all_loaded_rows": not truncated,
    }

    normalized = {
        column: _normalized_name(column)
        for column in columns
    }

    phone_column = next(
        (
            column
            for column, name in normalized.items()
            if name in _PHONE_HINTS or name.endswith("_phone")
        ),
        None,
    )
    if phone_column is not None:
        present = sum(
            not _is_missing(row.get(phone_column))
            for row in rows
        )
        profile["phone_completeness"] = {
            "column": phone_column,
            "present_rows": present,
            "missing_rows": len(rows) - present,
        }

    measures: list[dict[str, Any]] = []
    for column, name in normalized.items():
        if not any(hint in name for hint in _MEASURE_HINTS):
            continue
        if any(exclusion in name for exclusion in _MEASURE_EXCLUSIONS):
            continue

        values = [
            number
            for row in rows
            if (number := _decimal_value(row.get(column))) is not None
        ]
        if not values:
            continue
        measures.append(
            {
                "column": column,
                "non_null_rows": len(values),
                "sum": _json_number(sum(values, Decimal(0))),
                "minimum": _json_number(min(values)),
                "maximum": _json_number(max(values)),
            }
        )
    if measures:
        profile["measure_summaries"] = measures[:12]

    date_ranges: list[dict[str, Any]] = []
    for column, name in normalized.items():
        name_parts = set(name.split("_"))
        if name_parts.isdisjoint(_DATE_HINTS):
            continue
        values = [
            str(row.get(column))
            for row in rows
            if not _is_missing(row.get(column))
        ]
        if not values:
            continue
        date_ranges.append(
            {
                "column": column,
                "minimum": min(values),
                "maximum": max(values),
            }
        )
    if date_ranges:
        profile["date_ranges"] = date_ranges[:8]

    return profile


def explain_result(
    question: str,
    plan: SQLPlan,
    data: dict[str, Any],
    *,
    ai_client: Any | None = None,
) -> AnalysisAnswer:
    """Giải thích kết quả phân tích; không thực thi SQL."""

    rows = data.get("rows", [])

    if not rows:
        raise ValueError(
            "Không được gọi Answerer khi truy vấn không có dữ liệu"
        )

    # Giao diện có thể nhận toàn bộ kết quả để phân trang, nhưng
    # không gửi hàng nghìn dòng sang LLM. Answerer chỉ nhận mẫu
    # cùng tổng số dòng và không được suy ra min/max toàn cục từ mẫu.
    # Do not send direct identifiers / phone to the AI provider. Presence
    # statistics are computed from raw rows before redaction.
    sensitive = {str(c.get('name')) for c in data.get('column_metadata', []) if c.get('source_field') in {'customers.id','customers.phone'}}
    answer_rows = [{k: ('[redacted]' if v is not None else None) if k in sensitive or _normalized_name(k) in _PHONE_HINTS or _normalized_name(k) in {'id','customer_id','ma_khach','ma_khach_hang'} else v for k,v in row.items()} for row in rows[:50]]
    columns = data.get("columns", [])
    if not columns:
        columns = list(rows[0])
    result_profile = _build_result_profile(
        rows,
        columns,
        truncated=bool(data.get("truncated", False)),
    )

    settings = load_settings()

    business = catalog()["business"]

    payload = {
        "question": question,
        "planned_sql": plan.sql,
        "parameters": [{"name": parameter.name, "data_type": parameter.data_type} for parameter in plan.parameters],
        "plan_explanation": plan.explanation,
        "columns": columns,
        "rows": answer_rows,
        "result_profile": result_profile,
        "result_row_count": len(rows),
        "sample_row_count": len(answer_rows),
        "sample_is_partial": len(rows) > len(answer_rows),
        "truncated": data.get("truncated", False),
        "currency": business["currency"],
        "timezone": business["timezone"],
        "paid_only_source": business.get("paid_only_source", False),
        "business_notes": business.get("notes", []),
    }

    instructions = load_prompt("result_answerer.txt")

    ai_handle = create_ai_client(
        settings,
        injected_client=ai_client,
    )

    try:
        answer = generate_structured(
            ai_handle,
            instructions=instructions,
            contents=json.dumps(
                payload,
                ensure_ascii=False,
                default=str,
            ),
            output_model=AnalysisAnswer,
        )

        if not answer.answer.strip():
            raise ValueError(
                "Gemini trả về câu trả lời rỗng"
            )

        return answer

    finally:
        close_ai_client(ai_handle)
