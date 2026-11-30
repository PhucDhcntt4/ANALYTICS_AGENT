"""Cấu hình của Analytics Client Backend."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv


BACKEND_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    app_host: str
    app_port: int
    analytics_mcp_url: str
    analytics_timeout_seconds: float


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    host = os.getenv("APP_HOST", "127.0.0.1").strip()
    port = int(os.getenv("APP_PORT", "8200"))
    mcp_url = os.getenv(
        "ANALYTICS_MCP_URL",
        "http://127.0.0.1:8003/mcp",
    ).strip().rstrip("/")
    timeout = float(os.getenv("ANALYTICS_TIMEOUT_SECONDS", "180"))

    if not 1 <= port <= 65535:
        raise ValueError("APP_PORT không hợp lệ")
    if not mcp_url.startswith(("http://", "https://")):
        raise ValueError("ANALYTICS_MCP_URL phải là HTTP URL")
    if not 5 <= timeout <= 600:
        raise ValueError("ANALYTICS_TIMEOUT_SECONDS phải từ 5 đến 600")

    return Settings(
        app_host=host,
        app_port=port,
        analytics_mcp_url=mcp_url,
        analytics_timeout_seconds=timeout,
    )
