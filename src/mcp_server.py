"""MCP Server cung cấp Analytics Agent cho các client."""

from __future__ import annotations

import logging
from typing import Any

from mcp.server.mcpserver import MCPServer

from .agent import ask_analytics
from .ai_provider import validate_provider_credentials
from .config import load_settings, validate_settings
from .conversation_store import conversation_store


server = MCPServer(
    name="analytics-agent",
    title="BigQuery Analytics Agent",
    description=(
        "Phân tích dữ liệu BigQuery bằng câu hỏi tự nhiên, "
        "tạo và thực thi SQL chỉ đọc qua lớp kiểm soát an toàn."
    ),
)


@server.tool(
    name="ask_analytics",
    description=(
        "Trả lời câu hỏi phân tích dữ liệu. "
        "conversation_id được dùng để ghi nhớ các lượt "
        "trong cùng một cuộc trò chuyện."
    ),
)
def ask_analytics_tool(
    question: str,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Chuyển câu hỏi và ID hội thoại cho Analytics Agent."""

    return ask_analytics(
        question,
        conversation_id=conversation_id,
    )


@server.tool(
    name="clear_conversation",
    description="Xóa lịch sử của một conversation_id khỏi RAM của Analytics Agent.",
)
def clear_conversation_tool(conversation_id: str) -> dict[str, Any]:
    """Xóa đúng một cuộc hội thoại, không ảnh hưởng các cuộc khác."""

    return {
        "conversation_id": conversation_id,
        "cleared": conversation_store.clear(conversation_id),
    }


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = load_settings()
    validate_settings(settings)

    validate_provider_credentials(settings)

    server.run(
        transport="streamable-http",
        host=settings.mcp_host,
        port=settings.mcp_port,
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
    )


if __name__ == "__main__":
    main()
