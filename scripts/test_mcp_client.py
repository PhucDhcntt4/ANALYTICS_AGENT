"""Gọi Analytics Agent qua MCP Streamable HTTP."""

from __future__ import annotations

import json
import sys

import anyio
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


MCP_URL = "http://127.0.0.1:8003/mcp"


async def call_analytics(question: str) -> None:
    async with streamable_http_client(
        MCP_URL,
        terminate_on_close=False,
    ) as streams:
        read_stream, write_stream = streams

        async with ClientSession(
            read_stream,
            write_stream,
            read_timeout_seconds=120,
        ) as session:
            server_info = await session.initialize()

            print(
                "Connected:",
                server_info.server_info.name,
            )

            available = await session.list_tools()
            tool_names = [
                tool.name
                for tool in available.tools
            ]

            print("Tools:", ", ".join(tool_names))

            if "ask_analytics" not in tool_names:
                raise RuntimeError(
                    "MCP Server không cung cấp ask_analytics"
                )

            result = await session.call_tool(
                "ask_analytics",
                arguments={
                    "question": question,
                },
                read_timeout_seconds=120,
            )

            if result.is_error:
                raise RuntimeError(
                    "Tool ask_analytics trả về lỗi"
                )

            if result.structured_content is not None:
                print(
                    json.dumps(
                        result.structured_content,
                        ensure_ascii=False,
                        indent=2,
                        default=str,
                    )
                )
                return

            for content in result.content:
                text = getattr(content, "text", None)

                if text:
                    print(text)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    question = " ".join(sys.argv[1:]).strip()

    if not question:
        print(
            'Cách dùng: python -m scripts.test_mcp_client '
            '"Câu hỏi phân tích"'
        )
        raise SystemExit(2)

    anyio.run(call_analytics, question)


if __name__ == "__main__":
    main()