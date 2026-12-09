import pytest
from pydantic import ValidationError

from src.analysis_plan import AnalysisPlan, FilterCondition, TimeRange


def valid_monthly_revenue_plan() -> dict:
    return {
        "status": "analysis",
        "entity": "sales",
        "metrics": [{"name": "sales_revenue"}],
        "dimensions": [
            {
                "field": "order_items.ngay_gio_don",
                "time_grain": "month",
                "alias": "period_month",
            },
            {"field": "order_items.kenh", "alias": "channel_group"},
        ],
        "filters": [
            {
                "field": "order_items.loai_don",
                "operator": "eq",
                "value": "Bán",
            }
        ],
        "time_range": {
            "field": "order_items.ngay_gio_don",
            "start": "2025-01-01T00:00:00+07:00",
            "end": "2026-01-01T00:00:00+07:00",
        },
        "sort": [{"field": "period_month", "direction": "asc"}],
        "explanation": "Doanh thu Bán theo tháng và kênh.",
    }


def test_accepts_monthly_revenue_analysis_plan() -> None:
    plan = AnalysisPlan.model_validate(valid_monthly_revenue_plan())

    assert plan.status == "analysis"
    assert plan.entity == "sales"
    assert plan.metrics[0].name == "sales_revenue"
    assert plan.dimensions[0].time_grain == "month"
    assert plan.time_range is not None
    assert plan.time_range.start == "2025-01-01T00:00:00+07:00"


def test_rejects_unsupported_filter_operator() -> None:
    with pytest.raises(ValidationError, match="operator"):
        FilterCondition.model_validate(
            {
                "field": "order_items.loai_don",
                "operator": "approximately",
                "value": "Bán",
            }
        )


def test_rejects_filter_without_field() -> None:
    with pytest.raises(ValidationError, match="field"):
        FilterCondition.model_validate(
            {"operator": "eq", "value": "Bán"}
        )


def test_rejects_time_range_when_end_is_not_after_start() -> None:
    with pytest.raises(ValidationError, match="end phải lớn hơn start"):
        TimeRange.model_validate(
            {
                "field": "order_items.ngay_gio_don",
                "start": "2025-12-01T00:00:00+07:00",
                "end": "2025-01-01T00:00:00+07:00",
            }
        )


@pytest.mark.parametrize(
    "invalid_field",
    ["ngay_gio_don", "order_items", "order_items.*", "a.b.c", "a-b.c"],
)
def test_rejects_field_outside_table_column_format(invalid_field: str) -> None:
    with pytest.raises(ValidationError, match="table.column"):
        FilterCondition.model_validate(
            {
                "field": invalid_field,
                "operator": "eq",
                "value": "Bán",
            }
        )


def test_rejects_analysis_plan_without_output_field() -> None:
    payload = valid_monthly_revenue_plan()
    payload["metrics"] = []
    payload["dimensions"] = []

    with pytest.raises(ValidationError, match="at least one output field"):
        AnalysisPlan.model_validate(payload)


def test_clarify_plan_requires_only_clarification() -> None:
    plan = AnalysisPlan.model_validate(
        {
            "status": "clarify",
            "clarification": "Bạn muốn xem tháng này của năm nào?",
        }
    )

    assert plan.status == "clarify"
    assert plan.metrics == []
