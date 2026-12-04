"""Pipeline chính của Analytics Agent."""

from __future__ import annotations

import inspect
import logging
import unicodedata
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
from .planner import plan_sql
from .semantic import catalog
from .semantic_pipeline import plan_sql_semantic
from .analysis_planner import plan_analysis
from .analysis_validator import AnalysisValidationError
from .result_validator import validate_result, output_metadata
from .sql_generator import SQLGenerationError
from .sql_plan import SQLParameter, SQLPlan
from .tools import execute_readonly_sql

log = logging.getLogger(__name__)


def _configured_planner() -> Any:
    """Select the semantic pipeline or the legacy direct-SQL planner."""

    mode = getattr(load_settings(), "planner_mode", "semantic")
    if mode == "legacy":
        return plan_sql
    return plan_sql_semantic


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


def _is_capability_clarification(plan: SQLPlan) -> bool:
    """Distinguish unsupported machinery from genuine user ambiguity."""

    if plan.status != "clarify":
        return False
    message = f"{plan.clarification} {plan.explanation}".casefold()
    return any(
        marker in message
        for marker in (
            "unsupported",
            "chưa hỗ trợ",
            "chưa được compiler hỗ trợ",
            "không được compiler hỗ trợ",
            "không nằm trong danh sách",
        )
    )


def _requires_general_sql_planner(question: str) -> bool:
    """Route advanced statistics/window requests to unrestricted GoogleSQL.

    The typed semantic plan remains the preferred path for registered KPIs.
    It intentionally has a small aggregate vocabulary, so forcing an advanced
    request through it can silently turn a median into an average. Routing is
    based on mathematical capability, not on a particular business report.
    """

    folded = "".join(
        character
        for character in unicodedata.normalize("NFD", question.casefold())
        if unicodedata.category(character) != "Mn"
    ).replace("đ", "d")
    markers = (
        "trung vi",
        "median",
        "phan vi",
        "percentile",
        "quantile",
        "do lech chuan",
        "stddev",
        "standard deviation",
        "phuong sai",
        "variance",
        "tuong quan",
        "correlation",
        "hoi quy",
        "regression",
        "trung binh truot",
        "moving average",
        "rolling average",
        "luy ke",
        "running total",
        "cumulative",
        "z-score",
        "z score",
        "ntile",
        "rfm",
        "recency",
        "frequency",
        "monetary",
    )
    return any(marker in folded for marker in markers)


def _rfm_followup_requires_general_sql_planner(
    question: str,
    conversation_history: list[dict[str, Any]] | None,
) -> bool:
    """Giữ câu xác nhận RFM ở planner GoogleSQL tổng quát.

    Lượt xác nhận thường chỉ là "áp dụng đề xuất" nên bản thân câu hiện tại
    không chứa từ RFM. Chỉ dùng lịch sử khi câu hiện tại có hình thức xác nhận
    hoặc lựa chọn phương pháp, tránh để một chủ đề RFM cũ ảnh hưởng câu hỏi mới.
    """

    if not conversation_history:
        return False

    folded_question = "".join(
        character
        for character in unicodedata.normalize("NFD", question.casefold())
        if unicodedata.category(character) != "Mn"
    ).replace("đ", "d")
    confirmation_markers = (
        "ap dung",
        "dong y",
        "theo de xuat",
        "dung de xuat",
        "cham diem 1-5",
        "cham theo ngu phan vi",
        "chi xem r/f/m tho",
        "rfm tho",
        "cach do",
        "phuong phap do",
    )
    if not any(
        marker in folded_question
        for marker in confirmation_markers
    ):
        return False

    recent_text = " ".join(
        str(message.get("content", ""))
        for message in conversation_history[-4:]
        if isinstance(message, dict)
    )
    return _requires_general_sql_planner(recent_text)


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

    active_planner = planner or _configured_planner()
    if (
        planner is None
        and active_planner is plan_sql_semantic
        and (
            _requires_general_sql_planner(question)
            or _rfm_followup_requires_general_sql_planner(
                question,
                conversation_history,
            )
        )
    ):
        active_planner = plan_sql
    request_id = uuid.uuid4().hex
    semantic_plan = None
    total_started = time.perf_counter()
    stage_ms = {
        "planner": 0.0,
        "bigquery": 0.0,
        "answerer": 0.0,
    }

    try:
        stage_started = time.perf_counter()
        try:
            if active_planner is plan_sql_semantic:
                try:
                    semantic_plan = plan_analysis(
                        question,
                        conversation_history=conversation_history,
                    )
                    plan = plan_sql_semantic(
                        question,
                        analysis_plan=semantic_plan,
                    )
                except (AnalysisValidationError, SQLGenerationError, ValueError) as exc:
                    if not load_settings().allow_llm_sql_fallback:
                        raise
                    log.warning(
                        "Semantic planner chưa biểu diễn được yêu cầu; "
                        "chuyển sang GoogleSQL read-only tổng quát: %s",
                        exc,
                    )
                    semantic_plan = None
                    active_planner = plan_sql
                    plan = _invoke_planner(
                        active_planner,
                        question,
                        conversation_history=conversation_history,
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
                if (
                    active_planner is plan_sql_semantic
                    and load_settings().allow_llm_sql_fallback
                    and _is_capability_clarification(plan)
                ):
                    semantic_plan = None
                    active_planner = plan_sql
                    stage_started = time.perf_counter()
                    try:
                        plan = _invoke_planner(
                            active_planner,
                            question,
                            conversation_history=conversation_history,
                        )
                    finally:
                        stage_ms["planner"] += (
                            time.perf_counter() - stage_started
                        ) * 1000
                    continue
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
                    max_rows=load_settings().max_rows,
                )
                stage_ms["bigquery"] += (
                    time.perf_counter() - stage_started
                ) * 1000
                break
            except BigQueryExecutionError as exc:
                stage_ms["bigquery"] += (
                    time.perf_counter() - stage_started
                ) * 1000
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
                        plan = plan_sql_semantic(question, analysis_plan=semantic_plan, correction_context=correction_context)
                    else:
                        plan = _invoke_planner(active_planner, question, conversation_history=conversation_history, correction_context=correction_context)
                finally:
                    stage_ms["planner"] += (
                        time.perf_counter() - stage_started
                    ) * 1000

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
