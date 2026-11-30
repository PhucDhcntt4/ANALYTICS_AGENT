import json
from types import SimpleNamespace

import pytest

import src.planner as planner_module
from src.planner import (
    SQLPlan,
    _needs_year_clarification,
    _validate_explicit_month_coverage,
    _validate_plan_consistency,
    build_dimension_values,
    plan_sql,
)


class FakeModels:
    def __init__(self, output: dict, *, empty: bool = False) -> None:
        self.output = output
        self.empty = empty
        self.request: dict | None = None

    def generate_content(self, **kwargs):
        self.request = kwargs
        return SimpleNamespace(
            text=(
                None
                if self.empty
                else json.dumps(self.output, ensure_ascii=False)
            ),
        )


class FakeGeminiClient:
    def __init__(self, output: dict, *, empty: bool = False) -> None:
        self.models = FakeModels(output, empty=empty)


class SequenceModels:
    def __init__(self, outputs: list[dict]) -> None:
        self.outputs = outputs
        self.requests: list[dict] = []

    def generate_content(self, **kwargs):
        self.requests.append(kwargs)
        output = self.outputs[len(self.requests) - 1]
        return SimpleNamespace(
            text=json.dumps(output, ensure_ascii=False),
        )


class SequenceGeminiClient:
    def __init__(self, outputs: list[dict]) -> None:
        self.models = SequenceModels(outputs)


@pytest.fixture(autouse=True)
def fake_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        planner_module,
        "build_planner_metadata",
        lambda: {
            "tables": {"orders": {"columns": ["amount_total", "state"]}},
            "relationships": [],
            "business_metrics": {"valid_order_states": ["paid"]},
        },
    )


def test_gemini_returns_structured_sql_plan() -> None:
    client = FakeGeminiClient(
        {
            "status": "sql",
            "sql": "SELECT COUNT(o.id) FROM analytics.orders AS o WHERE o.state = :state",
            "parameters": [
                {"name": "state", "value": "paid", "data_type": "string"}
            ],
            "clarification": "",
            "explanation": "Đếm đơn paid.",
        }
    )

    plan = plan_sql("Có bao nhiêu đơn paid?", ai_client=client)

    assert plan.status == "sql"
    assert plan.parameters[0].value == "paid"
    request = client.models.request
    assert request is not None
    assert request["config"]["response_mime_type"] == "application/json"
    assert request["config"]["response_json_schema"]["title"] == "SQLPlan"
    instructions = request["config"]["system_instruction"]
    assert "order_items.id = customers.id" in instructions
    assert "order_items.line_id" in instructions
    assert "loai_don = 'Bán'" in instructions
    assert "Facebook hoặc nguồn online -> 'sale'" in instructions
    assert "POS hoặc cửa hàng trực tiếp -> 'pos'" in instructions
    assert "res_partner" not in instructions
    assert "Bán hàng" not in instructions


def test_planner_retries_when_parameters_are_not_used_in_sql() -> None:
    invalid = {
        "status": "sql",
        "sql": "SELECT COUNT(*) FROM analytics.orders WHERE order_year = 2026",
        "parameters": [
            {"name": "start_date", "value": "2026-01-01", "data_type": "date"}
        ],
        "clarification": "",
        "explanation": "Kế hoạch lỗi có parameter thừa.",
    }
    valid = {
        "status": "sql",
        "sql": "SELECT COUNT(*) FROM analytics.orders WHERE date_order >= $$start_date",
        "parameters": [
            {"name": "start_date", "value": "2026-01-01", "data_type": "date"}
        ],
        "clarification": "",
        "explanation": "Kế hoạch đã sửa.",
    }
    client = SequenceGeminiClient([invalid, valid])

    plan = plan_sql("Có bao nhiêu đơn từ đầu năm 2026?", ai_client=client)

    assert plan.sql == valid["sql"]
    assert len(client.models.requests) == 2
    assert "parameter thừa" in client.models.requests[1]["contents"]


def test_dimension_values_are_loaded_from_approved_columns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        planner_module,
        "catalog",
        lambda: {
            "tables": {
                "stores": {"distinct_allowed": ["store_name"]},
                "orders": {"distinct_allowed": ["state"]},
            }
        },
    )
    monkeypatch.setattr(
        planner_module,
        "get_distinct_values",
        lambda table, column, limit: {
            "values": ["Cửa hàng A"] if table == "stores" else ["paid"],
            "truncated": False,
        },
    )

    result = build_dimension_values()

    assert result["stores.store_name"]["values"] == ["Cửa hàng A"]
    assert result["orders.state"]["values"] == ["paid"]


def test_gemini_can_request_clarification() -> None:
    client = FakeGeminiClient(
        {
            "status": "clarify",
            "sql": "",
            "parameters": [],
            "clarification": "Bạn muốn phân tích chỉ số nào?",
            "explanation": "Câu hỏi chưa xác định chỉ số.",
        }
    )

    plan = plan_sql("Phân tích dữ liệu giúp tôi", ai_client=client)

    assert plan.status == "clarify"
    assert "chỉ số nào" in plan.clarification
    assert client.models.request is not None


def test_planner_receives_conversation_history() -> None:
    client = FakeGeminiClient(
        {
            "status": "clarify",
            "sql": "",
            "parameters": [],
            "clarification": (
                "Bạn muốn xem POS của cửa hàng nào?"
            ),
            "explanation": (
                "Câu hỏi tiếp nối nhưng thiếu cửa hàng."
            ),
        }
    )
    history = [
        {
            "role": "user",
            "content": "Doanh thu từng cửa hàng năm 2025",
            "status": None,
        },
        {
            "role": "assistant",
            "content": "Kho Vạn Hạnh có doanh thu cao nhất.",
            "status": "ok",
        },
    ]

    plan_sql(
        "Chỉ lấy POS thôi",
        conversation_history=history,
        ai_client=client,
    )

    request = client.models.request
    assert request is not None
    payload = json.loads(request["contents"])
    assert payload["current_question"] == "Chỉ lấy POS thôi"
    assert payload["conversation_history"] == [
        {
            "role": "user",
            "content": "Doanh thu từng cửa hàng năm 2025",
        },
        {
            "role": "assistant",
            "content": "Kho Vạn Hạnh có doanh thu cao nhất.",
            "status": "ok",
        },
    ]


def test_month_without_year_can_use_conversation_history() -> None:
    client = FakeGeminiClient(
        {
            "status": "clarify",
            "sql": "",
            "parameters": [],
            "clarification": "Câu hỏi kiểm thử.",
            "explanation": "Gemini đã được gọi.",
        }
    )

    plan_sql(
        "Doanh thu tháng 10 là bao nhiêu?",
        conversation_history=[
            {
                "role": "user",
                "content": "Phân tích dữ liệu năm 2025",
                "status": None,
            }
        ],
        ai_client=client,
    )

    assert client.models.request is not None


def test_missing_year_is_clarified_before_gemini() -> None:
    client = FakeGeminiClient({})

    plan = plan_sql(
        "Doanh thu tháng 10 là bao nhiêu?",
        ai_client=client,
    )

    assert plan.status == "clarify"
    assert plan.sql == ""
    assert plan.parameters == []
    assert "năm nào" in plan.clarification
    assert client.models.request is None


@pytest.mark.parametrize(
    "question",
    [
        "Doanh thu tháng 10/2026 là bao nhiêu?",
        "Doanh thu tháng 10 năm 2026 là bao nhiêu?",
        "Doanh thu tháng 10 năm nay là bao nhiêu?",
        "Doanh thu tháng 10 năm ngoái là bao nhiêu?",
    ],
)
def test_explicit_or_relative_year_does_not_require_clarification(
    question: str,
) -> None:
    assert not _needs_year_clarification(question)


def test_duplicate_parameter_names_are_rejected() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": "SELECT id FROM analytics.orders WHERE state = :state",
            "parameters": [
                {"name": "state", "value": "paid", "data_type": "string"},
                {"name": "state", "value": "paid", "data_type": "string"},
            ],
            "clarification": "",
            "explanation": "Test",
        }
    )

    with pytest.raises(ValueError, match="trùng"):
        _validate_plan_consistency(plan)


def test_invalid_question_is_rejected_before_api_call() -> None:
    client = FakeGeminiClient({})

    with pytest.raises(ValueError, match="3 đến 2000"):
        plan_sql("x", ai_client=client)


def test_incomplete_gemini_response_is_rejected() -> None:
    client = FakeGeminiClient({}, empty=True)

    with pytest.raises(RuntimeError, match="không trả về"):
        plan_sql("Có bao nhiêu đơn hàng?", ai_client=client)


def _comparison_plan(previous_start: str, current_start: str) -> SQLPlan:
    return SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": "SELECT SUM(amount_total) FROM analytics.orders",
            "parameters": [
                {
                    "name": "previous_start",
                    "value": previous_start,
                    "data_type": "datetime",
                },
                {
                    "name": "current_start",
                    "value": current_start,
                    "data_type": "datetime",
                },
            ],
            "clarification": "",
            "explanation": "So sánh doanh thu hai tháng.",
        }
    )


def test_explicit_comparison_months_are_accepted_when_both_are_covered() -> None:
    plan = _comparison_plan(
        "2026-09-01T00:00:00+07:00",
        "2026-10-01T00:00:00+07:00",
    )

    _validate_explicit_month_coverage(
        "So sánh doanh thu tháng 9 với tháng 10 năm 2026",
        plan,
    )


def test_explicit_comparison_months_reject_an_invented_adjacent_month() -> None:
    plan = _comparison_plan(
        "2026-08-01T00:00:00+07:00",
        "2026-09-01T00:00:00+07:00",
    )

    with pytest.raises(ValueError, match="tháng 10/2026"):
        _validate_explicit_month_coverage(
            "So sánh doanh thu tháng 9 với tháng 10 năm 2026",
            plan,
        )


def test_single_explicit_month_does_not_trigger_comparison_check() -> None:
    plan = _comparison_plan(
        "2026-09-01T00:00:00+07:00",
        "2026-10-01T00:00:00+07:00",
    )

    _validate_explicit_month_coverage("Doanh thu tháng 10/2026", plan)

