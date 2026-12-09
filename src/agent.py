"""Entrypoint duy nhất của Analytics Agent chạy Pipeline v2."""

from __future__ import annotations

import logging
import time
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from .answerer import explain_result
from .conversation_store import conversation_store
from .pipeline_v2.runtime import ask_v2
from .semantic import catalog
from .sql_plan import SQLParameter
from .tools import execute_readonly_sql


log = logging.getLogger(__name__)


def _parse_parameters(parameters: list[SQLParameter]) -> dict[str, Any]:
    """Chuyển parameter có kiểu trong SQLPlan thành giá trị Python."""

    if len(parameters) > 10_000:
        raise ValueError("SQL plan có quá nhiều parameters")

    values: dict[str, Any] = {}
    timezone = ZoneInfo(catalog()["business"]["timezone"])

    for parameter in parameters:
        if parameter.name in values:
            raise ValueError(f"Parameter bị trùng: {parameter.name}")

        value = parameter.value
        data_type = parameter.data_type
        if data_type == "string":
            parsed_value: Any = value
        elif data_type == "integer":
            parsed_value = int(value)
        elif data_type == "decimal":
            parsed_value = Decimal(value)
        elif data_type == "date":
            parsed_value = date.fromisoformat(value)
        elif data_type == "datetime":
            parsed_value = datetime.fromisoformat(value)
            if parsed_value.tzinfo is not None:
                parsed_value = parsed_value.astimezone(timezone).replace(
                    tzinfo=None
                )
        elif data_type == "timestamp":
            normalized = value.strip()
            if normalized.endswith("Z"):
                normalized = normalized[:-1] + "+00:00"
            parsed_value = datetime.fromisoformat(normalized)
            if parsed_value.tzinfo is None:
                parsed_value = parsed_value.replace(tzinfo=timezone)
        elif data_type == "boolean":
            normalized = value.strip().lower()
            if normalized not in {"true", "false"}:
                raise ValueError(f"Boolean không hợp lệ: {value}")
            parsed_value = normalized == "true"
        else:
            raise ValueError(f"Kiểu parameter không hỗ trợ: {data_type}")

        values[parameter.name] = parsed_value

    return values


def _business_is_verified() -> bool:
    """Chỉ chạy Agent khi phạm vi dữ liệu đã được nghiệp vụ xác nhận."""

    business = catalog().get("business", {})
    has_order_states = bool(business.get("valid_order_states"))
    has_paid_only_scope = business.get("paid_only_source") is True
    return business.get("kpis_verified") is True and (
        has_order_states or has_paid_only_scope
    )


def _valid_question(question: Any, *, has_history: bool) -> tuple[str, str | None]:
    if not isinstance(question, str):
        return "", "Câu hỏi phải là chuỗi."
    normalized = question.strip()
    minimum = 1 if has_history else 3
    if not minimum <= len(normalized) <= 2000:
        return normalized, "Câu hỏi phải có từ 3 đến 2000 ký tự."
    return normalized, None


def _ask_analytics_once(
    question: str,
    *,
    conversation_history: list[dict[str, Any]] | None = None,
    executor: Any = execute_readonly_sql,
    answerer: Any = explain_result,
) -> dict[str, Any]:
    """Điều phối một request qua Pipeline v2 duy nhất."""

    normalized, validation_error = _valid_question(
        question,
        has_history=bool(conversation_history),
    )
    if validation_error:
        return {"status": "error", "answer": validation_error}
    if not _business_is_verified():
        return {
            "status": "needs_setup",
            "answer": "Các KPI hoặc phạm vi dữ liệu chưa được nghiệp vụ xác nhận.",
        }

    request_id = uuid.uuid4().hex
    started = time.perf_counter()
    stage_ms = {"planner": 0.0, "bigquery": 0.0, "answerer": 0.0}
    try:
        return ask_v2(
            normalized,
            history=conversation_history,
            request_id=request_id,
            executor=executor,
            answerer=answerer,
            parse_parameters=_parse_parameters,
            stage_ms=stage_ms,
        )
    except Exception as exc:  # pragma: no cover - lớp bảo vệ cuối của MCP
        log.exception("Analytics Agent thất bại: %s", type(exc).__name__)
        return {
            "status": "error",
            "answer": (
                "Agent chưa xử lý được câu hỏi. "
                "Không có số liệu nào được suy đoán."
            ),
            "request_id": request_id,
        }
    finally:
        log.info(
            "Analytics timing ms: total=%.0f planner=%.0f "
            "bigquery=%.0f answerer=%.0f",
            (time.perf_counter() - started) * 1000,
            stage_ms["planner"],
            stage_ms["bigquery"],
            stage_ms["answerer"],
        )


def ask_analytics(
    question: str,
    *,
    conversation_id: str | None = None,
    executor: Any = execute_readonly_sql,
    answerer: Any = explain_result,
) -> dict[str, Any]:
    """Xử lý câu hỏi qua Pipeline v2 và lưu hội thoại trong RAM."""

    history: list[dict[str, Any]] = []
    if conversation_id is not None:
        try:
            history = conversation_store.get_history(conversation_id)
        except ValueError as exc:
            return {"status": "error", "answer": str(exc)}

    normalized = question.strip() if isinstance(question, str) else ""
    result = _ask_analytics_once(
        normalized,
        conversation_history=history,
        executor=executor,
        answerer=answerer,
    )

    minimum = 1 if history else 3
    if conversation_id is None or not minimum <= len(normalized) <= 2000:
        return result

    conversation_store.append(
        conversation_id,
        role="user",
        content=normalized,
    )
    answer = result.get("answer")
    if isinstance(answer, str) and answer.strip():
        conversation_store.append(
            conversation_id,
            role="assistant",
            content=answer,
            status=result.get("status"),
        )

    return {"conversation_id": conversation_id, **result}
