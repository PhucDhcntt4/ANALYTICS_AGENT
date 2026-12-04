"""Natural-language question to validated AnalysisPlan."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from .ai_provider import close_ai_client, create_ai_client, generate_structured
from .analysis_plan import (
    AnalysisPlan,
    DimensionRequest,
    EventCondition,
    FilterCondition,
    SortSpec,
)
from .analysis_validator import AnalysisValidationError, validate_analysis_plan
from .business_dictionary import (
    build_business_dictionary,
    retrieve_business_terms,
)
from .config import load_settings, ROOT
from .prompt_loader import render_prompt
from .semantic import catalog
from .semantic_resolver import (
    normalize_customer_scope_filters,
    normalize_named_scope_references,
    normalize_redundant_scopes,
)

log = logging.getLogger(__name__)


def _normalize_composite_metric_plan(
    plan: AnalysisPlan,
    metadata: dict[str, Any],
) -> AnalysisPlan:
    """Normalize catalog-declared composite reports to their documented grain.

    A composite metric can expose several calculated columns even though the
    user's wording mentions their underlying dimensions. Those dimensions must
    not accidentally change the report grain (for example, province is a set
    of count columns in the monthly ecommerce report, not a GROUP BY key).
    """

    composite = [
        metric
        for metric in plan.metrics
        if metadata["metrics"].get(metric.name, {})
        .get("compiler", {})
        .get("type")
        == "monthly_ecommerce_customer_report"
    ]
    if not composite:
        return plan

    time_dimension = next(
        (
            dimension
            for dimension in plan.dimensions
            if dimension.field == "order_items.ngay_gio_don"
        ),
        None,
    )
    if time_dimension is None:
        time_dimension = DimensionRequest(
            field="order_items.ngay_gio_don",
            time_grain="month",
            alias="period_month",
        )
    else:
        time_dimension = time_dimension.model_copy(
            update={"time_grain": "month", "alias": "period_month"}
        )
    # Province names in this report describe requested output counters, not a
    # population restriction. Ecommerce scope is intrinsic to the composite
    # metric and is compiled from the catalog definition below.
    province_outputs = {"Hồ Chí Minh", "Hà Nội", "Đồng Nai"}
    filters = []
    for condition in plan.filters:
        values = (
            set(condition.value)
            if isinstance(condition.value, list)
            else {condition.value}
        )
        if (
            condition.field == "customers.tinh_thanh_moi"
            and condition.operator == "in"
            and values == province_outputs
        ):
            continue
        filters.append(condition)
    normalized_metrics = [
        metric.model_copy(update={"scope": None})
        if metric in composite
        else metric
        for metric in plan.metrics
    ]
    return plan.model_copy(
        update={
            "metrics": normalized_metrics,
            "dimensions": [time_dimension],
            "filters": filters,
            "calculations": [],
            "event_conditions": [],
            "concepts": [],
            "scopes": [],
            "event_any_groups": [],
            "sort": [SortSpec(field="period_month", direction="asc")],
        }
    )


_QUESTION_DATE_RE = re.compile(
    r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4})(?!\d)"
)
_END_OF_MONTH_RE = re.compile(
    r"hết\s+tháng\s+(\d{1,2})/(\d{4})",
    re.IGNORECASE,
)


def build_analysis_metadata(
    semantic_catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Expose semantic intent metadata without SQL expressions."""

    data = semantic_catalog or catalog()
    tables = {
        table_name: {
            "description": table["description"],
            "primary_key": table["primary_key"],
            "columns": {
                column_name: {
                    "data_type": column["data_type"],
                    "semantic_type": column.get("semantic_type", "unknown"),
                    "description": column["description"],
                }
                for column_name, column in table["columns"].items()
            },
        }
        for table_name, table in data["tables"].items()
    }
    metrics = {
        metric_name: {
            "description": metric["description"],
            "source": metric["source"],
            **(
                {"time_column": metric["time_column"]}
                if "time_column" in metric
                else {}
            ),
        }
        for metric_name, metric in data["metrics"].items()
    }
    dimension_values = {}
    try:
        raw_values = json.loads((ROOT / 'semantics/dimension_values.json').read_text(encoding='utf-8'))
        for reference, item in raw_values.get('dimension_values', {}).items():
            # Only categorical schema-approved values, never phone/IDs.
            table, col = reference.split('.', 1)
            if col in data['tables'].get(table, {}).get('distinct_allowed', []) and col not in {'phone','id','nvbh'}:
                dimension_values[reference] = {'values': item.get('values', [])[:200], 'truncated': item.get('truncated', False) or len(item.get('values', [])) > 200}
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return {
        "business_notes": data["business"].get("notes", []),
        "query_policy": data["business"].get("query_policy", {}),
        "default_filters": data["business"].get("default_filters", {}),
        "date_interval": data["business"].get("date_interval", "half_open"),
        "dimension_values": dimension_values,
        "entities": data.get("entities", {}),
        "dimensions": data.get("dimensions", {}),
        "metrics": metrics,
        "filter_rules": data.get("filter_rules", {}),
        "business_concepts": data.get("business_concepts", {}),
        "relationships": data.get("relationships", []),
        "tables": tables,
        "dimension_aliases": data.get("business", {}).get(
            "dimension_aliases",
            {},
        ),
        "business_dictionary": build_business_dictionary(data),
        "timezone": data["business"]["timezone"],
        "currency": data["business"]["currency"],
    }


def _conversation_history(
    history: list[dict[str, Any]] | None,
) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for message in history or []:
        role = str(message.get("role", "")).strip().lower()
        content = str(message.get("content", "")).strip()
        if role not in {"user", "assistant"} or not content:
            continue
        normalized.append({"role": role, "content": content[:4000]})
    return normalized[-8:]


def _next_month_start(year: int, month: int) -> date:
    if month == 12:
        return date(year + 1, 1, 1)
    return date(year, month + 1, 1)


def _expected_question_dates(question: str) -> set[str]:
    """Extract explicit half-open boundaries stated by the user."""

    expected: set[str] = set()
    lowered = question.casefold()
    for match in _QUESTION_DATE_RE.finditer(question):
        day, month, year = (int(item) for item in match.groups())
        value = date(year, month, day)
        prefix = lowered[max(0, match.start() - 24) : match.start()]
        if re.search(r"(?:đến\s+)?hết(?:\s+ngày)?\s*$", prefix):
            value += timedelta(days=1)
        expected.add(value.isoformat())
    for match in _END_OF_MONTH_RE.finditer(question):
        month, year = (int(item) for item in match.groups())
        expected.add(_next_month_start(year, month).isoformat())
    return expected


def _inclusive_upper_bound_dates(question: str) -> set[str]:
    """Return explicit dates introduced as natural-language upper bounds."""

    result: set[str] = set()
    lowered = question.casefold()
    for match in _QUESTION_DATE_RE.finditer(question):
        prefix = lowered[max(0, match.start() - 30) : match.start()]
        if not re.search(
            r"(?:đến|tới|cho\s+đến|cho\s+tới)(?:\s+hết)?(?:\s+ngày)?\s*$",
            prefix,
        ):
            continue
        day, month, year = (int(item) for item in match.groups())
        result.add(date(year, month, day).isoformat())
    return result


def _plan_date_values(plan: AnalysisPlan) -> set[str]:
    result: set[str] = set()

    def collect(value: Any) -> None:
        values = value if isinstance(value, list) else [value]
        for item in values:
            if not isinstance(item, str):
                continue
            match = re.match(r"^(\d{4}-\d{2}-\d{2})", item.strip())
            if match:
                result.add(match.group(1))

    for condition in plan.filters:
        collect(condition.value)
    for calculation in plan.calculations:
        for condition in calculation.filters:
            collect(condition.value)
    for event in plan.event_conditions:
        for condition in event.filters:
            collect(condition.value)
    for scope in plan.scopes:
        for condition in scope.filters:
            collect(condition.value)
        if scope.time_range:
            collect(scope.time_range.start)
            collect(scope.time_range.end)
    if plan.time_range:
        collect(plan.time_range.start)
        collect(plan.time_range.end)
    return result


def _validate_question_date_coverage(
    question: str,
    plan: AnalysisPlan,
) -> None:
    if plan.status != "analysis" or not plan.event_conditions:
        return
    expected = _expected_question_dates(question)
    actual = _plan_date_values(plan)
    upper_bounds = _inclusive_upper_bound_dates(question)
    missing = []
    for expected_date in sorted(expected):
        if expected_date in actual:
            continue
        if expected_date in upper_bounds:
            next_day = (
                date.fromisoformat(expected_date) + timedelta(days=1)
            ).isoformat()
            if next_day in actual:
                continue
        missing.append(expected_date)
    if missing:
        raise AnalysisValidationError(
            "AnalysisPlan làm mất hoặc đổi sai mốc thời gian từ câu hỏi: "
            f"{missing}. Phải giữ đúng năm và dùng end-exclusive cho 'đến hết'."
        )


def _normalize_filter_aliases(
    plan: AnalysisPlan,
    semantic_catalog: dict[str, Any],
) -> AnalysisPlan:
    """Translate user-facing filter labels to physical catalog values."""

    aliases_by_field = semantic_catalog.get("business", {}).get(
        "dimension_aliases",
        {},
    )
    if not aliases_by_field:
        return plan

    def normalize_condition(condition: FilterCondition) -> FilterCondition:
        raw_aliases = aliases_by_field.get(condition.field, {})
        lookup = {
            str(alias).strip().casefold(): physical_value
            for alias, physical_value in raw_aliases.items()
        }

        def normalize_value(value: Any) -> Any:
            if not isinstance(value, str):
                return value
            return lookup.get(value.strip().casefold(), value)

        value = condition.value
        if isinstance(value, list):
            value = [normalize_value(item) for item in value]
        else:
            value = normalize_value(value)
        return condition.model_copy(update={"value": value})

    normalized_filters = [
        normalize_condition(condition)
        for condition in plan.filters
    ]
    normalized_calculations = [
        calculation.model_copy(
            update={
                "filters": [
                    normalize_condition(condition)
                    for condition in calculation.filters
                ]
            }
        )
        for calculation in plan.calculations
    ]
    normalized_events = []
    used_event_names: set[str] = set()
    for index, event in enumerate(plan.event_conditions, start=1):
        event_name = event.name
        if event_name in used_event_names:
            event_name = f"{event_name}_{index}"
        used_event_names.add(event_name)
        normalized_events.append(
            event.model_copy(
                update={
                    "name": event_name,
                    "filters": [
                        normalize_condition(condition)
                        for condition in event.filters
                    ],
                }
            )
        )

    return plan.model_copy(
        update={
            "filters": normalized_filters,
            "calculations": normalized_calculations,
            "event_conditions": normalized_events,
            "scopes": [scope.model_copy(update={"filters": [normalize_condition(f) for f in scope.filters]}) for scope in plan.scopes],
        }
    )


def _normalize_customer_level_exclusions(
    plan: AnalysisPlan,
    semantic_catalog: dict[str, Any],
) -> AnalysisPlan:
    """Lift line-level wholesale exclusions to the customer entity grain."""

    if plan.status != "analysis" or plan.entity != "customer":
        return plan
    wholesale_fields = {
        reference
        for reference, rule in semantic_catalog.get("filter_rules", {}).items()
        if rule.get("true_meaning") == "wholesale"
    }
    if not wholesale_fields:
        return plan

    requested_fields: set[str] = set()

    def keep(condition: FilterCondition) -> bool:
        if (
            condition.field in wholesale_fields
            and condition.operator == "ne"
            and condition.value is True
        ):
            requested_fields.add(condition.field)
            return False
        return True

    filters = [condition for condition in plan.filters if keep(condition)]
    calculations = [
        calculation.model_copy(
            update={
                "filters": [
                    condition
                    for condition in calculation.filters
                    if keep(condition)
                ]
            }
        )
        for calculation in plan.calculations
    ]
    scopes = [
        scope.model_copy(
            update={
                "filters": [
                    condition
                    for condition in scope.filters
                    if keep(condition)
                ]
            }
        )
        for scope in plan.scopes
    ]
    events = list(plan.event_conditions)

    existing_wholesale_exclusions = {
        condition.field
        for event in events
        if event.quantifier == "not_exists" and not event.scope and len(event.filters) == 1
        for condition in event.filters
        if condition.operator == "eq" and condition.value is True
    }
    for reference in sorted(requested_fields - existing_wholesale_exclusions):
        table_name = reference.split(".", 1)[0]
        events.append(
            EventCondition(
                name=f"exclude_{_safe_event_name(reference)}",
                source=table_name,
                quantifier="not_exists",
                event_type="transaction",
                filters=[
                    FilterCondition(
                        field=reference,
                        operator="eq",
                        value=True,
                        source="user",
                    )
                ],
            )
        )

    return plan.model_copy(
        update={
            "filters": filters,
            "calculations": calculations,
            "event_conditions": events,
            "scopes": scopes,
        }
    )


def _safe_event_name(reference: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", reference).strip("_")


def _apply_concept_aliases(
    question: str,
    plan: AnalysisPlan,
    semantic_catalog: dict[str, Any],
) -> AnalysisPlan:
    """Attach catalog concepts explicitly named in the user question."""

    if plan.status != "analysis":
        return plan
    # Only add field-presence concepts when the utterance explicitly asks for
    # a customer filter (not when merely selecting/counting a phone column).
    if plan.entity != 'customer' or not any(d.field == 'customers.id' for d in plan.dimensions):
        return plan
    lowered = question.casefold()
    concepts = list(plan.concepts)

    # Catalog-driven business filters are deterministic safeguards for
    # explicit user wording. They prevent an LLM retry from accidentally
    # dropping customer-level exclusions while repairing unrelated fact
    # scopes. Field-presence concepts remain handled below because wording
    # about a phone can also mean an output column rather than a filter.
    events = list(plan.event_conditions)
    for concept_name, definition in semantic_catalog.get(
        "business_concepts", {}
    ).items():
        concept_type = definition.get("type")
        if concept_type not in {"filter", "event_exclusion"}:
            continue
        if definition.get("entity") not in {None, plan.entity}:
            continue
        aliases = definition.get("aliases", [])
        matched = any(
            isinstance(alias, str)
            and alias.strip()
            and alias.strip().casefold() in lowered
            for alias in aliases
        )
        explicitly_selected = concept_name in concepts
        if not matched and not (
            concept_type == "event_exclusion" and explicitly_selected
        ):
            continue
        if concept_type == "filter":
            if concept_name not in concepts:
                concepts.append(concept_name)
            continue

        # event_exclusion is a catalog shorthand. Materialize it as a
        # customer-level NOT EXISTS event and remove the shorthand from the
        # normal concept list before deterministic compilation.
        concepts = [name for name in concepts if name != concept_name]
        event_name = f"exclude_{concept_name}"
        if not any(event.name == event_name for event in events):
            events.append(
                EventCondition(
                    name=event_name,
                    source=definition["source"],
                    quantifier="not_exists",
                    event_type=definition.get("event_type", "transaction"),
                    filters=[
                        FilterCondition.model_validate(condition)
                        for condition in definition.get(
                            "required_filters", []
                        )
                    ],
                )
            )
    # Selecting/returning the phone column must not silently become a cohort
    # filter. Trust only an explicit filtering action together with a phone
    # presence phrase, and override any phone concept guessed by the LLM.
    plain = "".join(
        character
        for character in unicodedata.normalize("NFD", question.casefold())
        if unicodedata.category(character) != "Mn"
    ).replace("đ", "d")
    filtering_action = re.search(r"\b(?:chi lay|loc|tim|chon)\b", plain)
    negative = filtering_action and re.search(
        r"\b(?:khong|chua)\s+co\s+(?:phone|so dien thoai)\b",
        plain,
    )
    positive = filtering_action and re.search(
        r"\bco\s+(?:phone|so dien thoai)\b",
        plain,
    ) and not negative
    concepts = [
        name
        for name in concepts
        if name not in {'customer_with_phone', 'customer_without_phone'}
    ]
    selected_phone_concept = (
        'customer_without_phone'
        if negative
        else 'customer_with_phone'
        if positive
        else None
    )
    if (
        selected_phone_concept
        and selected_phone_concept
        in semantic_catalog.get('business_concepts', {})
    ):
        concepts.append(selected_phone_concept)
    return plan.model_copy(
        update={'concepts': concepts, 'event_conditions': events}
    )


def plan_analysis(
    question: str,
    *,
    conversation_history: list[dict[str, Any]] | None = None,
    ai_client: Any | None = None,
    semantic_catalog: dict[str, Any] | None = None,
    max_attempts: int = 3,
) -> AnalysisPlan:
    """Create and validate semantic intent without generating SQL."""

    if not isinstance(question, str) or not question.strip():
        raise ValueError("Câu hỏi không được rỗng")
    if not 1 <= max_attempts <= 5:
        raise ValueError("max_attempts phải trong khoảng 1..5")

    metadata = semantic_catalog or catalog()
    instructions = render_prompt(
        "analysis_planner.txt",
        vietnam_date=datetime.now(ZoneInfo("Asia/Ho_Chi_Minh"))
        .date()
        .isoformat(),
    )
    analysis_metadata = build_analysis_metadata(metadata)
    planner_input = {
        "conversation_history": _conversation_history(conversation_history),
        "current_question": question.strip(),
        "semantic_matches": retrieve_business_terms(
            question,
            analysis_metadata["business_dictionary"],
        ),
        "metadata": analysis_metadata,
    }
    contents = json.dumps(planner_input, ensure_ascii=False, indent=2)
    handle = create_ai_client(load_settings(), injected_client=ai_client)

    try:
        for attempt in range(max_attempts):
            plan = None
            try:
                plan = generate_structured(
                    handle,
                    instructions=instructions,
                    contents=contents,
                    output_model=AnalysisPlan,
                )
                plan = _normalize_filter_aliases(plan, metadata)
                plan = _normalize_customer_level_exclusions(plan, metadata)
                plan = _apply_concept_aliases(question, plan, metadata)
                plan = _normalize_composite_metric_plan(plan, metadata)
                plan = normalize_customer_scope_filters(plan)
                plan = normalize_named_scope_references(plan)
                try:
                    plan, removed = normalize_redundant_scopes(plan, metadata)
                except (ValueError, KeyError, TypeError) as exc:
                    raise AnalysisValidationError(str(exc)) from exc
                if removed:
                    log.info("Removed equivalent unused scope definitions: %s", removed)
                _validate_question_date_coverage(question, plan)
                return validate_analysis_plan(plan, metadata)
            except (ValidationError, AnalysisValidationError) as exc:
                log.warning("AnalysisPlan validation failed (%s/%s): %s", attempt + 1, max_attempts, exc)
                if attempt == max_attempts - 1:
                    raise
                previous_plan = plan.model_dump_json(exclude_none=True) if plan is not None else "Unavailable (schema parse failed)"
                contents = (
                    "Yêu cầu và metadata ban đầu:\n"
                    f"{json.dumps(planner_input, ensure_ascii=False, indent=2)}\n\n"
                    f"AnalysisPlan trước không hợp lệ: {exc}\n"
                    f"JSON AnalysisPlan trước:\n{previous_plan}\n\n"
                    "Hãy sửa JSON trước dựa trên câu hỏi gốc; giữ nguyên tất cả điều kiện nghiệp vụ đúng. "
                    "Mỗi scope phải có ít nhất một tham chiếu .scope; sửa tham chiếu thiếu hoặc sai tên. "
                    "Chỉ bỏ scope lặp lại, không bỏ điều kiện riêng; không tự thêm metric để sử dụng scope. "
                    "Nếu dùng filters/time_range trực tiếp thì không khai báo scope trùng. "
                    "Trả AnalysisPlan đầy đủ, không viết SQL."
                )
    finally:
        close_ai_client(handle)

    raise RuntimeError("Không tạo được AnalysisPlan")
