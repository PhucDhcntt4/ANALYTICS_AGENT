"""MCP Server cung cấp Analytics Agent cho các client."""

from __future__ import annotations

import logging
from typing import Any

from mcp.server.mcpserver import MCPServer

from .agent import ask_analytics
from .config import load_settings, validate_settings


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


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = load_settings()
    validate_settings(settings)

    if not settings.gemini_api_key:
        raise RuntimeError(
            "Thiếu GEMINI_API_KEY trong file .env"
        )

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
