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
    assert "clear_conversation" in tool_names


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


def test_clear_conversation_tool_clears_one_conversation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cleared_ids: list[str] = []

    def fake_clear(conversation_id: str) -> bool:
        cleared_ids.append(conversation_id)
        return True

    monkeypatch.setattr(
        mcp_server.conversation_store,
        "clear",
        fake_clear,
    )

    result = mcp_server.clear_conversation_tool("chat-001")

    assert result == {
        "conversation_id": "chat-001",
        "cleared": True,
    }
    assert cleared_ids == ["chat-001"]
