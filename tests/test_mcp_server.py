import pytest
import anyio
import src.mcp_server as mcp_server

def test_server_exposes_analytics_tool() -> None:
    tools = anyio.run(
        mcp_server.server.list_tools
    )

    tool_names = {
        tool.name
        for tool in tools
    }

    assert "ask_analytics" in tool_names


def test_analytics_tool_calls_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = {
        "status": "ok",
        "answer": "Kết quả kiểm thử",
    }

    monkeypatch.setattr(
        mcp_server,
        "ask_analytics",
        lambda question, conversation_id=None: {
            **expected,
            "question": question,
            "conversation_id": conversation_id,
        },
    )

    result = mcp_server.ask_analytics_tool(
        "Doanh thu tháng 10/2026?",
        conversation_id="chat-001",
    )

    assert result["status"] == "ok"
    assert result["answer"] == "Kết quả kiểm thử"
    assert result["question"] == "Doanh thu tháng 10/2026?"
    assert result["conversation_id"] == "chat-001"
