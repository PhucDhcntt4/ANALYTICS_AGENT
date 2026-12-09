"""Adaptive Analytics Pipeline v2 orchestration.

The v2 runtime deliberately keeps orchestration deterministic: one unified
planning contract, one independent review, optional risk-based reference
query, and a deterministic fast path for simple scalar answers.
"""
from __future__ import annotations

import inspect
import json
import logging
from datetime import datetime
from functools import wraps
from time import perf_counter
from typing import Any, Callable
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from ..adaptive_contract import (
    ContractError,
    SemanticReview,
    Review,
    Verification,
    build_deterministic_review,
    coerce_semantic_review,
    required_reference_fields,
    validate_reference_coverage,
    validate_result,
    validate_semantic_review,
    validate_review,
    validate_verification,
    verify_comparisons,
)
from ..ai_provider import AIServiceUnavailable
from ..grouped_verification import ReferenceMismatch, compare_grouped
from ..request_policy import (
    normalize_policy_disclosure,
    resolve_request_policy,
    validate_policy_sql,
)
from ..sql_plan import SQLPlan, validate_sql_plan_contract
from .compiler import default_registry
from .clarification_gate import detect_material_ambiguity
from .contracts import UnifiedQueryPlan
from .response_formatter import format_simple_scalar
from .risk_engine import assess_risk
from .sql_repair import SQLRepairTracker


log = logging.getLogger(__name__)


def _dump(value: Any) -> Any:
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def _append_disclosure(answer: str, review: Review, policy: Any) -> str:
    notes: list[str] = []
    if policy.blanket_optout:
        notes.append(
            "**Theo yêu cầu:** Không áp dụng bộ lọc loại trừ mặc định; "
            "vẫn giữ các điều kiện được nêu rõ trong câu hỏi."
        )
    if review.applied_defaults:
        notes.append("**Mặc định đã áp dụng:** " + "; ".join(review.applied_defaults) + ".")
    if review.assumptions:
        notes.append("**Giả định phân tích:** " + "; ".join(review.assumptions) + ".")
    if review.method_summary:
        notes.append("**Phương pháp:** " + review.method_summary)
    return answer + ("\n\n" + "\n\n".join(notes) if notes else "")


def _call_answerer(answerer: Callable, question: str, plan: SQLPlan, result: dict):
    """Use the v2 prompt when the built-in Answerer supports it."""
    try:
        parameters = inspect.signature(answerer).parameters
    except (TypeError, ValueError):
        parameters = {}
    if "prompt_name" in parameters:
        return answerer(question, plan, result, prompt_name="answerer.txt")
    return answerer(question, plan, result)


def run_v2(
    question: str,
    *,
    history: list[dict] | None,
    metadata: dict,
    dataset: str,
    request_id: str,
    ask_model: Callable,
    compiler: Callable,
    guard: Callable,
    parse_parameters: Callable,
    executor: Callable,
    dry_run: Callable | None = None,
    answerer: Callable,
    audit: Callable,
    max_rows: int,
    attempts: int = 3,
    execution_errors: tuple[type[Exception], ...] = (),
    grouped_reference_max_rows: int = 100,
    stage_ms: dict | None = None,
    switch_repair_model: Callable[[str], bool] | None = None,
) -> dict:
    """Plan, review, execute and selectively verify one analytics request."""

    if not 1 <= attempts <= 5:
        raise ValueError("V2 attempts must be between 1 and 5")
    if not 0 <= grouped_reference_max_rows <= 500:
        raise ValueError("Grouped reference limit must be between 0 and 500")

    def timed(fn: Callable, stage: str) -> Callable:
        if stage_ms is None:
            return fn

        @wraps(fn)
        def measured(*args, **kwargs):
            started = perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                stage_ms[stage] = stage_ms.get(stage, 0.0) + (perf_counter() - started) * 1000

        return measured

    ask_model = timed(ask_model, "planner")
    executor = timed(executor, "bigquery")
    if dry_run is not None:
        dry_run = timed(dry_run, "bigquery_dry_run")
    answerer = timed(answerer, "answerer")
    policy = resolve_request_policy(question, metadata)
    timezone = metadata.get("business", {}).get("timezone", "Asia/Ho_Chi_Minh")
    context = {
        "current_question": question,
        "conversation_history": (history or [])[-10:],
        "vietnam_date": datetime.now(ZoneInfo(timezone)).date().isoformat(),
        "dataset": dataset,
        "metadata": metadata,
        "request_policy": policy.payload(),
        "compiler_capabilities": {
            "structured_aggregation": True,
            "mixed_metric_scopes": False,
            "custom_denominator": False,
            "custom_window_or_cohort": (
                "The compiler supports previous-period and year-over-year "
                "growth for one additive metric by month, optionally grouped "
                "by categorical dimensions. Other custom windows/cohorts use SQL."
            ),
            "arbitrary_formula": False,
            "routing_rule": (
                "Use route=sql when one report mixes all-order revenue with "
                "valid-sale metrics, or needs a custom contribution denominator."
            ),
        },
    }
    feedback: list[str] = []
    last_error = ""
    last_phase = "planning"
    repair_tracker = SQLRepairTracker(metadata)
    pending_repair: tuple[SQLPlan, Any, Any] | None = None
    last_diagnostic = None

    def record(event: str, plan: SQLPlan | None, attempt: int, **details: Any) -> None:
        audit(
            event=event,
            request_id=request_id,
            question=question,
            sql=plan.sql if plan else "",
            parameters={p.name: p.value for p in plan.parameters} if plan else {},
            explanation=plan.explanation if plan else "",
            attempt=attempt,
            details={"pipeline_version": "v2", **details},
        )

    def checked(plan: SQLPlan) -> tuple[SQLPlan, dict]:
        validate_sql_plan_contract(plan)
        if plan.status != "sql":
            raise ContractError("Expected executable SQL")
        normalized_sql, _, _ = guard(plan.sql)
        normalized = plan.model_copy(update={"sql": normalized_sql})
        validate_sql_plan_contract(normalized)
        parameters = parse_parameters(normalized.parameters)
        validate_policy_sql(policy, normalized.sql)
        return normalized, parameters

    def execute_reference_with_repair(
        reference_plan: SQLPlan,
        *,
        mode: str,
        unified_plan: UnifiedQueryPlan,
        primary_plan: SQLPlan,
        primary_parameters: dict,
        row_limit: int,
        attempt: int,
    ) -> tuple[SQLPlan, dict, dict]:
        """Validate and execute an independent query with bounded local repair."""

        nonlocal last_phase
        current = reference_plan
        for repair_attempt in range(1, 4):
            phase = "reference_guard"
            last_phase = phase
            try:
                current_hash, duplicate_failed, occurrence = (
                    repair_tracker.register_candidate(current)
                )
                if duplicate_failed:
                    raise RuntimeError(
                        "SQL repair repeated a previously failed reference "
                        f"candidate (sql_hash={current_hash}, occurrences={occurrence})"
                    )
                current, current_parameters = checked(current)
                if current.sql == primary_plan.sql and current_parameters == primary_parameters:
                    raise ContractError(
                        f"{mode.title()} reference must be independently formulated"
                    )
                if dry_run is not None:
                    phase = "reference_dry_run"
                    last_phase = phase
                    dry_run_result = dry_run(current.sql, parameters=current_parameters)
                    record(
                        "v2_reference_dry_run_passed",
                        current,
                        attempt,
                        mode=mode,
                        repair_attempt=repair_attempt,
                        sql_hash=dry_run_result.get("sql_hash"),
                        bytes_processed=dry_run_result.get("bytes_processed"),
                    )
                phase = "reference_execution"
                last_phase = phase
                reference_result = executor(
                    current.sql,
                    parameters=current_parameters,
                    max_rows=row_limit,
                )
                return current, current_parameters, reference_result
            except (
                ContractError,
                ValidationError,
                ValueError,
                RuntimeError,
                *execution_errors,
            ) as exc:
                diagnostic = repair_tracker.capture(phase, exc, current)
                record(
                    "v2_reference_repair_diagnostic",
                    current,
                    attempt,
                    mode=mode,
                    repair_attempt=repair_attempt,
                    diagnostic=diagnostic.payload(),
                )
                if not diagnostic.repairable or repair_attempt >= 3:
                    raise
                switched = False
                if (
                    repair_tracker.should_switch_model(diagnostic)
                    and switch_repair_model is not None
                ):
                    switched = bool(
                        switch_repair_model(
                            f"reference:{diagnostic.category}:{diagnostic.signature}"
                        )
                    )
                if repair_tracker.should_stop(diagnostic) and not switched:
                    raise
                current = ask_model(
                    "sql_repair",
                    SQLPlan,
                    repair_tracker.repair_payload(
                        question=question,
                        plan=current,
                        diagnostic=diagnostic,
                        unified_plan=unified_plan,
                        request_policy=policy.payload(),
                        target=f"{mode}_reference",
                    ),
                )
                record(
                    "v2_reference_sql_repaired",
                    current,
                    attempt,
                    mode=mode,
                    repair_attempt=repair_attempt,
                )
        raise RuntimeError("Reference repair loop ended unexpectedly")

    record("v2_request_policy", None, 0, policy=policy.payload())

    clarification = detect_material_ambiguity(question, history=history)
    if clarification is not None:
        record(
            "v2_clarification_required",
            None,
            0,
            reasons=list(clarification.reasons),
            source="deterministic_scope_gate",
        )
        return {
            "status": "clarify",
            "request_id": request_id,
            "answer": clarification.question,
            "explanation": (
                "Thiếu phạm vi thời gian cho chỉ số hoặc sự kiện; "
                "việc tự chọn phạm vi có thể làm thay đổi kết quả."
            ),
        }

    force_sql = False
    # Reserve one extra repair only when independent grouped verification
    # detects a mismatch. The rejected result is never returned.
    attempt = 0
    max_attempts = attempts
    # Planning/reconciliation may consume the configured attempts before a
    # newly introduced SQL candidate reaches Dry Run. Keep a separate,
    # bounded reserve for targeted technical repair; it is not used for free
    # re-planning and duplicate SQL is still stopped immediately.
    repair_ceiling = min(8, attempts + 4)
    while attempt < max_attempts:
        attempt += 1
        candidate: SQLPlan | None = None
        unified: UnifiedQueryPlan | None = None
        semantic_review: SemanticReview | None = None
        try:
            last_phase = "unified_planning"
            if pending_repair is not None:
                previous_plan, previous_unified, diagnostic = pending_repair
                last_phase = "sql_repair"
                candidate = ask_model(
                    "sql_repair",
                    SQLPlan,
                    repair_tracker.repair_payload(
                        question=question,
                        plan=previous_plan,
                        diagnostic=diagnostic,
                        unified_plan=previous_unified,
                        request_policy=policy.payload(),
                    ),
                )
                unified = previous_unified.model_copy(
                    update={
                        "route": "sql",
                        "analysis_plan": None,
                        "sql_plan": candidate,
                    }
                )
                pending_repair = None
                record(
                    "v2_sql_repaired",
                    candidate,
                    attempt,
                    diagnostic=diagnostic.payload(),
                )
            else:
                unified = ask_model(
                    "planner",
                    UnifiedQueryPlan,
                    {
                        **context,
                        "feedback": feedback,
                        "forced_route": "sql" if force_sql else None,
                    },
                )
                record("v2_plan", None, attempt, unified_plan=_dump(unified))
            if unified.status == "clarify":
                return {
                    "status": "clarify",
                    "answer": unified.clarification,
                    "explanation": unified.method,
                    "request_id": request_id,
                }

            if candidate is None and force_sql and unified.route != "sql":
                raise ContractError(
                    "Planner ignored forced_route=sql after compiler incompatibility"
                )

            if candidate is not None:
                strategy = "targeted_sql_repair"
            elif unified.route == "compiler":
                last_phase = "compiler"
                try:
                    candidate, strategy = compiler(unified.analysis_plan)
                except (
                    ContractError,
                    ValidationError,
                    TypeError,
                    ValueError,
                    RuntimeError,
                ) as exc:
                    # A structurally valid AnalysisPlan may still be outside the
                    # deterministic compiler's capability (for example an LLM
                    # accidentally uses a business concept as an undeclared
                    # named scope). This is a routing incompatibility, not a
                    # reason to fail the analytics request. Preserve the error
                    # as repair feedback and immediately re-plan as read-only
                    # GoogleSQL in the same execution attempt.
                    candidate, strategy = None, None
                    last_error = f"Compiler cannot represent this plan: {exc}"
                    feedback.append(
                        last_error
                        + ". Use route=sql and preserve every metric, filter, "
                        "scope, time range, sort and output requirement."
                    )
                    record(
                        "v2_compiler_rejected_plan",
                        None,
                        attempt,
                        error=str(exc)[:2000],
                    )
                if candidate is None:
                    last_phase = "compiler_fallback"
                    if not last_error.startswith("Compiler cannot represent this plan:"):
                        last_error = (
                            "Compiler cannot represent this shape; route=sql is required"
                        )
                        feedback.append(
                            last_error
                            + ". Preserve every metric, filter, scope, time range, sort and output requirement."
                        )
                    record("v2_compiler_miss", None, attempt, error=last_error)
                    # Do not spend another execution attempt asking the model to
                    # choose a route it has already chosen incorrectly. Re-plan
                    # once in the same attempt with a deterministic SQL route.
                    force_sql = True
                    unified = ask_model(
                        "planner",
                        UnifiedQueryPlan,
                        {
                            **context,
                            "feedback": feedback,
                            "forced_route": "sql",
                        },
                    )
                    record(
                        "v2_sql_fallback_plan",
                        None,
                        attempt,
                        unified_plan=_dump(unified),
                    )
                    if unified.status == "clarify":
                        return {
                            "status": "clarify",
                            "answer": unified.clarification,
                            "explanation": unified.method,
                            "request_id": request_id,
                        }
                    if unified.route != "sql" or unified.sql_plan is None:
                        raise ContractError(
                            "Planner must return route=sql after compiler miss"
                        )
                    candidate = unified.sql_plan
                    strategy = None
                    record("v2_route_fallback", candidate, attempt, route="sql")
                else:
                    record("v2_compiled", candidate, attempt, strategy=strategy)
            else:
                candidate = unified.sql_plan

            candidate_hash, duplicate_failed, candidate_count = (
                repair_tracker.register_candidate(candidate)
            )
            if duplicate_failed:
                raise RuntimeError(
                    "SQL repair repeated a previously failed candidate "
                    f"(sql_hash={candidate_hash}, occurrences={candidate_count})"
                )
            candidate, parameters = checked(candidate)
            record("sql_generated", candidate, attempt, route=unified.route)

            if dry_run is not None:
                last_phase = "dry_run"
                dry_run_result = dry_run(candidate.sql, parameters=parameters)
                record(
                    "v2_dry_run_passed",
                    candidate,
                    attempt,
                    sql_hash=dry_run_result.get("sql_hash"),
                    bigquery_job_id=dry_run_result.get("bigquery_job_id"),
                    bytes_processed=dry_run_result.get("bytes_processed"),
                )

            last_phase = "independent_review"
            review_feedback: list[str] = []
            for review_attempt in range(1, 3):
                proposed_raw = ask_model(
                    "reviewer",
                    SemanticReview,
                    {
                        **context,
                        "unified_plan": _dump(unified),
                        "candidate": _dump(candidate),
                        "review_feedback": review_feedback,
                    },
                )
                proposed = coerce_semantic_review(proposed_raw)
                try:
                    validate_semantic_review(proposed, candidate)
                    semantic_review = proposed
                    break
                except (ContractError, ValidationError, ValueError) as exc:
                    review_feedback.append(str(exc)[:1600])
                    record(
                        "v2_review_contract_retry",
                        candidate,
                        attempt,
                        review_attempt=review_attempt,
                        error=str(exc)[:1600],
                    )
            if semantic_review is None:
                details = " | ".join(review_feedback[-2:])
                raise ContractError(
                    "Reviewer contract could not be validated"
                    + (f": {details}" if details else "")
                )
            record(
                "v2_review",
                candidate,
                attempt,
                decision=semantic_review.decision,
                reasons=semantic_review.reasons,
            )
            if semantic_review.decision == "clarify":
                return {
                    "status": "clarify",
                    "answer": semantic_review.clarification,
                    "explanation": "; ".join(semantic_review.reasons),
                    "request_id": request_id,
                }
            if semantic_review.decision != "approve":
                review_error = ContractError(
                    "Independent reviewer rejected the candidate: "
                    + "; ".join(semantic_review.reasons)[:1800]
                )
                last_error = str(review_error)
                last_diagnostic = repair_tracker.capture(
                    "independent_review", review_error, candidate
                )
                feedback.append(last_error)
                record(
                    "v2_business_verification_failed",
                    candidate,
                    attempt,
                    diagnostic=last_diagnostic.payload(),
                )
                continue

            kept, discarded = normalize_policy_disclosure(
                policy, semantic_review.applied_defaults
            )
            semantic_review = semantic_review.model_copy(
                update={"applied_defaults": kept}
            )
            if discarded:
                record("v2_disclosure_normalized", candidate, attempt, discarded=discarded)

            last_phase = "execution"
            result = executor(candidate.sql, parameters=parameters, max_rows=max_rows)
            if result.get("sql") and guard(result["sql"])[0] != candidate.sql:
                raise ContractError("Runtime SQL differs from reviewed SQL")
            record(
                "sql_executed",
                candidate,
                attempt,
                sql_hash=result.get("sql_hash"),
                bigquery_job_id=result.get("bigquery_job_id"),
                row_count=result.get("row_count"),
            )

            last_phase = "result_validation"
            review = build_deterministic_review(
                semantic_review,
                result,
                metadata,
            )
            validate_review(review, candidate, metadata)
            validate_result(review, result)
            record(
                "v2_output_contract_built",
                candidate,
                attempt,
                columns=[column.name for column in review.columns],
                grain=review.grain,
            )

            risk = assess_risk(
                unified,
                review,
                candidate.sql,
                result,
                grouped_limit=grouped_reference_max_rows,
            )
            reference_job = None
            verified = False
            required_fields: list[str] = []
            if risk.verification_mode == "grouped":
                last_phase = "grouped_reference"
                reference_feedback: list[str] = []
                seen_reference_sql: set[str] = set()
                for semantic_attempt in range(1, 3):
                    reference_plan = ask_model(
                        "reference",
                        SQLPlan,
                        {
                            **context,
                            "verification_mode": "grouped",
                            "output_columns": [
                                _dump(column) for column in review.columns
                            ],
                            "grain": review.grain,
                            "method": unified.method,
                            "requirements": unified.requirements,
                            "assumptions": unified.assumptions,
                            "reference_row_limit": grouped_reference_max_rows,
                            "reference_feedback": reference_feedback.copy(),
                        },
                    )
                    reference_key = " ".join(reference_plan.sql.split()).casefold()
                    if reference_key in seen_reference_sql:
                        raise ReferenceMismatch(
                            "Grouped reference repeated the same business "
                            "formulation after disagreement"
                        )
                    seen_reference_sql.add(reference_key)
                    reference_plan, reference_parameters, reference = (
                        execute_reference_with_repair(
                            reference_plan,
                            mode="grouped",
                            unified_plan=unified,
                            primary_plan=candidate,
                            primary_parameters=parameters,
                            row_limit=grouped_reference_max_rows + 1,
                            attempt=attempt,
                        )
                    )
                    last_phase = "grouped_reference"
                    try:
                        compare_grouped(review, result, reference)
                    except ReferenceMismatch as exc:
                        record(
                            "v2_reference_business_mismatch",
                            reference_plan,
                            attempt,
                            semantic_attempt=semantic_attempt,
                            error=str(exc),
                        )
                        if semantic_attempt >= 2:
                            raise
                        reference_feedback.append(
                            str(exc)
                            + ". Re-derive the disagreeing output from the "
                            "current question and exact catalog definition. "
                            "Keep the approved grain and output aliases. Do "
                            "not copy the primary SQL and do not weaken any "
                            "business filter."
                        )
                        continue
                    reference_job = reference.get("bigquery_job_id")
                    verified = True
                    record(
                        "v2_reference_executed",
                        reference_plan,
                        attempt,
                        mode="grouped",
                        semantic_attempt=semantic_attempt,
                    )
                    break
            elif risk.verification_mode == "scalar":
                last_phase = "scalar_reference"
                required_fields = required_reference_fields(
                    review,
                    result,
                    explicit_optout=True,
                )
                if required_fields:
                    verification = ask_model(
                        "reference",
                        Verification,
                        {
                            **context,
                            "verification_mode": "scalar",
                            "required_fields": required_fields,
                            "output_columns": [_dump(column) for column in review.columns],
                            "method": unified.method,
                            "assumptions": unified.assumptions,
                        },
                    )
                    validate_verification(review, verification)
                    validate_reference_coverage(review, verification, required_fields)
                    reference_plan, reference_parameters, reference = (
                        execute_reference_with_repair(
                            verification.query,
                            mode="scalar",
                            unified_plan=unified,
                            primary_plan=candidate,
                            primary_parameters=parameters,
                            row_limit=2,
                            attempt=attempt,
                        )
                    )
                    last_phase = "scalar_reference"
                    verify_comparisons(verification, result, reference)
                    reference_job = reference.get("bigquery_job_id")
                    verified = True
                    record("v2_reference_executed", reference_plan, attempt, mode="scalar")

            result["column_metadata"] = [_dump(column) for column in review.columns]
            result["request_id"] = request_id
            result["parameter_types"] = {p.name: p.data_type for p in candidate.parameters}
            result["adaptive_verification"] = {
                "pipeline_version": "v2",
                "route": unified.route,
                "attempts": attempt,
                "review_approved": True,
                "risk": _dump(risk),
                "independent_query_job_id": reference_job,
                "verification_coverage": (
                    "all_output_rows_by_grain"
                    if verified and risk.verification_mode == "grouped"
                    else "scalar"
                    if verified
                    else "local_checks_only"
                ),
                "required_reference_fields": required_fields,
                "checks": [_dump(check) for check in review.checks],
                "request_policy": policy.payload(),
                "method": review.method_summary,
                "applied_defaults": review.applied_defaults,
                "assumptions": review.assumptions,
            }
            response = {
                "sql": result.get("sql", candidate.sql),
                "parameters": {p.name: p.value for p in candidate.parameters},
                "sql_hash": result.get("sql_hash"),
                "data": result,
                "request_id": request_id,
                "explanation": review.method_summary,
            }
            rows = result.get("rows", [])
            if not rows:
                return {
                    **response,
                    "status": "no_rows",
                    "answer": _append_disclosure(
                        "Truy vấn không có dòng phù hợp với các điều kiện đã chọn.",
                        review,
                        policy,
                    ),
                }
            if all(value is None for row in rows for value in row.values()):
                return {
                    **response,
                    "status": "no_rows",
                    "answer": _append_disclosure(
                        "Kết quả tổng hợp đều NULL; không được suy ra bằng 0.",
                        review,
                        policy,
                    ),
                }

            deterministic = format_simple_scalar(question, review, result)
            if deterministic is not None:
                answer_text = deterministic
                limitations: list[str] = []
            else:
                approved = candidate.model_copy(update={"explanation": review.method_summary})
                try:
                    answer = _call_answerer(answerer, question, approved, result)
                    answer_text = answer.answer
                    limitations = list(answer.limitations)
                except Exception as exc:
                    log.warning("V2 Answerer failed: %s", type(exc).__name__)
                    answer_text = (
                        "Đã truy vấn và kiểm tra kết quả; chưa tạo được phần diễn giải. "
                        "Vui lòng xem bảng dữ liệu bên dưới."
                    )
                    limitations = ["Answerer không phản hồi thành công."]
            if risk.level == "high" and not verified:
                limitations.append(
                    "Truy vấn rủi ro cao đã qua SQL Guard và kiểm tra cục bộ, "
                    "nhưng hình dạng kết quả không phù hợp để đối chiếu độc lập tự động."
                )
            return {
                **response,
                "status": "ok",
                "answer": _append_disclosure(answer_text, review, policy),
                "limitations": limitations,
            }
        except AIServiceUnavailable as exc:
            record("v2_provider_unavailable", candidate, attempt, phase=last_phase, error=str(exc))
            return {
                "status": "error",
                "request_id": request_id,
                "answer": "Dịch vụ AI tạm thời không khả dụng. Chưa trả số liệu chưa kiểm chứng.",
                "explanation": f"{last_phase}: {exc}",
            }
        except (
            ContractError,
            ReferenceMismatch,
            ValidationError,
            ValueError,
            RuntimeError,
            *execution_errors,
        ) as exc:
            last_error = str(exc)[:8000]
            last_diagnostic = repair_tracker.capture(last_phase, exc, candidate)
            feedback.append(f"{last_phase}: {last_error}")
            record(
                "v2_repair_diagnostic",
                candidate,
                attempt,
                diagnostic=last_diagnostic.payload(),
                repair_history=repair_tracker.failures.copy(),
            )
            primary_technical_phase = not last_phase.startswith("reference_") and (
                last_phase not in {"grouped_reference", "scalar_reference"}
            )
            if (
                last_diagnostic.repairable
                and candidate is not None
                and unified is not None
                and primary_technical_phase
            ):
                pending_repair = (candidate, unified, last_diagnostic)
                switched = False
                if (
                    repair_tracker.should_switch_model(last_diagnostic)
                    and switch_repair_model is not None
                ):
                    switched = bool(
                        switch_repair_model(
                            f"{last_diagnostic.category}:{last_diagnostic.signature}"
                        )
                    )
                    if switched:
                        record(
                            "v2_repair_model_switched",
                            candidate,
                            attempt,
                            diagnostic=last_diagnostic.payload(),
                        )
                if repair_tracker.should_stop(last_diagnostic) and not switched:
                    record(
                        "v2_repair_loop_stopped",
                        candidate,
                        attempt,
                        diagnostic=last_diagnostic.payload(),
                    )
                    break
                if max_attempts < repair_ceiling:
                    max_attempts += 1
            if last_phase in {
                "unified_planning",
                "dry_run",
                "execution",
                "reference_dry_run",
            } and isinstance(exc, execution_errors):
                lowered = last_error.casefold()
                if (
                    last_phase == "unified_planning"
                    and "expecting )" in lowered
                    and "token=']'" in lowered
                ):
                    feedback.append(
                        "GoogleSQL syntax repair: an array element or function "
                        "call is missing its closing parenthesis before `]`. "
                        "Balance every function parenthesis and array bracket. "
                        "For a monthly DATE series, prefer "
                        "UNNEST(GENERATE_DATE_ARRAY(DATE(start), DATE(end), "
                        "INTERVAL 1 MONTH)) instead of enumerating DATE values. "
                        "Preserve all requested months and business filters."
                    )
                elif "nested arrays are not supported" in lowered:
                    feedback.append(
                        "GoogleSQL syntax repair: GENERATE_DATE_ARRAY already "
                        "returns an array. Use UNNEST(GENERATE_DATE_ARRAY(...)) "
                        "without square brackets; never use "
                        "UNNEST([GENERATE_DATE_ARRAY(...)])."
                    )
                elif "timestamp_add does not support the month" in lowered:
                    feedback.append(
                        "GoogleSQL syntax repair: TIMESTAMP_ADD cannot add "
                        "MONTH. Convert the local boundary to DATE, use "
                        "DATE_ADD(date_value, INTERVAL 1 MONTH), then convert "
                        "that boundary to TIMESTAMP with the business timezone."
                    )
                elif "column name" in lowered and "ambiguous" in lowered:
                    feedback.append(
                        "GoogleSQL syntax repair: qualify every ambiguous field "
                        "with its table/CTE alias in SELECT, JOIN, WHERE and GROUP BY."
                    )
                elif (
                    "no matching signature for operator" in lowered
                    and any(
                        type_name in lowered
                        for type_name in ("date", "datetime", "timestamp")
                    )
                ):
                    feedback.append(
                        "GoogleSQL type repair: a temporal comparison uses "
                        "incompatible DATE, DATETIME or TIMESTAMP operands. Read "
                        "the actual field types from the Semantic Catalog and "
                        "convert both operands to one explicit type. For precise "
                        "event-time filtering, preserve the half-open interval "
                        "and convert local DATE boundaries with "
                        "TIMESTAMP(date_value, 'Asia/Ho_Chi_Minh'). If the "
                        "business comparison is date-only, use "
                        "DATE(timestamp_value, 'Asia/Ho_Chi_Minh') instead. "
                        "Do not change filters, grain or business definitions."
                    )
                if pending_repair is None and max_attempts < repair_ceiling:
                    max_attempts += 1
                    record(
                        "v2_execution_repair_reserved",
                        candidate,
                        attempt,
                        phase=last_phase,
                        added_attempt=max_attempts,
                    )
            if isinstance(exc, ReferenceMismatch):
                feedback.append(
                    "Independent grouped verification found that the primary "
                    "result has the wrong output key set or values. Keep the "
                    "requested grain exactly, constrain every fact-driving CTE "
                    "to the requested reporting period, and return only the "
                    "requested period/category keys. Do not remove or weaken "
                    "independent verification."
                )
                if max_attempts < repair_ceiling:
                    max_attempts += 1
                    record(
                        "v2_reference_repair_reserved",
                        candidate,
                        attempt,
                        phase=last_phase,
                        added_attempt=max_attempts,
                    )
            record("v2_repair", candidate, attempt, phase=last_phase, error=last_error)
            if last_phase == "compiler":
                force_sql = True

    return {
        "status": "error",
        "request_id": request_id,
        "error_type": (
            "technical_sql"
            if last_diagnostic is not None and last_diagnostic.repairable
            else "business_verification"
        ),
        "answer": (
            "SQL chưa vượt qua kiểm tra kỹ thuật sau các lần sửa có giới hạn. "
            "Không có truy vấn chưa hợp lệ nào được thực thi."
            if last_diagnostic is not None and last_diagnostic.repairable
            else "Chưa kiểm chứng được nghiệp vụ của truy vấn. Không trả số liệu chưa kiểm chứng."
        ),
        "explanation": f"{last_phase}: {last_error}",
        "limitations": [
            "Kiểm tra kỹ thuật SQL chưa đạt."
            if last_diagnostic is not None and last_diagnostic.repairable
            else "Kiểm chứng nghiệp vụ chưa đạt."
        ],
        "repair_diagnostic": (
            last_diagnostic.payload() if last_diagnostic is not None else None
        ),
    }


def ask_v2(question, *, history, request_id, executor, answerer, parse_parameters, stage_ms=None):
    """Production wiring for the only supported analytics pipeline."""

    from ..ai_provider import (
        close_ai_client,
        create_ai_client,
        generate_structured,
        provider_session,
    )
    from ..semantic_metadata import build_analysis_metadata
    from ..analysis_validator import validate_analysis_plan
    from ..bigquery_runtime import (
        BigQueryExecutionError,
        BigQuerySQLRejected,
        bigquery_dataset_id,
        check_bigquery_sql,
        dry_run_bigquery_sql,
    )
    from ..config import load_settings
    from ..prompt_loader import load_prompt
    from ..semantic import catalog
    from ..sql_audit import write_sql_audit
    from ..sql_generator import validate_generated_sql

    settings = load_settings()
    data = catalog()
    dataset = bigquery_dataset_id()
    metadata = dict(data)
    metadata["observed_dimension_values"] = build_analysis_metadata(data).get(
        "dimension_values", {}
    )
    registry = default_registry()

    def model(stage: str, cls: type, payload: dict):
        handle = create_ai_client(settings)
        try:
            return generate_structured(
                handle,
                instructions=load_prompt(f"{stage}.txt"),
                contents=json.dumps(payload, ensure_ascii=False, default=str),
                output_model=cls,
            )
        finally:
            close_ai_client(handle)

    def compile_analysis(plan):
        validated = validate_analysis_plan(plan, data)
        candidate, strategy = registry.compile(validated, data, dataset)
        if candidate is not None:
            validate_generated_sql(validated, candidate, data)
        return candidate, strategy

    with provider_session(settings) as session:
        response = run_v2(
            question,
            history=history,
            metadata=metadata,
            dataset=dataset,
            request_id=request_id,
            ask_model=model,
            compiler=compile_analysis,
            guard=check_bigquery_sql,
            parse_parameters=parse_parameters,
            executor=executor,
            dry_run=dry_run_bigquery_sql,
            answerer=answerer,
            audit=write_sql_audit,
            max_rows=settings.max_rows,
            attempts=settings.adaptive_max_attempts,
            execution_errors=(BigQueryExecutionError, BigQuerySQLRejected, TimeoutError),
            grouped_reference_max_rows=settings.adaptive_grouped_reference_max_rows,
            stage_ms=stage_ms,
            switch_repair_model=session.advance_for_repair,
        )
        telemetry = session.telemetry()
        write_sql_audit(
            event="v2_provider_usage",
            request_id=request_id,
            question=question,
            sql="",
            parameters={},
            explanation="",
            attempt=0,
            details=telemetry,
        )
        if "data" in response:
            response["data"]["adaptive_verification"]["provider_usage"] = telemetry
        return response
