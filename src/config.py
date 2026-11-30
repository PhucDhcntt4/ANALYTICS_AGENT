"""Đọc và kiểm tra cấu hình BigQuery Analytics Agent."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


def _bounded_integer(name: str, default: int, minimum: int, maximum: int) -> int:
    raw_value = os.getenv(name, str(default))
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} phải là số nguyên") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} phải nằm trong khoảng {minimum}..{maximum}")
    return value


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    gemini_model: str
    semantic_path: Path
    mcp_host: str
    mcp_port: int
    max_rows: int


def load_settings() -> Settings:
    semantic_path = Path(
        os.getenv("SEMANTIC_PATH", "semantics/data_analytics_catalog.yaml")
    )
    if not semantic_path.is_absolute():
        semantic_path = ROOT / semantic_path

    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
        semantic_path=semantic_path,
        mcp_host=os.getenv("MCP_HOST", "127.0.0.1"),
        mcp_port=_bounded_integer("MCP_PORT", 8000, 1, 65535),
        max_rows=_bounded_integer("MAX_ROWS", 100, 1, 500),
    )


def validate_settings(settings: Settings) -> None:
    if not settings.semantic_path.is_file():
        raise ValueError(
            f"Không tìm thấy Semantic Catalog: {settings.semantic_path}"
        )


if __name__ == "__main__":
    validate_settings(load_settings())
    print("Configuration OK")

