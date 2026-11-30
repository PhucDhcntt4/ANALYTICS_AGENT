import json
from types import SimpleNamespace

import pytest

from src.answerer import explain_result
from src.planner import SQLPlan


class FakeModels:
    def __init__(
        self,
        output: dict,
        *,
        empty: bool = False,
    ) -> None:
        self.output = output
        self.empty = empty
        self.request = None

    def generate_content(self, **kwargs):
        self.request = kwargs

        return SimpleNamespace(
            text=(
                None
                if self.empty
                else json.dumps(
                    self.output,
                    ensure_ascii=False,
                )
            ),
        )


class FakeGeminiClient:
    def __init__(
        self,
        output: dict,
        *,
        empty: bool = False,
    ) -> None:
        self.models = FakeModels(
            output,
            empty=empty,
        )


def revenue_plan() -> SQLPlan:
    return SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": """
                SELECT SUM(o.amount_total)
                AS total_revenue
                FROM analytics.orders AS o
                WHERE o.state = :state
            """,
            "parameters": [
                {
                    "name": "state",
                    "value": "paid",
                    "data_type": "string",
                }
            ],
            "clarification": "",
            "explanation": "Tổng doanh thu đơn paid.",
        }
    )


def database_result() -> dict:
    return {
        "columns": ["total_revenue"],
        "rows": [
            {
                "total_revenue": "3500000.00",
            }
        ],
        "row_count": 1,
        "truncated": False,
    }


def test_answerer_returns_structured_answer() -> None:
    client = FakeGeminiClient(
        {
            "answer": (
                "Tổng doanh thu trong kỳ là "
                "3.500.000 VND."
            ),
            "limitations": [],
        }
    )

    result = explain_result(
        "Doanh thu tháng 10/2026?",
        revenue_plan(),
        database_result(),
        ai_client=client,
    )

    assert "3.500.000 VND" in result.answer
    assert result.limitations == []

    request = client.models.request

    assert request is not None
    assert (
        request["config"]["response_mime_type"]
        == "application/json"
    )


def test_answerer_rejects_empty_rows() -> None:
    client = FakeGeminiClient({})

    with pytest.raises(
        ValueError,
        match="không có dữ liệu",
    ):
        explain_result(
            "Doanh thu?",
            revenue_plan(),
            {
                "columns": [],
                "rows": [],
                "truncated": False,
            },
            ai_client=client,
        )


def test_answerer_rejects_too_many_rows() -> None:
    client = FakeGeminiClient({})

    with pytest.raises(
        ValueError,
        match="tối đa 50",
    ):
        explain_result(
            "Phân tích dữ liệu",
            revenue_plan(),
            {
                "columns": ["value"],
                "rows": [
                    {"value": index}
                    for index in range(51)
                ],
                "truncated": True,
            },
            ai_client=client,
        )


def test_incomplete_answer_is_rejected() -> None:
    client = FakeGeminiClient(
        {},
        empty=True,
    )

    with pytest.raises(
        RuntimeError,
        match="không trả về",
    ):
        explain_result(
            "Doanh thu?",
            revenue_plan(),
            database_result(),
            ai_client=client,
        )
