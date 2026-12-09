import copy

import pytest

from src.analysis_plan import (
    AnalysisPlan,
    ComparisonSpec,
    DimensionRequest,
    FilterCondition,
    MetricRequest,
    SortSpec,
    TimeRange,
)
from src.analysis_validator import (
    AnalysisValidationError,
    validate_analysis_plan,
)
from src.semantic import catalog


def valid_plan() -> AnalysisPlan:
    return AnalysisPlan.model_validate(
        {
            "status": "analysis",
            "entity": "sales",
            "metrics": [{"name": "paid_sales_revenue"}],
            "dimensions": [
                {
                    "field": "order_items.ngay_gio_don",
                    "time_grain": "month",
                    "alias": "period_month",
                },
                {
                    "field": "order_items.kenh",
                    "alias": "channel_group",
                },
            ],
            "filters": [
                {
                    "field": "order_items.loai_don",
                    "operator": "eq",
                    "value": "Bán",
                }
            ],
            "concepts": ["valid_sale"],
            "time_range": {
                "field": "order_items.ngay_gio_don",
                "start": "2025-01-01T00:00:00+07:00",
                "end": "2026-01-01T00:00:00+07:00",
            },
            "sort": [{"field": "period_month", "direction": "asc"}],
        }
    )


def test_valid_monthly_revenue_plan_passes() -> None:
    plan = valid_plan()

    assert validate_analysis_plan(plan) is plan


def test_unknown_entity_is_rejected() -> None:
    plan = valid_plan().model_copy(update={"entity": "profit"})

    with pytest.raises(AnalysisValidationError, match="Entity.*không tồn tại"):
        validate_analysis_plan(plan)


def test_unknown_metric_is_rejected() -> None:
    plan = valid_plan().model_copy(
        update={"metrics": [MetricRequest(name="net_profit")]}
    )

    with pytest.raises(AnalysisValidationError, match="Metric.*không tồn tại"):
        validate_analysis_plan(plan)


def test_percentage_metric_must_keep_machine_readable_alias() -> None:
    plan = valid_plan().model_copy(
        update={
            "metrics": [
                MetricRequest(
                    name="revenue_contribution_pct",
                    alias="ty_trong",
                )
            ]
        }
    )

    with pytest.raises(AnalysisValidationError, match="phải giữ alias"):
        validate_analysis_plan(plan)


def test_percentage_metric_accepts_its_catalog_name_as_alias() -> None:
    plan = valid_plan().model_copy(
        update={
            "metrics": [
                MetricRequest(
                    name="revenue_contribution_pct",
                    alias="revenue_contribution_pct",
                )
            ]
        }
    )

    assert validate_analysis_plan(plan) is plan


def test_catalog_column_is_accepted_without_dimension_registration() -> None:
    plan = valid_plan().model_copy(
        update={
            "dimensions": [DimensionRequest(field="order_items.size")],
            "sort": [],
        }
    )

    assert validate_analysis_plan(plan) is plan


def test_customer_identifier_is_accepted_without_dimension_registration() -> None:
    plan = valid_plan().model_copy(
        update={
            "dimensions": [
                DimensionRequest(field="customers.id", alias="customer_id"),
                DimensionRequest(field="customers.phone", alias="phone"),
            ],
            "sort": [],
        }
    )

    assert validate_analysis_plan(plan) is plan


def test_unknown_dimension_column_is_still_rejected() -> None:
    plan = valid_plan().model_copy(
        update={
            "dimensions": [DimensionRequest(field="customers.missing")],
            "sort": [],
        }
    )

    with pytest.raises(AnalysisValidationError, match="Field.*không tồn tại"):
        validate_analysis_plan(plan)


def test_event_time_range_rejects_between_operator() -> None:
    payload = valid_plan().model_dump(mode="python")
    payload["event_conditions"] = [
                {
                    "name": "excluded_period",
                    "source": "order_items",
                    "quantifier": "not_exists",
                        "event_type": "transaction",
                    "filters": [
                        {
                            "field": "order_items.ngay_gio_don",
                            "operator": "between",
                            "value": [
                                "2026-10-01T00:00:00+07:00",
                                "2026-12-01T00:00:00+07:00",
                            ],
                        }
                    ],
                }
            ]
    plan = AnalysisPlan.model_validate(payload)

    with pytest.raises(AnalysisValidationError, match="không dùng BETWEEN"):
        validate_analysis_plan(plan)


def test_time_grain_on_categorical_dimension_is_rejected() -> None:
    plan = valid_plan().model_copy(
        update={
            "dimensions": [
                DimensionRequest(
                    field="order_items.kenh",
                    time_grain="month",
                )
            ],
            "sort": [],
        }
    )

    with pytest.raises(AnalysisValidationError, match="không phải time dimension"):
        validate_analysis_plan(plan)


def test_filter_with_unknown_field_is_rejected() -> None:
    plan = valid_plan().model_copy(
        update={
            "filters": [
                FilterCondition(
                    field="order_items.missing",
                    operator="eq",
                    value="Bán",
                )
            ]
        }
    )

    with pytest.raises(AnalysisValidationError, match="Field.*không tồn tại"):
        validate_analysis_plan(plan)


def test_contains_on_numeric_field_is_rejected() -> None:
    plan = valid_plan().model_copy(
        update={
            "filters": [
                FilterCondition(
                    field="order_items.qty",
                    operator="contains",
                    value="10",
                )
            ]
        }
    )

    with pytest.raises(AnalysisValidationError, match="Operator.*numeric"):
        validate_analysis_plan(plan)


def test_time_range_requires_time_column() -> None:
    plan = valid_plan().model_copy(
        update={
            "time_range": TimeRange(
                field="order_items.kenh",
                start="2025-01-01",
                end="2026-01-01",
            )
        }
    )

    with pytest.raises(AnalysisValidationError, match="không phải cột thời gian"):
        validate_analysis_plan(plan)


def test_unknown_business_concept_is_rejected() -> None:
    plan = valid_plan().model_copy(update={"concepts": ["vip_customer"]})

    with pytest.raises(AnalysisValidationError, match="Business concept.*không tồn tại"):
        validate_analysis_plan(plan)


def test_disconnected_tables_are_rejected() -> None:
    metadata = copy.deepcopy(catalog())
    metadata["relationships"] = []
    plan = valid_plan().model_copy(
        update={
            "dimensions": [
                DimensionRequest(
                    field="customers.tinh_thanh_moi",
                    alias="province",
                )
            ],
            "sort": [],
        }
    )

    with pytest.raises(AnalysisValidationError, match="Không có relationship"):
        validate_analysis_plan(plan, metadata)


def test_sort_field_must_exist_in_output() -> None:
    plan = valid_plan().model_copy(
        update={"sort": [SortSpec(field="unknown_alias", direction="desc")]}
    )

    with pytest.raises(AnalysisValidationError, match="Sort field.*không có"):
        validate_analysis_plan(plan)


def test_comparison_metric_must_be_selected() -> None:
    plan = valid_plan().model_copy(
        update={
            "comparison": ComparisonSpec(
                mode="year_over_year",
                metric="order_count",
            )
        }
    )

    with pytest.raises(AnalysisValidationError, match="Comparison metric"):
        validate_analysis_plan(plan)


def test_clarify_plan_does_not_require_catalog_references() -> None:
    plan = AnalysisPlan(
        status="clarify",
        clarification="Bạn muốn phân tích năm nào?",
    )

    assert validate_analysis_plan(plan) is plan
