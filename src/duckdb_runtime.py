"""Khởi tạo DuckDB in-memory và đăng ký các view Parquet."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import duckdb

from .dataset_catalog import load_dataset_catalog
from .gold_views import create_gold_views

BUSINESS_TIMEZONE = "Asia/Ho_Chi_Minh"
MEMORY_LIMIT = "2GB"
THREAD_COUNT = 4
MAX_EXECUTION_TIME_MS = 5_000


def _quote_identifier(value: str) -> str:
    """Escape tên schema, view và column."""

    return (
        '"'
        + value.replace('"', '""')
        + '"'
    )


def _quote_sql_string(value: str) -> str:
    """Escape chuỗi tin cậy trước khi đưa vào SQL."""

    return (
        "'"
        + value.replace("'", "''")
        + "'"
    )


def _create_view_sql(
    schema_name: str,
    dataset_name: str,
    dataset: dict,
) -> str:
    columns_sql = ",\n".join(
        (
            "            "
            f"{_quote_identifier(column.get('source', column_name))} "
            f"AS {_quote_identifier(column_name)}"
        )
        for column_name, column
        in dataset["columns"].items()
    )

    hive_partitioning = (
        "true"
        if dataset["hive_partitioning"]
        else "false"
    )

    schema_identifier = _quote_identifier(
        schema_name
    )

    dataset_identifier = _quote_identifier(
        dataset_name
    )

    location = _quote_sql_string(
        dataset["resolved_location"]
    )

    return f"""
        CREATE VIEW
            {schema_identifier}.{dataset_identifier}
        AS
        SELECT
{columns_sql}
        FROM read_parquet(
            {location},
            hive_partitioning = {hive_partitioning}
        )
    """


def create_duckdb_connection(
) -> duckdb.DuckDBPyConnection:
    """Tạo DuckDB in-memory đã được cấu hình an toàn."""

    catalog = load_dataset_catalog()

    connection = duckdb.connect(
        database=":memory:"
    )

    try:
        # DuckDB chỉ được phép đọc bên trong data_lake.
        connection.execute(
            """
            SET allowed_directories
                = $allowed_directories
            """,
            {
                "allowed_directories": [
                    catalog["data_lake_root"]
                ],
            },
        )

        # Chặn truy cập file ngoài các đường dẫn cho phép.
        connection.execute(
            "SET enable_external_access = false"
        )

        connection.execute(
            "SET TimeZone = "
            f"{_quote_sql_string(BUSINESS_TIMEZONE)}"
        )

        connection.execute(
            "SET memory_limit = "
            f"{_quote_sql_string(MEMORY_LIMIT)}"
        )

        connection.execute(
            f"SET threads = {THREAD_COUNT}"
        )

        connection.execute(
            "SET max_execution_time = "
            f"{MAX_EXECUTION_TIME_MS}"
        )

        schema_name = catalog[
            "schema_name"
        ]

        connection.execute(
            "CREATE SCHEMA "
            f"{_quote_identifier(schema_name)}"
        )

        for dataset_name, dataset in (
            catalog["datasets"].items()
        ):
            view_sql = _create_view_sql(
                schema_name,
                dataset_name,
                dataset,
            )

            connection.execute(view_sql)

        # Gold là các view KPI tin cậy được xây trên
        # các Silver view trong schema analytics. Cần tạo Gold
        # trước khi khóa cấu hình DuckDB runtime.
        create_gold_views(connection)

        # Không cho truy vấn thay đổi cấu hình Runtime.
        connection.execute(
            "SET lock_configuration = true"
        )

        return connection

    except Exception:
        connection.close()
        raise


@contextmanager
def duckdb_connection() -> Iterator[
    duckdb.DuckDBPyConnection
]:
    """Mở và tự động đóng DuckDB connection."""

    connection = create_duckdb_connection()

    try:
        yield connection
    finally:
        connection.close()
