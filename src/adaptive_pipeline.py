"""Adaptive orchestration: choose, review, execute, verify, bounded repair.

Dependencies are injectable so the control flow is testable without an API key
or BigQuery. Production always uses the existing read-only SQL guard/runtime.
"""
from __future__ import annotations

import json
import logging
from time import perf_counter
from functools import wraps
from datetime import datetime
from typing import Any, Callable
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from .adaptive_contract import (
    ContractError, Intent, Review, Verification, validate_review, validate_result, verify_comparisons,
    required_reference_fields, validate_reference_coverage, validate_verification,
    validate_comparison_specs, validate_comparison_population, validate_preserved_targets,
    normalize_review_filterability,
)
from .sql_plan import SQLPlan, validate_sql_plan_contract
from .prompt_loader import load_prompt
from .request_policy import resolve_request_policy, validate_policy_sql, normalize_policy_disclosure

log = logging.getLogger(__name__)


def _dump(obj):
    return obj.model_dump(mode='json') if obj is not None else None


def _append_disclosure(answer, review, policy):
    notes = []
    if policy.blanket_optout:
        notes.append('**Theo yêu cầu:** Không áp dụng các bộ lọc loại trừ mặc định; vẫn giữ các điều kiện được yêu cầu cụ thể.')
    if review.applied_defaults:
        notes.append('**Mặc định đã áp dụng:** ' + '; '.join(review.applied_defaults) + '.')
    if review.assumptions:
        notes.append('**Giả định phân tích:** ' + '; '.join(review.assumptions) + '.')
    if review.method_summary:
        notes.append('**Phương pháp:** ' + review.method_summary)
    return answer + ('\n\n' + '\n\n'.join(notes) if notes else '')


def run_adaptive(
    question: str, *, history: list[dict] | None, metadata: dict, dataset: str,
    request_id: str, ask_model: Callable, compiler: Callable, guard: Callable,
    parse_parameters: Callable, executor: Callable, answerer: Callable, audit: Callable,
    max_rows: int, attempts: int = 3, allow_flexible_sql: bool = True,
    execution_errors: tuple[type[Exception], ...] = (),
    discover_values: Callable | None = None,
    reference_attempts: int = 2, stage_ms: dict | None = None,
) -> dict:
    """All candidates (including compiled SQL) require independent approval.

    No query is executed for an unapproved candidate. SQL/result validation
    failures trigger bounded repair from original intent. Failed verification
    never returns an ordinary success or feeds the answerer.
    """
    if not 1 <= reference_attempts <= 3:
        raise ValueError("Reference attempts must be between 1 and 3")

    def timed(fn, stage):
        if stage_ms is None or fn is None:
            return fn
        @wraps(fn)
        def measured(*args, **kwargs):
            started = perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                stage_ms[stage] = stage_ms.get(stage, 0.0) + (perf_counter() - started) * 1000
        return measured

    ask_model = timed(ask_model, 'planner')
    compiler = timed(compiler, 'planner')
    discover_values = timed(discover_values, 'bigquery')
    executor = timed(executor, 'bigquery')
    answerer = timed(answerer, 'answerer')
    policy = resolve_request_policy(question, metadata)
    context = {
        'current_question': question,
        'conversation_history': (history or [])[-10:],
        'vietnam_date': datetime.now(ZoneInfo(metadata['business']['timezone'])).date().isoformat(),
        'dataset': dataset,
        'metadata': metadata,
        'request_policy': policy.payload(),
        'allow_flexible_sql': allow_flexible_sql,
        'live_discovery_available': discover_values is not None,
        'live_dimension_values': {},
    }
    if not 1 <= attempts <= 5:
        raise ValueError("Adaptive attempts must be between 1 and 5")
    feedback: list[str] = []
    intent = None
    previous = None
    route = None
    compiler_metadata = None
    review = None
    last_phase = 'planning'
    last_error = ''

    def ask(stage, cls, payload):
        return ask_model(stage, cls, {**context, **payload})

    def checked(plan):
        validate_sql_plan_contract(plan)
        if plan.status != 'sql':
            raise ContractError('Expected a SQL candidate, not internal clarification')
        sql, _, _ = guard(plan.sql)
        normalized = plan.model_copy(update={'sql': sql})
        validate_sql_plan_contract(normalized)
        parameters = parse_parameters(normalized.parameters)
        return normalized, parameters

    def record(event, plan, attempt, **details):
        audit(event=event, request_id=request_id, question=question,
              sql=plan.sql if plan else '',
              parameters={p.name: p.value for p in plan.parameters} if plan else {},
              explanation=plan.explanation if plan else '', attempt=attempt,
              details=details)

    record('adaptive_request_policy', None, 0, policy=policy.payload())
    for attempt in range(1, attempts + 1):
        candidate = None
        try:
            if intent is None:
                last_phase = 'intent'
                intent = ask('intent', Intent, {'feedback': feedback, 'previous_candidate': _dump(previous)})
                route = intent.route
                # Discovery is optional, bounded, and uses only catalog-approved
                # categorical fields through the existing guarded tool.
                if intent.discovery_fields:
                    if discover_values is None:
                        raise ContractError('Live dimension discovery is unavailable')
                    for field in intent.discovery_fields:
                        try:
                            table, column = field.split('.')
                            allowed = metadata['tables'][table].get('distinct_allowed', [])
                        except (KeyError, ValueError):
                            raise ContractError('Unknown dimension discovery field') from None
                        if column not in allowed or column.lower() in {'phone','id','nvbh','order_id','line_id','ma_don'}:
                            raise ContractError('Dimension discovery field is not approved')
                        observed = context['live_dimension_values']
                        if field not in observed:
                            if len(observed) >= 3:
                                raise ContractError('Dimension discovery budget exhausted')
                            observed[field] = discover_values(table, column)
                            record('adaptive_discovery', None, attempt, field=field,
                                   value_count=len(observed[field].get('values', [])),
                                   truncated=observed[field].get('truncated'))
                    # Let the planner use the newly observed values before
                    # constructing SQL, without spending an execution attempt.
                    intent = ask('intent', Intent, {'feedback': feedback + ['Use the live dimension values already retrieved; do not request additional fields in this response.'], 'previous_candidate': _dump(previous)})
                    if any(f not in context['live_dimension_values'] for f in intent.discovery_fields):
                        raise ContractError('Unexpected extra discovery request after lookup')
                    route = intent.route
                record('adaptive_intent', None, attempt, intent=_dump(intent), policy=policy.payload())
            if intent.status == 'analysis':
                last_phase = 'generation'
                # The legacy compiler auto-applies catalog defaults. Until it
                # can represent an explicit blanket opt-out, use the flexible
                # route rather than silently restoring those defaults.
                if route == 'compiler' and policy.blanket_optout:
                    record('adaptive_route_override', None, attempt, reason='Explicit opt-out requires a scope-safe route')
                    route = 'sql'
                if route == 'compiler' and previous is None:
                    try:
                        candidate, compiler_metadata = compiler(question, history, intent)
                    except (ValueError, RuntimeError, ValidationError) as exc:
                        feedback.append('Compiler could not represent this request: ' + str(exc)[:1200])
                        candidate = None
                    if candidate is None or candidate.status != 'sql':
                        candidate, compiler_metadata = None, None
                        route = 'sql'
                if candidate is None:
                    if not allow_flexible_sql:
                        return {'status':'error','answer':'Compiler chưa biểu diễn được yêu cầu. Chế độ sinh SQL linh hoạt đang tắt.', 'request_id':request_id}
                    route = 'sql'
                    candidate = ask('sql', SQLPlan, {'intent': _dump(intent), 'feedback': feedback, 'previous_candidate': _dump(previous)})
                candidate, params = checked(candidate)
                record('adaptive_candidate', candidate, attempt, route=route)
                last_phase = 'request_policy'
                validate_policy_sql(policy, candidate.sql)
            last_phase = 'semantic_review'
            review = ask('review', Review, {'intent': _dump(intent), 'candidate': _dump(candidate),
                'compiler_metadata': compiler_metadata, 'feedback': feedback})
            review, disabled_filters = normalize_review_filterability(review, metadata)
            if disabled_filters:
                record('adaptive_metadata_normalized', candidate, attempt,
                       disabled_filterable_columns=disabled_filters)
            # A reference is not part of the main SQL approval contract. It
            # may be superseded by the mandatory independent reference.
            validate_review(review.model_copy(update={'verification': None})
                            if review.decision == 'approve' else review, candidate, metadata)
            record('adaptive_review', candidate, attempt, verdict=review.decision, reasons=review.reasons,
                   method=review.method_summary, applied_defaults=review.applied_defaults,
                   assumptions=review.assumptions, checks=len(review.checks),
                   proposed_verification=bool(review.verification), columns=[_dump(c) for c in review.columns])
            if review.decision == 'approve':
                kept, discarded = normalize_policy_disclosure(policy, review.applied_defaults)
                if discarded:
                    record('adaptive_disclosure_normalized', candidate, attempt,
                           discarded_defaults=discarded, applied_defaults=kept)
                    review = review.model_copy(update={'applied_defaults': kept})
            if review.decision == 'clarify':
                return {'status':'clarify','answer':review.clarification,'explanation':'; '.join(review.reasons),'request_id':request_id}
            if review.decision != 'approve':
                last_error = '; '.join(review.reasons)
                feedback.append('Reviewer: ' + last_error[:2000])
                previous = candidate
                if review.decision == 'replan' or intent.status == 'clarify':
                    intent = None
                route, compiler_metadata = 'sql', None
                continue
            def check_reference(verification):
                plan, bound = checked(verification.query)
                validate_policy_sql(policy, plan.sql)
                if plan.sql == candidate.sql and bound == params:
                    raise ContractError('Verification query must be independently formulated')
                return plan, bound

            # The actual result shape decides whether an independently
            # generated reference is mandatory. A proposed Reviewer query
            # is never executed (or allowed to veto the main candidate)
            # when it will be superseded by that mandatory reference.
            last_phase = 'execution'
            result = executor(candidate.sql, parameters=params, max_rows=max_rows)
            if result.get('sql') and guard(result['sql'])[0] != candidate.sql:
                raise ContractError('Runtime SQL differs from the reviewed SQL')
            record('adaptive_executed', candidate, attempt, route=route, job_id=result.get('bigquery_job_id'), row_count=result.get('row_count'))
            last_phase = 'result_validation'
            validate_result(review, result)
            verification_job = None
            required_fields = required_reference_fields(review, result, explicit_optout=policy.blanket_optout)
            verification = review.verification
            verification_origin = 'reviewer' if verification else None
            if required_fields or verification is not None:
                # Both mandatory and Reviewer-proposed verification use the
                # same bounded LOCAL repair loop. A broken comparison schema,
                # guard rejection or reference runtime error is not evidence
                # that the approved primary query should be regenerated.
                mandatory = bool(required_fields)
                last_phase = 'independent_reference' if mandatory else 'verification_query'
                reference_feedback = []
                previous_reference = None
                previous_comparisons = None
                preserved = []
                reference = None
                proposal = None if mandatory else verification
                # Keep usable comparison targets on a technical retry; a
                # malformed/inapplicable proposal has no trustworthy targets.
                if proposal is not None:
                    try:
                        validate_comparison_specs(review, proposal.comparisons)
                        validate_comparison_population(proposal.comparisons, result)
                        preserved = list(proposal.comparisons)
                    except (ContractError, ValueError):
                        pass
                if mandatory and len(required_fields) > 32:
                    return {'status':'error','request_id':request_id,
                            'answer':'Chưa thể kiểm chứng đầy đủ báo cáo này.',
                            'explanation':f'independent_reference: {len(required_fields)} required scalar KPIs exceed the 32-comparison limit; batching is not implemented.',
                            'limitations':['Cần hỗ trợ đối chứng nhiều đợt; không bỏ qua KPI bắt buộc.']}
                for ref_attempt in range(1, reference_attempts + 1):
                    raw_reference = None
                    verification = None
                    try:
                        if ref_attempt == 1 and proposal is not None:
                            verification = proposal
                            reference_origin = 'reviewer'
                        else:
                            reference_origin = 'separate_model_call'
                            verification = ask('reference', Verification, {
                                'reference_mode': 'required_scalars' if mandatory else 'supplementary',
                                'required_scalar_columns': required_fields,
                                'output_columns': [_dump(c) for c in review.columns
                                                   if not mandatory or c.name in required_fields],
                                'selected_method_hint': review.method_summary,
                                'reference_feedback': reference_feedback,
                                'previous_reference': previous_reference,
                                'previous_comparisons': previous_comparisons,
                                'preserve_comparisons': [_dump(c) for c in preserved],
                                # Shape only, never main rows or actual KPI values.
                                'result_shape': {'single_row': len(result.get('rows', [])) == 1,
                                                 'empty': not result.get('rows'),
                                                 'truncated': bool(result.get('truncated'))},
                            })
                        raw_reference = verification.query
                        record('adaptive_reference_candidate', raw_reference, attempt,
                               required_fields=required_fields, reference_attempt=ref_attempt,
                               comparisons=[_dump(c) for c in verification.comparisons], origin=reference_origin)
                        validate_verification(review, verification)
                        validate_reference_coverage(review, verification, required_fields)
                        validate_comparison_population(verification.comparisons, result)
                        validate_preserved_targets(verification, preserved)
                        # Once comparison specs are usable, subsequent technical
                        # repairs may not silently discard or weaken them.
                        if not mandatory and not preserved:
                            preserved = list(verification.comparisons)
                        ver_plan, ver_params = check_reference(verification)
                        reference = executor(ver_plan.sql, parameters=ver_params, max_rows=2)
                        if reference.get('sql') and guard(reference['sql'])[0] != ver_plan.sql:
                            raise ContractError('Runtime verification SQL differs from reviewed SQL')
                        verification_job = reference.get('bigquery_job_id')
                        record('adaptive_verification_executed', ver_plan, attempt,
                               job_id=verification_job, origin=reference_origin, reference_attempt=ref_attempt)
                        reference_rows = reference.get('rows', [])
                        if reference.get('truncated') or len(reference_rows) != 1:
                            raise ContractError('Independent verification must return exactly one row')
                        if any(c.verification_column not in reference_rows[0] for c in verification.comparisons):
                            raise ContractError('Verification result missing alias')
                        break
                    except (ContractError, ValidationError, ValueError, RuntimeError, *execution_errors) as exc:
                        error = str(exc)[:2000]
                        record('adaptive_reference_repair', raw_reference, attempt,
                               reference_attempt=ref_attempt, origin=reference_origin, error=error,
                               comparisons=[_dump(c) for c in verification.comparisons] if verification else [])
                        reference_feedback.append(error)
                        # Do not supply a rejected copy of the primary SQL to
                        # the reference model, even as "previous_reference".
                        previous_reference = (_dump(raw_reference) if raw_reference is not None
                                              and raw_reference.sql != candidate.sql else None)
                        previous_comparisons = ([_dump(c) for c in verification.comparisons]
                                                if verification else None)
                        if ref_attempt == reference_attempts:
                            return {'status':'error','request_id':request_id,
                                    'answer':'Truy vấn chính đã chạy nhưng chưa kiểm chứng thành công. Không trả số liệu chưa xác minh.',
                                    'explanation':last_phase + ': ' + error,
                                    'limitations':['Truy vấn đối chứng chưa hợp lệ sau các lần sửa.']}
                verification_origin = reference_origin
                # A numerical discrepancy after valid comparison execution
                # is different from a failed verification proposal.
                last_phase = 'result_reconciliation'
                verify_comparisons(verification, result, reference)
            record('adaptive_validated', candidate, attempt, checks=len(review.checks), independent_query=bool(verification),
                   independent_reference_required=bool(required_fields), reference_origin=verification_origin,
                   reference_fields=required_fields, truncated=bool(result.get('truncated')))
            result['column_metadata'] = [_dump(c) for c in review.columns]
            result['request_id'] = request_id
            result['parameter_types'] = {p.name:p.data_type for p in candidate.parameters}
            result['adaptive_verification'] = {
                'route': route, 'attempts': attempt, 'review_approved': True,
                'checks': [_dump(c) for c in review.checks],
                'independent_query_job_id': verification_job,
                'reference_origin': verification_origin,
                'required_reference_fields': required_fields,
                'request_policy': policy.payload(),
                'verified_loaded_rows_only': bool(result.get('truncated')),
                'method': review.method_summary, 'applied_defaults': review.applied_defaults,
                'assumptions': review.assumptions,
            }
            response = {'sql':result.get('sql', candidate.sql), 'parameters':{p.name:p.value for p in candidate.parameters},
                        'sql_hash':result.get('sql_hash'), 'data':result, 'request_id':request_id,
                        'explanation':review.method_summary}
            if not result.get('rows'):
                return {**response, 'status':'no_rows', 'answer':_append_disclosure('Truy vấn không có dòng phù hợp.', review, policy)}
            if all(v is None for row in result['rows'] for v in row.values()):
                return {**response, 'status':'no_rows', 'answer':_append_disclosure('Kết quả tổng hợp đều NULL; không suy ra bằng 0.', review, policy)}
            approved = candidate.model_copy(update={'sql':response['sql'], 'explanation':review.method_summary})
            try:
                answer = answerer(question, approved, result)
            except Exception as exc:
                log.warning('Adaptive Answerer failed: %s', type(exc).__name__)
                return {**response,'status':'partial','answer':_append_disclosure('Đã truy vấn và kiểm tra kết quả; chưa tạo được diễn giải. Xem bảng dữ liệu.',review,policy),'limitations':['Answerer không phản hồi thành công.']}
            limitations = list(answer.limitations)
            if result.get('truncated'):
                limitations.append('Kiểm tra kết quả chỉ bao phủ các dòng đã tải; dữ liệu đã bị giới hạn.')
            return {**response, 'status':'ok','answer':_append_disclosure(answer.answer, review, policy),'limitations':limitations}
        except (ContractError, ValidationError, ValueError, RuntimeError, *execution_errors) as exc:
            last_error = str(exc)[:2000]
            # Do not send result rows, credentials, or arbitrary stack traces to a model.
            feedback.append(f'{last_phase}: {last_error}')
            record('adaptive_repair', candidate, attempt, phase=last_phase, error=last_error)
            previous = candidate or previous
            if last_phase == 'intent' or (intent is not None and intent.status == 'clarify'):
                intent = None
            route, compiler_metadata = 'sql', None
    return {'status':'error','request_id':request_id,
            'answer':'Chưa kiểm chứng được truy vấn sau các lần tự sửa. Không trả số liệu chưa xác minh.',
            'explanation':f'{last_phase}: {last_error}', 'limitations':['Kiểm chứng nghiệp vụ chưa đạt.']}


def ask_adaptive(question, *, history, request_id, executor, answerer, parse_parameters, stage_ms=None):
    # Imports are local so pure orchestration can be unit-tested offline.
    from .ai_provider import create_ai_client, close_ai_client, generate_structured
    from .analysis_planner import plan_analysis, build_analysis_metadata
    from .bigquery_runtime import bigquery_dataset_id, check_bigquery_sql, BigQueryExecutionError, BigQuerySQLRejected
    from .config import load_settings
    from .semantic import catalog
    from .sql_generator import validate_generated_sql
    from .structured_sql_compiler import compile_plan
    from .result_validator import output_metadata
    from .sql_audit import write_sql_audit
    from .tools import get_distinct_values

    settings = load_settings()
    data = catalog()
    dataset = bigquery_dataset_id()
    # Include bounded catalog-approved dimension values, not customer rows.
    metadata = dict(data)
    metadata['observed_dimension_values'] = build_analysis_metadata(data).get('dimension_values', {})
    def model(stage, cls, payload):
        handle = create_ai_client(settings)
        try:
            return generate_structured(handle, instructions=load_prompt(f'adaptive_{stage}.txt'),
                                       contents=json.dumps(payload, ensure_ascii=False, default=str), output_model=cls)
        finally:
            close_ai_client(handle)
    def compiler(q, conversation, intent):
        # Use original question; adaptive method is context, not a new user request.
        plan = plan_analysis(q, conversation_history=conversation, semantic_catalog=data, max_attempts=2)
        if plan.status != 'analysis': return None, None
        sql = compile_plan(plan, data, dataset)
        if sql is not None:
            validate_generated_sql(plan, sql, data)
        return sql, {'analysis_plan':_dump(plan), 'output_metadata':output_metadata(plan,data)}
    return run_adaptive(question, history=history, metadata=metadata, dataset=dataset,
                        request_id=request_id, ask_model=model, compiler=compiler,
                        guard=check_bigquery_sql, parse_parameters=parse_parameters, executor=executor,
                        answerer=answerer, audit=write_sql_audit, max_rows=settings.max_rows,
                        attempts=settings.adaptive_max_attempts, allow_flexible_sql=settings.allow_llm_sql_fallback,
                        execution_errors=(BigQueryExecutionError, BigQuerySQLRejected, TimeoutError),
                        stage_ms=stage_ms,
                        discover_values=lambda table, column: get_distinct_values(table, column, limit=50))
