"""MCP client gọi Analytics Agent qua Streamable HTTP."""

from __future__ import annotations

import json
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


class AnalyticsServiceError(RuntimeError):
    """Không thể nhận kết quả hợp lệ từ Analytics MCP Server."""


class AnalyticsMCPClient:
    def __init__(self, url: str, timeout_seconds: float) -> None:
        self.url = url
        self.timeout_seconds = timeout_seconds

    async def ask(
        self,
        question: str,
        conversation_id: str,
    ) -> dict[str, Any]:
        try:
            async with streamable_http_client(
                self.url,
                terminate_on_close=False,
            ) as streams:
                read_stream, write_stream = streams

                async with ClientSession(
                    read_stream,
                    write_stream,
                    read_timeout_seconds=self.timeout_seconds,
                ) as session:
                    await session.initialize()
                    result = await session.call_tool(
                        "ask_analytics",
                        arguments={
                            "question": question,
                            "conversation_id": conversation_id,
                        },
                        read_timeout_seconds=self.timeout_seconds,
                    )
        except Exception as exc:
            raise AnalyticsServiceError(
                "Không thể kết nối Analytics MCP Server."
            ) from exc

        if getattr(result, "is_error", False):
            raise AnalyticsServiceError(
                "Analytics MCP tool trả về lỗi."
            )

        structured = getattr(result, "structured_content", None)
        if isinstance(structured, dict):
            return structured

        for content in getattr(result, "content", []):
            text = getattr(content, "text", None)
            if not text:
                continue
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed

        raise AnalyticsServiceError(
            "Analytics MCP Server không trả JSON hợp lệ."
        )

    async def clear_conversation(
        self,
        conversation_id: str,
    ) -> dict[str, Any]:
        """Yêu cầu MCP xóa một cuộc hội thoại khỏi RAM."""

        try:
            async with streamable_http_client(
                self.url,
                terminate_on_close=False,
            ) as streams:
                read_stream, write_stream = streams

                async with ClientSession(
                    read_stream,
                    write_stream,
                    read_timeout_seconds=self.timeout_seconds,
                ) as session:
                    await session.initialize()
                    result = await session.call_tool(
                        "clear_conversation",
                        arguments={
                            "conversation_id": conversation_id,
                        },
                        read_timeout_seconds=self.timeout_seconds,
                    )
        except Exception as exc:
            raise AnalyticsServiceError(
                "Không thể xóa cuộc hội thoại trên Analytics MCP Server."
            ) from exc

        if getattr(result, "is_error", False):
            raise AnalyticsServiceError(
                "Analytics MCP tool không thể xóa cuộc hội thoại."
            )

        structured = getattr(result, "structured_content", None)
        if isinstance(structured, dict):
            return structured

        for content in getattr(result, "content", []):
            text = getattr(content, "text", None)
            if not text:
                continue
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed

        raise AnalyticsServiceError(
            "Analytics MCP Server không trả kết quả xóa hợp lệ."
        )
