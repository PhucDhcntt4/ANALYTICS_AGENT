from datetime import datetime

from src.agent import _parse_parameters, ask_analytics
from src.answerer import AnalysisAnswer
from src.bigquery_runtime import BigQuerySQLRejected
from src.conversation_store import conversation_store
from src.planner import SQLParameter, SQLPlan


def test_timestamp_parameter_keeps_timezone_for_bigquery() -> None:
    values = _parse_parameters(
        [
            SQLParameter(
                name="start_date",
                value="2026-01-01T00:00:00+07:00",
                data_type="timestamp",
            )
        ]
    )

    assert isinstance(values["start_date"], datetime)
    assert values["start_date"].utcoffset() is not None


def sql_plan() -> SQLPlan:
    return SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": """
                SELECT SUM(o.amount_total) AS total_revenue
                FROM analytics.orders AS o
                WHERE o.date_order >= :start_date
                  AND o.date_order < :end_date
                  AND o.state = :state
            """,
            "parameters": [
                {
                    "name": "start_date",
                    "value": "2026-10-01T00:00:00+07:00",
                    "data_type": "timestamp",
                },
                {
                    "name": "end_date",
                    "value": "2026-11-01T00:00:00+07:00",
                    "data_type": "timestamp",
                },
                {
                    "name": "state",
                    "value": "paid",
                    "data_type": "string",
                },
            ],
            "clarification": "",
            "explanation": "Tính doanh thu đơn paid.",
        }
    )


def test_agent_executes_sql_plan() -> None:
    captured = {}

    def fake_planner(question: str) -> SQLPlan:
        assert "doanh thu" in question.lower()
        return sql_plan()

    def fake_executor(
        sql: str,
        parameters: dict,
        max_rows: int,
    ) -> dict:
        captured["sql"] = sql
        captured["parameters"] = parameters
        captured["max_rows"] = max_rows

        return {
            "columns": ["total_revenue"],
            "rows": [
                {
                    "total_revenue": "3500000.00",
                }
            ],
            "row_count": 1,
            "row_limit": max_rows,
            "truncated": False,
            "sql_hash": "test-hash",
            "referenced_views": ["orders"],
        }

    def fake_answerer(
        question: str,
        plan: SQLPlan,
        data: dict,
    ) -> AnalysisAnswer:
        assert data["rows"][0]["total_revenue"] == "3500000.00"
        return AnalysisAnswer(
            answer="Tổng doanh thu là 3.500.000 VND.",
            limitations=[],
        )

    result = ask_analytics(
        "Tổng doanh thu tháng 10/2026?",
        planner=fake_planner,
        executor=fake_executor,
        answerer=fake_answerer,
    )

    assert result["status"] == "ok"
    assert result["answer"] == "Tổng doanh thu là 3.500.000 VND."
    assert result["data"]["rows"][0]["total_revenue"] == (
        "3500000.00"
    )

    assert isinstance(
        captured["parameters"]["start_date"],
        datetime,
    )

    assert (
        captured["parameters"]["start_date"].utcoffset()
        is not None
    )

    assert captured["parameters"]["state"] == "paid"
    assert captured["max_rows"] == 50


def test_agent_returns_clarification() -> None:
    def fake_planner(question: str) -> SQLPlan:
        return SQLPlan.model_validate(
            {
                "status": "clarify",
                "sql": "",
                "parameters": [],
                "clarification": (
                    "Bạn muốn xem tháng 10 của năm nào?"
                ),
                "explanation": "Câu hỏi thiếu năm.",
            }
        )

    def executor_must_not_run(*args, **kwargs):
        raise AssertionError("Executor không được chạy")

    result = ask_analytics(
        "Doanh thu tháng 10?",
        planner=fake_planner,
        executor=executor_must_not_run,
    )

    assert result["status"] == "clarify"
    assert "năm nào" in result["answer"]


def test_agent_does_not_treat_no_rows_as_zero() -> None:
    def fake_executor(
        sql: str,
        parameters: dict,
        max_rows: int,
    ) -> dict:
        return {
            "columns": ["total_revenue"],
            "rows": [],
            "row_count": 0,
            "row_limit": max_rows,
            "truncated": False,
            "sql_hash": "test-hash",
            "referenced_views": ["orders"],
        }

    result = ask_analytics(
        "Tổng doanh thu tháng 10/2026?",
        planner=lambda question: sql_plan(),
        executor=fake_executor,
    )

    assert result["status"] == "no_rows"
    assert "bằng 0" in result["answer"]


def test_agent_rejects_invalid_question() -> None:
    result = ask_analytics("x")

    assert result["status"] == "error"
    assert "3 đến 2000" in result["answer"]


def test_agent_exposes_safe_sql_guard_rejection() -> None:
    def rejected_executor(*args, **kwargs):
        raise BigQuerySQLRejected(
            "Cấu trúc SQL không được phép: Subquery"
        )

    result = ask_analytics(
        "Phân tích doanh thu năm 2025?",
        planner=lambda question: sql_plan(),
        executor=rejected_executor,
    )

    assert result["status"] == "clarify"
    assert "chưa được thực thi" in result["answer"]
    assert result["explanation"] == (
        "Cấu trúc SQL không được phép: Subquery"
    )


def test_agent_returns_partial_when_answerer_fails() -> None:
    def fake_executor(sql: str, parameters: dict, max_rows: int) -> dict:
        return {
            "columns": ["total_revenue"],
            "rows": [{"total_revenue": "3500000.00"}],
            "row_count": 1,
            "row_limit": max_rows,
            "truncated": False,
            "sql_hash": "test-hash",
            "referenced_views": ["orders"],
        }

    def failing_answerer(*args, **kwargs):
        raise RuntimeError("Gemini unavailable")

    result = ask_analytics(
        "Tổng doanh thu tháng 10/2026?",
        planner=lambda question: sql_plan(),
        executor=fake_executor,
        answerer=failing_answerer,
    )

    assert result["status"] == "partial"
    assert result["data"]["rows"][0]["total_revenue"] == "3500000.00"
    assert result["limitations"]


def test_agent_stores_conversation_history() -> None:
    conversation_store.clear_all()

    def fake_planner(question: str) -> SQLPlan:
        return SQLPlan.model_validate(
            {
                "status": "clarify",
                "sql": "",
                "parameters": [],
                "clarification": (
                    "Bạn muốn xem doanh thu năm nào?"
                ),
                "explanation": "Câu hỏi thiếu năm.",
            }
        )

    result = ask_analytics(
        "Doanh thu là bao nhiêu?",
        conversation_id="chat-001",
        planner=fake_planner,
    )

    assert result["status"] == "clarify"
    assert result["conversation_id"] == "chat-001"
    assert conversation_store.get_history("chat-001") == [
        {
            "role": "user",
            "content": "Doanh thu là bao nhiêu?",
            "status": None,
        },
        {
            "role": "assistant",
            "content": "Bạn muốn xem doanh thu năm nào?",
            "status": "clarify",
        },
    ]

    conversation_store.clear_all()


def test_agent_rejects_invalid_conversation_id() -> None:
    result = ask_analytics(
        "Doanh thu năm 2025?",
        conversation_id="invalid id contains spaces",
    )

    assert result["status"] == "error"
    assert "conversation_id" in result["answer"]


def test_agent_passes_history_to_planner() -> None:
    conversation_store.clear_all()
    conversation_store.append(
        "chat-follow-up",
        role="user",
        content="Doanh thu từng cửa hàng năm 2025",
    )
    conversation_store.append(
        "chat-follow-up",
        role="assistant",
        content="Kho Vạn Hạnh đứng đầu.",
        status="ok",
    )
    captured: dict = {}

    def fake_planner(
        question: str,
        *,
        conversation_history: list[dict],
    ) -> SQLPlan:
        captured["question"] = question
        captured["history"] = conversation_history
        return SQLPlan.model_validate(
            {
                "status": "clarify",
                "sql": "",
                "parameters": [],
                "clarification": "Câu hỏi kiểm thử.",
                "explanation": "Đã nhận lịch sử.",
            }
        )

    ask_analytics(
        "Chỉ lấy POS thôi",
        conversation_id="chat-follow-up",
        planner=fake_planner,
    )

    assert captured["question"] == "Chỉ lấy POS thôi"
    assert len(captured["history"]) == 2
    assert captured["history"][0]["role"] == "user"
    conversation_store.clear_all()

