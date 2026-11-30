"""Pipeline chính của Analytics Agent."""

from __future__ import annotations

import logging
import time
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from .answerer import AnalysisAnswer, explain_result
from .bigquery_runtime import BigQuerySQLRejected
from .conversation_store import conversation_store
from .planner import SQLParameter, SQLPlan, plan_sql
from .semantic import catalog
from .tools import execute_readonly_sql

log = logging.getLogger(__name__)


def _parse_parameters(
    parameters: list[SQLParameter],
) -> dict[str, Any]:
    """Chuyển parameter dạng chuỗi của Gemini sang kiểu Python."""

    if len(parameters) > 20:
        raise ValueError("SQL plan có quá nhiều parameters")

    values: dict[str, Any] = {}

    business = catalog()["business"]
    timezone = ZoneInfo(business["timezone"])

    for parameter in parameters:
        if parameter.name in values:
            raise ValueError(
                f"Parameter bị trùng: {parameter.name}"
            )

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
            # BigQuery DATETIME là giờ địa phương không có timezone. Nếu Planner
            # gửi offset, chuyển về giờ Việt Nam rồi bỏ tzinfo trước khi bind.
            if parsed_value.tzinfo is not None:
                parsed_value = parsed_value.astimezone(timezone).replace(
                    tzinfo=None
                )

        elif data_type == "timestamp":
            normalized_timestamp = value.strip()
            if normalized_timestamp.endswith("Z"):
                normalized_timestamp = normalized_timestamp[:-1] + "+00:00"
            parsed_value = datetime.fromisoformat(normalized_timestamp)
            # TIMESTAMP biểu diễn thời điểm tuyệt đối. Nếu Planner gửi giờ địa
            # phương không kèm offset, hiểu đó là giờ theo timezone nghiệp vụ.
            if parsed_value.tzinfo is None:
                parsed_value = parsed_value.replace(tzinfo=timezone)

        elif data_type == "boolean":
            normalized = value.strip().lower()

            if normalized not in {"true", "false"}:
                raise ValueError(
                    f"Boolean không hợp lệ: {value}"
                )

            parsed_value = normalized == "true"

        else:
            raise ValueError(
                f"Kiểu parameter không hỗ trợ: {data_type}"
            )

        values[parameter.name] = parsed_value

    return values


def _safe_parameters(
    parameters: dict[str, Any],
) -> dict[str, str]:
    """Chuyển parameters thành chuỗi an toàn để trả về JSON."""

    return {
        name: value.isoformat()
        if isinstance(value, (date, datetime))
        else str(value)
        for name, value in parameters.items()
    }


def _business_is_verified() -> bool:
    """Chỉ chạy Agent khi KPI và phạm vi dữ liệu đã được xác nhận."""

    business = catalog().get("business", {})

    has_order_states = bool(business.get("valid_order_states"))
    has_paid_only_scope = business.get("paid_only_source") is True
    return business.get("kpis_verified") is True and (
        has_order_states or has_paid_only_scope
    )


def _ask_analytics_once(
    question: str,
    *,
    conversation_history: (
        list[dict[str, Any]] | None
    ) = None,
    planner: Any = plan_sql,
    executor: Any = execute_readonly_sql,
    answerer: Any = explain_result,
) -> dict[str, Any]:
    """Câu hỏi → Gemini plan → SQL an toàn → dữ liệu → diễn giải."""

    if not isinstance(question, str):
        return {
            "status": "error",
            "answer": "Câu hỏi phải là chuỗi.",
        }

    question = question.strip()

    if not 3 <= len(question) <= 2000:
        return {
            "status": "error",
            "answer": "Câu hỏi phải có từ 3 đến 2000 ký tự.",
        }

    if not _business_is_verified():
        return {
            "status": "needs_setup",
            "answer": "Các KPI hoặc phạm vi dữ liệu chưa được nghiệp vụ xác nhận.",
        }

    total_started = time.perf_counter()
    stage_ms = {
        "planner": 0.0,
        "bigquery": 0.0,
        "answerer": 0.0,
    }

    try:
        stage_started = time.perf_counter()
        try:
            if conversation_history:
                plan: SQLPlan = planner(
                    question,
                    conversation_history=conversation_history,
                )
            else:
                plan = planner(question)
        finally:
            stage_ms["planner"] = (
                time.perf_counter() - stage_started
            ) * 1000

        if plan.status == "clarify":
            return {
                "status": "clarify",
                "answer": plan.clarification,
                "explanation": plan.explanation,
            }

        parameters = _parse_parameters(plan.parameters)

        # execute_readonly_sql gọi BigQuery SQL Guard trước khi query.
        stage_started = time.perf_counter()
        try:
            result = executor(
                plan.sql,
                parameters=parameters,
                max_rows=50,
            )
        finally:
            stage_ms["bigquery"] = (
                time.perf_counter() - stage_started
            ) * 1000

        executed_sql = result.get("sql", plan.sql)
        result_rows = result.get("rows", [])
        aggregate_is_empty = bool(result_rows) and all(
            value is None
            for row in result_rows
            for value in row.values()
        )
        if not result_rows:
            customer_id = parameters.get("customer_id")
            if customer_id is not None:
                answer = (
                    f"Không có dòng dữ liệu phù hợp cho khách hàng ID {customer_id} "
                    "với các điều kiện truy vấn đã chọn."
                )
            else:
                answer = (
                    "Truy vấn không trả về dòng nào phù hợp với bộ lọc. "
                    "Điều này không đồng nghĩa giá trị bằng 0; hãy kiểm tra "
                    "kỳ thời gian và giá trị phân loại."
                )
            return {
                "status": "no_rows",
                "answer": answer,
                "sql": executed_sql,
                "parameters": _safe_parameters(parameters),
                "data": result,
            }

        if aggregate_is_empty:
            return {
                "status": "no_rows",
                "answer": (
                    "Truy vấn có dòng kết quả nhưng các chỉ số tổng hợp đều NULL. "
                    "Không thể kết luận giá trị bằng 0; hãy kiểm tra dữ liệu và bộ lọc."
                ),
                "sql": executed_sql,
                "parameters": _safe_parameters(parameters),
                "data": result,
            }

        safe_parameters = _safe_parameters(parameters)
        executed_plan = plan.model_copy(update={"sql": executed_sql})

        try:
            stage_started = time.perf_counter()
            try:
                analysis: AnalysisAnswer = answerer(
                    question,
                    executed_plan,
                    result,
                )
            finally:
                stage_ms["answerer"] = (
                    time.perf_counter() - stage_started
                ) * 1000
        except Exception as exc:
            log.exception(
                "Answerer thất bại sau khi truy vấn thành công: %s",
                type(exc).__name__,
            )
            return {
                "status": "partial",
                "answer": (
                    "Đã truy vấn dữ liệu thành công nhưng chưa thể "
                    "tạo phần diễn giải. Hãy xem dữ liệu trả về."
                ),
                "sql": executed_sql,
                "parameters": safe_parameters,
                "sql_hash": result["sql_hash"],
                "explanation": plan.explanation,
                "limitations": ["Gemini Answerer không phản hồi thành công."],
                "data": result,
            }

        return {
            "status": "ok",
            "answer": analysis.answer,
            "sql": executed_sql,
            "parameters": safe_parameters,
            "sql_hash": result["sql_hash"],
            "explanation": plan.explanation,
            "limitations": analysis.limitations,
            "data": result,
        }

    except BigQuerySQLRejected as exc:
        # Đây là lỗi chính sách SQL, không phải lỗi BigQuery Runtime.
        # Trả lý do an toàn để người dùng biết Planner đã tạo cấu trúc
        # nào không được phép, thay vì che mất thông tin bằng lỗi chung.
        log.warning(
            "BigQuery SQL Guard từ chối SQL do Planner tạo: %s",
            exc,
        )

        return {
            "status": "clarify",
            "answer": (
                "Câu SQL do AI tạo chưa đáp ứng chính sách an toàn "
                "của hệ thống nên chưa được thực thi. "
                "Không có dữ liệu nào được suy đoán."
            ),
            "explanation": str(exc),
        }

    except Exception as exc:
        log.exception(
            "Analytics Agent thất bại: %s",
            type(exc).__name__,
        )

        return {
            "status": "error",
            "answer": (
                "Agent chưa xử lý được câu hỏi. "
                "Không có số liệu nào được suy đoán."
            ),
        }

    finally:
        log.info(
            "Analytics timing ms: total=%.0f planner=%.0f bigquery=%.0f answerer=%.0f",
            (time.perf_counter() - total_started) * 1000,
            stage_ms["planner"],
            stage_ms["bigquery"],
            stage_ms["answerer"],
        )


def ask_analytics(
    question: str,
    *,
    conversation_id: str | None = None,
    planner: Any = plan_sql,
    executor: Any = execute_readonly_sql,
    answerer: Any = explain_result,
) -> dict[str, Any]:
    """Xử lý câu hỏi và lưu lượt hội thoại vào RAM."""

    normalized_question = (
        question.strip()
        if isinstance(question, str)
        else ""
    )

    history: list[dict[str, Any]] = []

    if conversation_id is not None:
        try:
            # Kiểm tra ID trước khi gọi Gemini hoặc BigQuery.
            history = conversation_store.get_history(
                conversation_id
            )
        except ValueError as exc:
            return {
                "status": "error",
                "answer": str(exc),
            }

    result = _ask_analytics_once(
        question,
        conversation_history=history,
        planner=planner,
        executor=executor,
        answerer=answerer,
    )

    if (
        conversation_id is None
        or not 3 <= len(normalized_question) <= 2000
    ):
        return result

    conversation_store.append(
        conversation_id,
        role="user",
        content=normalized_question,
    )

    answer = result.get("answer")

    if isinstance(answer, str) and answer.strip():
        conversation_store.append(
            conversation_id,
            role="assistant",
            content=answer,
            status=result.get("status"),
        )

    return {
        "conversation_id": conversation_id,
        **result,
    }
