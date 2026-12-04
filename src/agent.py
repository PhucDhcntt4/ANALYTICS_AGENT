"""Pipeline chính của Analytics Agent."""

from __future__ import annotations

import inspect
import logging
import time
import uuid
import hashlib
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from .answerer import AnalysisAnswer, explain_result
from .bigquery_runtime import (
    BigQueryExecutionError,
    BigQuerySQLRejected,
)
from .config import load_settings
from .conversation_store import conversation_store
from .semantic import catalog
from .semantic_pipeline import plan_sql_semantic
from .analysis_planner import plan_analysis
from .analysis_validator import AnalysisValidationError
from .result_validator import validate_result, output_metadata
from .sql_plan import SQLParameter, SQLPlan
from .sql_audit import write_sql_audit
from .tools import execute_readonly_sql

log = logging.getLogger(__name__)


def _parse_parameters(
    parameters: list[SQLParameter],
) -> dict[str, Any]:
    """Chuyển parameter dạng chuỗi của Gemini sang kiểu Python."""

    if len(parameters) > 10_000:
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


def _planner_supports_correction(planner: Any) -> bool:
    """Planner tùy chỉnh có thể không hỗ trợ vòng repair."""

    try:
        parameters = inspect.signature(planner).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        parameter.name == "correction_context"
        or parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in parameters
    )


def _invoke_planner(
    planner: Any,
    question: str,
    *,
    conversation_history: list[dict[str, Any]] | None,
    correction_context: str | None = None,
) -> SQLPlan:
    kwargs: dict[str, Any] = {}
    if conversation_history:
        kwargs["conversation_history"] = conversation_history
    if correction_context is not None:
        kwargs["correction_context"] = correction_context
    return planner(question, **kwargs)


def _ask_analytics_once(
    question: str,
    *,
    conversation_history: (
        list[dict[str, Any]] | None
    ) = None,
    planner: Any | None = None,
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

    min_length = 1 if conversation_history else 3
    if not min_length <= len(question) <= 2000:
        return {
            "status": "error",
            "answer": "Câu hỏi phải có từ 3 đến 2000 ký tự.",
        }

    if not _business_is_verified():
        return {
            "status": "needs_setup",
            "answer": "Các KPI hoặc phạm vi dữ liệu chưa được nghiệp vụ xác nhận.",
        }

    active_planner = planner or plan_sql_semantic
    request_id = uuid.uuid4().hex
    semantic_plan = None
    total_started = time.perf_counter()
    stage_ms = {
        "planner": 0.0,
        "bigquery": 0.0,
        "answerer": 0.0,
    }

    try:
        if planner is None and load_settings().planner_mode == "adaptive":
            from .adaptive_pipeline import ask_adaptive
            return ask_adaptive(
                question, history=conversation_history, request_id=request_id,
                executor=executor, answerer=answerer,
                parse_parameters=_parse_parameters, stage_ms=stage_ms,
            )
        stage_started = time.perf_counter()
        try:
            if active_planner is plan_sql_semantic:
                semantic_plan = plan_analysis(
                    question,
                    conversation_history=conversation_history,
                )
                plan = plan_sql_semantic(
                    question,
                    analysis_plan=semantic_plan,
                    request_id=request_id,
                )
            else:
                plan = _invoke_planner(active_planner, question, conversation_history=conversation_history)
        finally:
            stage_ms["planner"] += (
                time.perf_counter() - stage_started
            ) * 1000

        repair_attempts = 0
        while True:
            if plan.status == "clarify":
                return {
                    "status": "clarify",
                    "answer": plan.clarification,
                    "explanation": plan.explanation,
                }

            audit_attempt = repair_attempts + 1
            write_sql_audit(
                event="sql_generated",
                request_id=request_id,
                question=question,
                sql=plan.sql,
                parameters={
                    parameter.name: parameter.value
                    for parameter in plan.parameters
                },
                attempt=audit_attempt,
                explanation=plan.explanation,
            )
            parameters = _parse_parameters(plan.parameters)
            safe_audit_parameters = _safe_parameters(parameters)

            # execute_readonly_sql gọi BigQuery SQL Guard trước khi query.
            stage_started = time.perf_counter()
            try:
                result = executor(
                    plan.sql,
                    parameters=parameters,
                    max_rows=load_settings().max_rows,
                )
                stage_ms["bigquery"] += (
                    time.perf_counter() - stage_started
                ) * 1000
                write_sql_audit(
                    event="sql_executed",
                    request_id=request_id,
                    question=question,
                    sql=result.get("sql", plan.sql),
                    parameters=safe_audit_parameters,
                    attempt=audit_attempt,
                    explanation=plan.explanation,
                    details={
                        "sql_hash": result.get("sql_hash"),
                        "bigquery_job_id": result.get("bigquery_job_id"),
                        "row_count": result.get("row_count"),
                    },
                )
                break
            except BigQueryExecutionError as exc:
                stage_ms["bigquery"] += (
                    time.perf_counter() - stage_started
                ) * 1000
                write_sql_audit(
                    event="sql_execution_failed",
                    request_id=request_id,
                    question=question,
                    sql=exc.sql or plan.sql,
                    parameters=safe_audit_parameters,
                    attempt=audit_attempt,
                    explanation=plan.explanation,
                    details={"error": exc.detail},
                )
                if (
                    repair_attempts >= 2
                    or not _planner_supports_correction(active_planner)
                ):
                    raise

                repair_attempts += 1
                correction_context = (
                    "SQL BigQuery trước đã thất bại.\n"
                    f"SQL:\n{exc.sql or plan.sql}\n\n"
                    f"Lỗi BigQuery:\n{exc.detail}\n\n"
                    "Hãy giữ nguyên yêu cầu nghiệp vụ, "
                    "sửa kiểu dữ liệu/cấu trúc SQL và không "
                    "dùng correlated subquery."
                )
                log.warning(
                    "BigQuery từ chối SQL; yêu cầu Planner "
                    "tự sửa lần %s/2: %s",
                    repair_attempts,
                    exc.detail,
                )
                stage_started = time.perf_counter()
                try:
                    if semantic_plan is not None:
                        plan = plan_sql_semantic(
                            question,
                            analysis_plan=semantic_plan,
                            correction_context=correction_context,
                            request_id=request_id,
                        )
                    else:
                        plan = _invoke_planner(active_planner, question, conversation_history=conversation_history, correction_context=correction_context)
                finally:
                    stage_ms["planner"] += (
                        time.perf_counter() - stage_started
                    ) * 1000
            except BigQuerySQLRejected as exc:
                stage_ms["bigquery"] += (
                    time.perf_counter() - stage_started
                ) * 1000
                write_sql_audit(
                    event="sql_rejected",
                    request_id=request_id,
                    question=question,
                    sql=plan.sql,
                    parameters=safe_audit_parameters,
                    attempt=audit_attempt,
                    explanation=plan.explanation,
                    details={"error": str(exc)},
                )
                raise

        executed_sql = result.get("sql", plan.sql)
        if semantic_plan is not None:
            validate_result(semantic_plan, result, catalog())
            result["column_metadata"] = output_metadata(semantic_plan, catalog())
            result["analysis_plan_hash"] = hashlib.sha256(semantic_plan.model_dump_json().encode()).hexdigest()[:16]
        result["request_id"] = request_id
        result["parameter_types"] = {p.name:p.data_type for p in plan.parameters}
        log.info("Analytics request=%s job=%s sql_hash=%s rows=%s", request_id, result.get("bigquery_job_id"), result.get("sql_hash"), result.get("row_count"))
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
                "limitations": ["AI Answerer không phản hồi thành công."],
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

    except AnalysisValidationError as exc:
        log.warning("Analytics request=%s invalid analysis plan: %s", request_id, exc)
        return {
            "status": "error",
            "answer": "Agent chưa tạo được kế hoạch phân tích hợp lệ. Chưa truy vấn BigQuery; không có số liệu suy đoán.",
            "explanation": str(exc),
            "request_id": request_id,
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


_AFFIRMATIVE_FOLLOW_UPS = {
    "dung",
    "dung ap dung",
    "dong y",
    "ok",
    "ok ap dung",
    "xac nhan",
    "yes",
}


def _fold_vietnamese(value: str) -> str:
    """Normalize short Vietnamese confirmations without adding dependencies."""

    import unicodedata

    normalized = unicodedata.normalize("NFD", value.casefold().strip())
    return " ".join(
        "".join(
            character
            for character in normalized
            if unicodedata.category(character) != "Mn"
        )
        .replace("đ", "d")
        .split()
    )


def _resolve_confirmed_rfm_follow_up(
    question: str,
    history: list[dict[str, Any]],
) -> str:
    """Attach a terse confirmation to the RFM request it confirms.

    The conversation remains stored exactly as the user wrote it. Only the
    planner input is expanded so a stateless model cannot lose the cohort,
    period or scoring rule from the previous turn.
    """

    if _fold_vietnamese(question) not in _AFFIRMATIVE_FOLLOW_UPS:
        return question
    if not history:
        return question

    last_assistant = next(
        (
            item
            for item in reversed(history)
            if item.get("role") == "assistant"
        ),
        None,
    )
    if not last_assistant or last_assistant.get("status") != "clarify":
        return question
    assistant_text = str(last_assistant.get("content", ""))
    if "rfm" not in assistant_text.casefold():
        return question

    previous_user = next(
        (
            str(item.get("content", "")).strip()
            for item in reversed(history)
            if item.get("role") == "user"
            and "rfm" in str(item.get("content", "")).casefold()
        ),
        "",
    )
    if not previous_user:
        return question
    return (
        f"{previous_user}\n\n"
        "Xác nhận của người dùng: áp dụng phương pháp RFM 1-5 theo ngũ phân "
        "vị trên chính cohort đã nêu; Recency thấp hơn nhận điểm cao hơn, "
        "Frequency và Monetary cao hơn nhận điểm cao hơn. Không hỏi lại."
    )


def ask_analytics(
    question: str,
    *,
    conversation_id: str | None = None,
    planner: Any | None = None,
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

    # The adaptive planner resolves confirmations/follow-ups for any method.
    # Preserve the legacy RFM confirmation shim only in legacy mode.
    effective_question = normalized_question
    if planner is not None or load_settings().planner_mode == "semantic":
        effective_question = _resolve_confirmed_rfm_follow_up(normalized_question, history)

    result = _ask_analytics_once(
        effective_question,
        conversation_history=history,
        planner=planner,
        executor=executor,
        answerer=answerer,
    )

    if (
        conversation_id is None
        or not (1 if history else 3) <= len(normalized_question) <= 2000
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
