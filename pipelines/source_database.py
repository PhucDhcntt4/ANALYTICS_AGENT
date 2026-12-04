"""Kết nối PostgreSQL nguồn, không được dùng trong Agent runtime."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from .source_config import load_source_settings


@lru_cache(maxsize=1)
def get_source_engine() -> Engine:
    settings = load_source_settings()

    if settings.provider != "postgres":
        raise RuntimeError(
            "PostgreSQL engine chỉ dùng khi "
            "DATA_PROVIDER=postgres"
        )

    if not settings.database_url:
        raise RuntimeError(
            "Thiếu SOURCE_DATABASE_URL"
        )

    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=2,
        max_overflow=2,
    )

def check_source_connection() -> dict[str, Any]:
    sql = text(
        """
        SELECT
            current_database() AS database_name,
            current_user AS database_user,
            current_setting('transaction_read_only') AS read_only,
            current_setting('server_version') AS server_version
        """
    )

    with get_source_engine().connect() as connection:
        row = connection.execute(sql).mappings().one()

    return dict(row)
