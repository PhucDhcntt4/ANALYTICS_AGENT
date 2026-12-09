from datetime import datetime

import src.agent as agent_module
from src.agent import _parse_parameters, ask_analytics
from src.conversation_store import conversation_store
from src.sql_plan import SQLParameter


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


def test_agent_uses_pipeline_v2(monkeypatch) -> None:
    captured: dict = {}

    def fake_v2(question: str, **kwargs) -> dict:
        captured["question"] = question
        captured.update(kwargs)
        return {"status": "ok", "answer": "Kết quả kiểm thử."}

    monkeypatch.setattr(agent_module, "ask_v2", fake_v2)
    result = ask_analytics("Doanh thu năm 2025?")

    assert result["status"] == "ok"
    assert captured["question"] == "Doanh thu năm 2025?"
    assert callable(captured["parse_parameters"])


def test_agent_rejects_invalid_question() -> None:
    result = ask_analytics("x")
    assert result["status"] == "error"
    assert "3 đến 2000" in result["answer"]


def test_agent_stores_conversation_history(monkeypatch) -> None:
    conversation_store.clear_all()
    captured: dict = {}

    def fake_v2(question: str, **kwargs) -> dict:
        captured["history"] = kwargs["history"]
        return {"status": "clarify", "answer": "Bạn muốn xem năm nào?"}

    monkeypatch.setattr(agent_module, "ask_v2", fake_v2)
    first = ask_analytics(
        "Doanh thu là bao nhiêu?",
        conversation_id="chat-v2",
    )
    second = ask_analytics("2025", conversation_id="chat-v2")

    assert first["conversation_id"] == "chat-v2"
    assert second["conversation_id"] == "chat-v2"
    assert len(captured["history"]) == 2
    assert captured["history"][0]["role"] == "user"
    conversation_store.clear_all()


def test_agent_rejects_invalid_conversation_id() -> None:
    result = ask_analytics(
        "Doanh thu năm 2025?",
        conversation_id="invalid id contains spaces",
    )
    assert result["status"] == "error"
    assert "conversation_id" in result["answer"]
