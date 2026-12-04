import json
from types import SimpleNamespace

import pytest

from src.analysis_plan import AnalysisPlan
from src.analysis_planner import (
    _expected_question_dates,
    _inclusive_upper_bound_dates,
    _validate_question_date_coverage,
    build_analysis_metadata,
    plan_analysis,
)
from src.analysis_validator import AnalysisValidationError
from src.semantic import catalog


class SequenceModels:
    def __init__(self, outputs: list[dict]) -> None:
        self.outputs = outputs
        self.requests: list[dict] = []

    def generate_content(self, **kwargs):
        self.requests.append(kwargs)
        output = self.outputs[len(self.requests) - 1]
        return SimpleNamespace(text=json.dumps(output, ensure_ascii=False))


class FakeGeminiClient:
    def __init__(self, outputs: list[dict]) -> None:
        self.models = SequenceModels(outputs)


def monthly_revenue_output() -> dict:
    return {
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
        "filters": [],
        "concepts": ["valid_sale"],
        "time_range": {
            "field": "order_items.ngay_gio_don",
            "start": "2025-01-01T00:00:00+07:00",
            "end": "2026-01-01T00:00:00+07:00",
        },
        "sort": [{"field": "period_month", "direction": "asc"}],
        "comparison": None,
        "limit": None,
        "clarification": "",
        "explanation": "Doanh thu theo tháng và nhóm kênh.",
    }


def test_analysis_planner_returns_validated_plan() -> None:
    client = FakeGeminiClient([monthly_revenue_output()])

    plan = plan_analysis(
        "Phân tích doanh thu theo tháng và kênh năm 2025.",
        ai_client=client,
    )

    assert plan.entity == "sales"
    assert plan.metrics[0].name == "paid_sales_revenue"
    assert plan.dimensions[0].time_grain == "month"
    request = client.models.requests[0]
    assert request["config"]["response_json_schema"]["title"] == "AnalysisPlan"
    assert "KHÔNG viết SQL" in request["config"]["system_instruction"]
    payload = json.loads(request["contents"])
    assert payload["current_question"].startswith("Phân tích doanh thu")
    assert "entities" in payload["metadata"]
    assert "business_concepts" in payload["metadata"]
    assert payload["semantic_matches"]["metrics"][0]["name"] in {
        "paid_sales_revenue",
        "sales_amount",
    }


def test_analysis_planner_retries_semantically_invalid_plan() -> None:
    invalid = monthly_revenue_output()
    invalid["metrics"] = [{"name": "net_profit"}]
    client = FakeGeminiClient([invalid, monthly_revenue_output()])

    plan = plan_analysis("Doanh thu năm 2025", ai_client=client)

    assert plan.metrics[0].name == "paid_sales_revenue"
    assert len(client.models.requests) == 2
    retry_contents = client.models.requests[1]["contents"]
    assert "Metric 'net_profit' không tồn tại" in retry_contents
    assert "Không viết SQL" in retry_contents


def test_analysis_planner_raises_after_retry_limit() -> None:
    invalid = monthly_revenue_output()
    invalid["entity"] = "profit"
    client = FakeGeminiClient([invalid, invalid])

    with pytest.raises(AnalysisValidationError, match="Entity 'profit'"):
        plan_analysis(
            "Lợi nhuận năm 2025",
            ai_client=client,
            max_attempts=2,
        )


def test_analysis_planner_supports_clarification() -> None:
    client = FakeGeminiClient(
        [
            {
                "status": "clarify",
                "entity": None,
                "metrics": [],
                "dimensions": [],
                "filters": [],
                "concepts": [],
                "time_range": None,
                "sort": [],
                "comparison": None,
                "limit": None,
                "clarification": "Bạn muốn xem tháng 10 của năm nào?",
                "explanation": "Thiếu năm.",
            }
        ]
    )

    plan = plan_analysis("Doanh thu tháng 10", ai_client=client)

    assert plan.status == "clarify"
    assert "năm nào" in plan.clarification


def test_analysis_metadata_does_not_expose_sql_expressions() -> None:
    metadata = build_analysis_metadata(catalog())

    assert metadata["metrics"]
    for metric in metadata["metrics"].values():
        assert "expression" not in metric
        assert "formula" not in metric

    contribution = metadata["metrics"]["revenue_contribution_pct"]
    assert "tỷ lệ phần trăm doanh thu" in contribution["description"].casefold()

    dictionary = metadata["business_dictionary"]
    assert "doanh thu" in dictionary["metrics"]["sales_amount"]["terms"]
    assert dictionary["dimensions"]["channel_group"]["field"] == "order_items.kenh"
    assert dictionary["fields"]["customers.id"]["data_type"] == "INTEGER"
    assert "expression" not in dictionary["metrics"]["sales_amount"]


def test_analysis_planner_passes_recent_conversation_history() -> None:
    client = FakeGeminiClient([monthly_revenue_output()])
    history = [
        {"role": "user", "content": f"Câu hỏi {index}"}
        for index in range(10)
    ]
    history.append({"role": "system", "content": "Không được truyền"})

    plan_analysis(
        "Còn theo kênh thì sao?",
        conversation_history=history,
        ai_client=client,
    )

    payload = json.loads(client.models.requests[0]["contents"])
    assert len(payload["conversation_history"]) == 8
    assert payload["conversation_history"][0]["content"] == "Câu hỏi 2"
    assert all(
        item["role"] != "system"
        for item in payload["conversation_history"]
    )


def test_analysis_planner_normalizes_user_facing_dimension_aliases() -> None:
    output = monthly_revenue_output()
    output["filters"] = [
        {
            "field": "customers.gioi_tinh",
            "operator": "eq",
            "value": "Nữ",
            "source": "user",
        },
        {
            "field": "customers.tinh_thanh_moi",
            "operator": "in",
            "value": ["TPHCM", "Hanoi", "Dong Nai"],
            "source": "user",
        },
    ]
    client = FakeGeminiClient([output])

    plan = plan_analysis("Lọc khách nữ tại ba tỉnh", ai_client=client)

    assert plan.filters[0].value == "nu"
    assert plan.filters[1].value == ["Hồ Chí Minh", "Hà Nội", "Đồng Nai"]


def test_monthly_ecommerce_report_normalizes_to_month_grain() -> None:
    output = monthly_revenue_output()
    output.update(
        {
            "entity": "customer",
            "metrics": [{"name": "monthly_ecommerce_customer_report"}],
            "dimensions": [
                {
                    "field": "order_items.ngay_gio_don",
                    "time_grain": "month",
                    "alias": "thang",
                },
                {
                    "field": "customers.tinh_thanh_moi",
                    "alias": "tinh_thanh",
                },
            ],
            "time_range": {
                "field": "order_items.ngay_gio_don",
                "start": "2026-01-01T00:00:00+07:00",
                "end": "2026-11-01T00:00:00+07:00",
            },
            "sort": [{"field": "thang", "direction": "asc"}],
        }
    )
    client = FakeGeminiClient([output])

    plan = plan_analysis(
        "Monthly ecommerce customer report from 01/2026 to 10/2026",
        ai_client=client,
    )

    assert [item.field for item in plan.dimensions] == [
        "order_items.ngay_gio_don"
    ]
    assert plan.dimensions[0].time_grain == "month"
    assert plan.dimensions[0].alias == "period_month"
    assert plan.sort[0].field == "period_month"


def test_analysis_planner_makes_duplicate_event_names_unique() -> None:
    output = monthly_revenue_output()
    output["event_conditions"] = [
        {
            "name": "order_items",
            "source": "order_items",
            "quantifier": "exists",
            "filters": [
                {
                    "field": "order_items.loai_don",
                    "operator": "eq",
                    "value": "Bán",
                }
            ],
        },
        {
            "name": "order_items",
            "source": "order_items",
            "quantifier": "not_exists",
            "filters": [
                {
                    "field": "order_items.is_ban_si",
                    "operator": "eq",
                    "value": True,
                }
            ],
        },
    ]
    client = FakeGeminiClient([output])

    plan = plan_analysis("Lọc tập khách", ai_client=client)

    assert [event.name for event in plan.event_conditions] == [
        "order_items",
        "order_items_2",
    ]


def test_question_date_boundaries_convert_end_of_month_to_exclusive() -> None:
    assert _expected_question_dates(
        "Có đơn từ ngày 01/11/2024 nhưng không mua từ ngày 01/10/2026 "
        "đến hết tháng 11/2026"
    ) == {"2024-11-01", "2026-10-01", "2026-12-01"}


@pytest.mark.parametrize(
    "phrase",
    [
        "đến hết 30/11/2026",
        "đến hết ngày 30/11/2026",
        "hết 30/11/2026",
        "hết ngày 30/11/2026",
    ],
)
def test_question_date_boundaries_convert_inclusive_day_to_exclusive(
    phrase: str,
) -> None:
    assert _expected_question_dates(phrase) == {"2026-12-01"}


@pytest.mark.parametrize(
    "phrase",
    [
        "đến 30/11/2026",
        "đến ngày 30/11/2026",
        "tới 30/11/2026",
        "cho đến ngày 30/11/2026",
    ],
)
def test_upper_bound_date_accepts_next_day_in_half_open_plan(
    phrase: str,
) -> None:
    assert _inclusive_upper_bound_dates(phrase) == {"2026-11-30"}
    payload = monthly_revenue_output()
    payload["event_conditions"] = [
        {
            "name": "excluded_period",
            "source": "order_items",
            "quantifier": "not_exists",
            "filters": [
                {
                    "field": "order_items.ngay_gio_don",
                    "operator": "lt",
                    "value": "2026-12-01T00:00:00+07:00",
                }
            ],
        }
    ]
    plan = AnalysisPlan.model_validate(payload)

    _validate_question_date_coverage(phrase, plan)


def test_analysis_planner_retries_when_event_plan_changes_year() -> None:
    wrong = monthly_revenue_output()
    wrong["event_conditions"] = [
        {
            "name": "excluded_period",
            "source": "order_items",
            "quantifier": "not_exists",
            "filters": [
                {
                    "field": "order_items.ngay_gio_don",
                    "operator": "gte",
                    "value": "2024-10-01T00:00:00+07:00",
                },
                {
                    "field": "order_items.ngay_gio_don",
                    "operator": "lt",
                    "value": "2024-12-01T00:00:00+07:00",
                },
            ],
        }
    ]
    corrected = monthly_revenue_output()
    corrected["event_conditions"] = [
        {
            "name": "excluded_period",
            "source": "order_items",
            "quantifier": "not_exists",
            "filters": [
                {
                    "field": "order_items.ngay_gio_don",
                    "operator": "gte",
                    "value": "2026-10-01T00:00:00+07:00",
                },
                {
                    "field": "order_items.ngay_gio_don",
                    "operator": "lt",
                    "value": "2026-12-01T00:00:00+07:00",
                },
            ],
        }
    ]
    client = FakeGeminiClient([wrong, corrected])

    plan = plan_analysis(
        "Không mua từ ngày 01/10/2026 đến hết tháng 11/2026",
        ai_client=client,
    )

    assert len(client.models.requests) == 2
    assert plan.event_conditions[0].filters[0].value.startswith("2026-10-01")
    assert "đổi sai mốc thời gian" in client.models.requests[1]["contents"]


def test_customer_wholesale_row_filter_becomes_not_exists_event() -> None:
    output = monthly_revenue_output()
    output["entity"] = "customer"
    output["dimensions"] = [
        {"field": "customers.id", "alias": "customer_id"}
    ]
    output["time_range"] = None
    output["sort"] = []
    output["calculations"] = [
        {
            "alias": "latest_purchase",
            "operation": "max",
            "field": "order_items.ngay_gio_don",
            "filters": [
                {
                    "field": "order_items.loai_don",
                    "operator": "eq",
                    "value": "Bán",
                },
                {
                    "field": "order_items.is_ban_si",
                    "operator": "ne",
                    "value": True,
                },
            ],
        }
    ]
    client = FakeGeminiClient([output])

    plan = plan_analysis("Loại khách sỉ", ai_client=client)

    assert all(
        condition.field != "order_items.is_ban_si"
        for condition in plan.calculations[0].filters
    )
    wholesale_event = plan.event_conditions[-1]
    assert wholesale_event.quantifier == "not_exists"
    assert wholesale_event.filters[0].field == "order_items.is_ban_si"
    assert wholesale_event.filters[0].operator == "eq"
    assert wholesale_event.filters[0].value is True


def test_customer_wholesale_scope_filter_becomes_not_exists_event() -> None:
    output = monthly_revenue_output()
    output["entity"] = "customer"
    output["dimensions"] = [
        {"field": "customers.id", "alias": "customer_id"}
    ]
    output["time_range"] = None
    output["sort"] = []
    output["metrics"] = []
    output["scopes"] = [
        {
            "name": "kids_purchase",
            "source": "order_items",
            "event_type": "purchase",
            "filters": [
                {
                    "field": "order_items.parent_category",
                    "operator": "eq",
                    "value": "TRE EM",
                },
                {
                    "field": "order_items.is_ban_si",
                    "operator": "ne",
                    "value": True,
                },
            ],
        }
    ]
    output["event_conditions"] = [
        {
            "name": "kids_purchase",
            "source": "order_items",
            "quantifier": "exists",
            "scope": "kids_purchase",
            "event_type": "purchase",
        }
    ]
    client = FakeGeminiClient([output])

    plan = plan_analysis("Từng mua TRE EM, loại khách sỉ", ai_client=client)

    assert all(
        condition.field != "order_items.is_ban_si"
        for condition in plan.scopes[0].filters
    )
    wholesale_event = plan.event_conditions[-1]
    assert wholesale_event.quantifier == "not_exists"
    assert wholesale_event.event_type == "transaction"
    assert wholesale_event.filters[0].field == "order_items.is_ban_si"
    assert wholesale_event.filters[0].value is True


def test_analysis_planner_applies_field_presence_concept_alias() -> None:
    output = monthly_revenue_output()
    output["entity"] = "customer"
    output["dimensions"] = [
        {"field": "customers.id", "alias": "customer_id"},
        {"field": "customers.phone", "alias": "phone"},
    ]
    output["time_range"] = None
    output["sort"] = []
    output["concepts"] = []
    client = FakeGeminiClient([output])

    plan = plan_analysis(
        "Chỉ lấy khách có phone",
        ai_client=client,
    )

    assert "customer_with_phone" in plan.concepts


def test_analysis_planner_preserves_explicit_analysis_eligibility_filter() -> None:
    output = monthly_revenue_output()
    output["entity"] = "customer"
    output["dimensions"] = [
        {"field": "customers.id", "alias": "customer_id"},
    ]
    output["time_range"] = None
    output["sort"] = []
    output["concepts"] = []
    client = FakeGeminiClient([output])

    plan = plan_analysis(
        "Lọc khách không thuộc nhóm không phân tích",
        ai_client=client,
    )

    assert "customer_eligible_for_analysis" in plan.concepts


def test_analysis_planner_preserves_catalog_customer_exclusions() -> None:
    output = monthly_revenue_output()
    output["entity"] = "customer"
    output["dimensions"] = [
        {"field": "customers.id", "alias": "customer_id"},
    ]
    output["metrics"] = []
    output["time_range"] = None
    output["sort"] = []
    output["filters"] = []
    output["event_conditions"] = []
    output["concepts"] = []
    client = FakeGeminiClient([output])

    plan = plan_analysis(
        "Lọc khách không phải nhân viên và không phải khách sỉ",
        ai_client=client,
    )

    assert "customer_not_employee" in plan.concepts
    assert "customer_not_wholesale" not in plan.concepts
    wholesale = next(
        event
        for event in plan.event_conditions
        if event.name == "exclude_customer_not_wholesale"
    )
    assert wholesale.quantifier == "not_exists"
    assert wholesale.event_type == "transaction"
    assert wholesale.filters[0].field == "order_items.is_ban_si"
    assert wholesale.filters[0].value is True


def test_analysis_planner_does_not_apply_positive_phone_concept_to_negation() -> None:
    output = monthly_revenue_output()
    output["entity"] = "customer"
    output["dimensions"] = [
        {"field": "customers.id", "alias": "customer_id"},
    ]
    output["time_range"] = None
    output["sort"] = []
    output["concepts"] = []
    client = FakeGeminiClient([output])

    plan = plan_analysis(
        "Chỉ lấy khách không có phone",
        ai_client=client,
    )

    assert "customer_with_phone" not in plan.concepts


def test_returning_phone_column_does_not_filter_missing_phone() -> None:
    output = monthly_revenue_output()
    output["entity"] = "customer"
    output["dimensions"] = [
        {"field": "customers.id", "alias": "customer_id"},
        {"field": "customers.phone", "alias": "phone"},
    ]
    output["metrics"] = []
    output["time_range"] = None
    output["sort"] = []
    # Simulate the live model incorrectly inferring a cohort filter because
    # phone is requested only as an output column.
    output["concepts"] = ["customer_with_phone"]
    client = FakeGeminiClient([output])

    plan = plan_analysis(
        "Lọc khách từng mua PQT. Trả mã khách, phone và tỉnh thành.",
        ai_client=client,
    )

    assert "customer_with_phone" not in plan.concepts
    assert "customer_without_phone" not in plan.concepts


def test_analysis_planner_applies_valid_sale_to_product_purchase_event() -> None:
    output = monthly_revenue_output()
    output["entity"] = "customer"
    output["dimensions"] = [
        {"field": "customers.id", "alias": "customer_id"},
    ]
    output["time_range"] = None
    output["sort"] = []
    output["event_conditions"] = [
        {
            "name": "has_child_product_purchase",
            "source": "order_items",
            "quantifier": "exists",
            "filters": [
                {
                    "field": "order_items.parent_category",
                    "operator": "eq",
                    "value": "TRE EM",
                }
            ],
        }
    ]
    client = FakeGeminiClient([output])

    plan = plan_analysis(
        "Tìm khách từng mua sản phẩm trẻ em",
        ai_client=client,
    )

    event = plan.event_conditions[0]
    sale_filter = next(
        item for item in event.filters
        if item.field == "order_items.loai_don"
    )
    assert sale_filter.operator == "eq"
    assert sale_filter.value == "Bán"
    assert sale_filter.source == "business_rule"


def test_product_calculations_inherit_matching_event_time_scope() -> None:
    output = monthly_revenue_output()
    output["entity"] = "customer"
    output["dimensions"] = [
        {"field": "customers.id", "alias": "customer_id"},
    ]
    output["time_range"] = None
    output["sort"] = []
    output["calculations"] = [
        {
            "alias": "tong_tien_pqt",
            "operation": "sum",
            "field": "order_items.thanh_tien",
            "filters": [
                {
                    "field": "order_items.category",
                    "operator": "eq",
                    "value": "PHIEU QUA TANG (PQT)",
                }
            ],
        }
    ]
    output["event_conditions"] = [
        {
            "name": "has_pqt_in_period",
            "source": "order_items",
            "quantifier": "exists",
            "filters": [
                {
                    "field": "order_items.category",
                    "operator": "eq",
                    "value": "PHIEU QUA TANG (PQT)",
                },
                {
                    "field": "order_items.ngay_gio_don",
                    "operator": "gte",
                    "value": "2024-01-01T00:00:00+07:00",
                },
                {
                    "field": "order_items.ngay_gio_don",
                    "operator": "lt",
                    "value": "2026-10-01T00:00:00+07:00",
                },
            ],
        }
    ]
    client = FakeGeminiClient([output])

    plan = plan_analysis(
        "Tổng tiền mua PQT từ 01/01/2024 đến hết 30/09/2026",
        ai_client=client,
    )

    calculation = plan.calculations[0]
    assert {
        (item.field, item.operator, item.value)
        for item in calculation.filters
    } >= {
        ("order_items.loai_don", "eq", "Bán"),
        (
            "order_items.ngay_gio_don",
            "gte",
            "2024-01-01T00:00:00+07:00",
        ),
        (
            "order_items.ngay_gio_don",
            "lt",
            "2026-10-01T00:00:00+07:00",
        ),
    }


def test_all_history_calculation_does_not_inherit_event_time_scope() -> None:
    output = monthly_revenue_output()
    output["entity"] = "customer"
    output["dimensions"] = [
        {"field": "customers.id", "alias": "customer_id"},
    ]
    output["time_range"] = None
    output["sort"] = []
    output["calculations"] = [
        {
            "alias": "tong_tien_pqt_lich_su",
            "operation": "sum",
            "field": "order_items.thanh_tien",
            "scope": "all_history",
            "filters": [
                {
                    "field": "order_items.category",
                    "operator": "eq",
                    "value": "PHIEU QUA TANG (PQT)",
                }
            ],
        }
    ]
    output["event_conditions"] = [
        {
            "name": "has_pqt_in_period",
            "source": "order_items",
            "quantifier": "exists",
            "filters": [
                {
                    "field": "order_items.category",
                    "operator": "eq",
                    "value": "PHIEU QUA TANG (PQT)",
                },
                {
                    "field": "order_items.ngay_gio_don",
                    "operator": "gte",
                    "value": "2024-01-01T00:00:00+07:00",
                },
            ],
        }
    ]
    client = FakeGeminiClient([output])

    plan = plan_analysis(
        "Khách mua PQT trong kỳ, tổng tiền PQT toàn bộ lịch sử",
        ai_client=client,
    )

    assert all(
        item.field != "order_items.ngay_gio_don"
        for item in plan.calculations[0].filters
    )
