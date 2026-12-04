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
    ai_provider: str
    gemini_api_key: str
    gemini_model: str
    openai_api_key: str
    openai_model: str
    semantic_path: Path
    mcp_host: str
    mcp_port: int
    max_rows: int
    allow_llm_sql_fallback: bool = False
    query_timeout_ms: int = 60000
    maximum_bytes_billed: int | None = None
    planner_mode: str = "adaptive"
    adaptive_max_attempts: int = 3


def load_settings() -> Settings:
    semantic_path = Path(
        os.getenv("SEMANTIC_PATH", "semantics/data_analytics_catalog.yaml")
    )
    if not semantic_path.is_absolute():
        semantic_path = ROOT / semantic_path

    ai_provider = os.getenv("AI_PROVIDER", "gemini").strip().lower()
    if ai_provider not in {"gemini", "openai"}:
        raise ValueError("AI_PROVIDER chỉ cho phép gemini hoặc openai")

    planner_mode = os.getenv("ANALYTICS_PLANNER_MODE", "adaptive").strip().lower()
    if planner_mode not in {"adaptive", "semantic"}:
        raise ValueError("ANALYTICS_PLANNER_MODE must be adaptive or semantic")

    return Settings(
        planner_mode=planner_mode,
        adaptive_max_attempts=_bounded_integer("ADAPTIVE_MAX_ATTEMPTS", 3, 1, 5),
        ai_provider=ai_provider,
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
        openai_api_key=os.getenv("OPENAI_API_KEY", ""),
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
        semantic_path=semantic_path,
        mcp_host=os.getenv("MCP_HOST", "127.0.0.1"),
        mcp_port=_bounded_integer("MCP_PORT", 8000, 1, 65535),
        max_rows=_bounded_integer("MAX_ROWS", 5000, 1, 10000),
        allow_llm_sql_fallback=os.getenv("ALLOW_LLM_SQL_FALLBACK", "false").strip().lower() == "true",
        query_timeout_ms=_bounded_integer("QUERY_TIMEOUT_MS", 60000, 1000, 600000),
        maximum_bytes_billed=int(os.environ["BIGQUERY_MAX_BYTES_BILLED"]) if os.getenv("BIGQUERY_MAX_BYTES_BILLED") else None,
    )


def validate_settings(settings: Settings) -> None:
    if not settings.semantic_path.is_file():
        raise ValueError(
            f"Không tìm thấy Semantic Catalog: {settings.semantic_path}"
        )


if __name__ == "__main__":
    validate_settings(load_settings())
    print("Configuration OK")

