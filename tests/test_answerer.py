import json
from types import SimpleNamespace

import pytest

from src.answerer import explain_result
from src.sql_plan import SQLPlan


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


def test_answerer_samples_large_result_for_llm() -> None:
    client = FakeGeminiClient(
        {
            "answer": "Giao diện đã tải 75 dòng.",
            "limitations": [],
        }
    )

    result = explain_result(
        "Phân tích dữ liệu",
        revenue_plan(),
        {
            "columns": ["value"],
            "rows": [
                {"value": index}
                for index in range(75)
            ],
            "truncated": False,
        },
        ai_client=client,
    )

    assert result.answer == "Giao diện đã tải 75 dòng."
    request = client.models.request
    assert request is not None
    payload = json.loads(request["contents"])
    assert payload["result_row_count"] == 75
    assert payload["sample_row_count"] == 50
    assert payload["sample_is_partial"] is True
    assert len(payload["rows"]) == 50


def test_answerer_profiles_all_rows_before_sampling() -> None:
    client = FakeGeminiClient(
        {
            "answer": "Đã tổng hợp đầy đủ dữ liệu.",
            "limitations": [],
        }
    )
    rows = [
        {
            "customer_id": index,
            "phone": None if index % 3 == 0 else f"090{index:07d}",
            "total_pqt_amount": "1000.50",
            "lifetime_revenue": "5000",
            "last_purchase_date": f"2026-09-{(index % 28) + 1:02d}",
        }
        for index in range(75)
    ]

    explain_result(
        "Lọc khách hàng mua PQT",
        revenue_plan(),
        {
            "columns": list(rows[0]),
            "rows": rows,
            "truncated": False,
        },
        ai_client=client,
    )

    request = client.models.request
    assert request is not None
    payload = json.loads(request["contents"])
    profile = payload["result_profile"]
    assert profile["row_count"] == 75
    assert profile["phone_completeness"] == {
        "column": "phone",
        "present_rows": 50,
        "missing_rows": 25,
    }
    summaries = {
        item["column"]: item
        for item in profile["measure_summaries"]
    }
    assert summaries["total_pqt_amount"]["sum"] == "75037.50"
    assert summaries["lifetime_revenue"]["sum"] == 375000
    assert profile["date_ranges"][0]["minimum"] == "2026-09-01"
    assert profile["date_ranges"][0]["maximum"] == "2026-09-28"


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
