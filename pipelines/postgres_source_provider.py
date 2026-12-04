"""PostgreSQL implementation của SourceProvider."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

import pyarrow as pa
from sqlalchemy import text

from .bronze_config import (
    FACT_TABLES,
    REFERENCE_TABLES,
)
from .source_database import get_source_engine
from .source_provider import (
    FactSummary,
    RowBatch,
    SourceConnectionInfo,
)


ALLOWED_TABLES = set(
    REFERENCE_TABLES + FACT_TABLES
)


def _validate_table_name(
    table_name: str,
) -> None:
    if table_name not in ALLOWED_TABLES:
        raise ValueError(
            f"Bảng nguồn không được phép: {table_name}"
        )


def _validate_batch_size(
    batch_size: int,
) -> None:
    if batch_size <= 0:
        raise ValueError(
            "batch_size phải lớn hơn 0"
        )


def _postgres_to_arrow(
    column: dict[str, object],
) -> pa.DataType:
    data_type = str(
        column["data_type"]
    ).lower()

    if data_type == "bigint":
        return pa.int64()

    if data_type in {
        "integer",
        "smallint",
    }:
        return pa.int32()

    if data_type in {
        "character varying",
        "character",
        "text",
    }:
        return pa.string()

    if data_type == "boolean":
        return pa.bool_()

    if data_type == "date":
        return pa.date32()

    if data_type == "timestamp with time zone":
        return pa.timestamp(
            "us",
            tz="UTC",
        )

    if data_type == "timestamp without time zone":
        return pa.timestamp("us")

    if data_type in {
        "numeric",
        "decimal",
    }:
        precision = int(
            column["numeric_precision"] or 38
        )
        scale = int(
            column["numeric_scale"] or 0
        )

        return pa.decimal128(
            min(precision, 38),
            scale,
        )

    raise ValueError(
        f"Chưa hỗ trợ PostgreSQL type: {data_type}"
    )


class PostgresSourceProvider:
    @property
    def provider_name(self) -> str:
        return "postgres"

    def check_connection(
        self,
    ) -> SourceConnectionInfo:
        sql = text(
            """
            SELECT
                current_database() AS database_name,
                current_user AS database_user,
                pg_is_in_recovery() AS is_replica,
                current_setting(
                    'transaction_read_only'
                ) AS read_only
            """
        )

        with get_source_engine().connect() as connection:
            row = connection.execute(
                sql
            ).mappings().one()

        if row["database_name"] != "retail_analytics_v1":
            raise RuntimeError(
                "Sai PostgreSQL database: "
                f"{row['database_name']}"
            )

        if row["is_replica"] is not True:
            raise RuntimeError(
                "Bronze pipeline phải đọc "
                "từ PostgreSQL replica"
            )

        if row["read_only"] != "on":
            raise RuntimeError(
                "PostgreSQL chưa read-only"
            )

        return SourceConnectionInfo(
            provider="postgres",
            source_name=str(
                row["database_name"]
            ),
            identity=str(
                row["database_user"]
            ),
            read_only=True,
            is_replica=True,
        )

    def get_arrow_schema(
        self,
        table_name: str,
    ) -> pa.Schema:
        _validate_table_name(table_name)

        sql = text(
            """
            SELECT
                column_name,
                data_type,
                is_nullable,
                numeric_precision,
                numeric_scale,
                ordinal_position
            FROM information_schema.columns
            WHERE table_schema = 'retail_v1'
              AND table_name = :table_name
            ORDER BY ordinal_position
            """
        )

        with get_source_engine().connect() as connection:
            rows = connection.execute(
                sql,
                {
                    "table_name": table_name,
                },
            ).mappings().all()

        if not rows:
            raise RuntimeError(
                "Không tìm thấy bảng "
                f"retail_v1.{table_name}"
            )

        return pa.schema(
            [
                pa.field(
                    str(row["column_name"]),
                    _postgres_to_arrow(
                        dict(row)
                    ),
                    nullable=(
                        row["is_nullable"]
                        == "YES"
                    ),
                )
                for row in rows
            ]
        )

    def read_fact_summary(
        self,
        table_name: str,
    ) -> FactSummary:
        if table_name not in FACT_TABLES:
            raise ValueError(
                f"Không phải fact table: {table_name}"
            )

        if table_name == "orders":
            sql = text(
                """
                SELECT
                    COUNT(*) AS row_count,
                    MIN(order_date) AS min_date,
                    MAX(order_date) AS max_date
                FROM retail_v1.orders
                """
            )
        else:
            sql = text(
                """
                SELECT
                    COUNT(*) AS row_count,
                    MIN(o.order_date) AS min_date,
                    MAX(o.order_date) AS max_date
                FROM retail_v1.order_items AS oi
                JOIN retail_v1.orders AS o
                  ON o.id = oi.order_id
                """
            )

        with get_source_engine().connect() as connection:
            connection.execute(
                text("SET statement_timeout = 0")
            )
            row = connection.execute(
                sql
            ).mappings().one()

        row_count = int(row["row_count"])

        if (
            row_count == 0
            or row["min_date"] is None
            or row["max_date"] is None
        ):
            raise RuntimeError(
                f"Fact table {table_name} đang rỗng"
            )

        return FactSummary(
            table_name=table_name,
            row_count=row_count,
            min_date=row["min_date"],
            max_date=row["max_date"],
        )

    def iter_reference_batches(
        self,
        table_name: str,
        batch_size: int,
    ) -> Iterator[RowBatch]:
        if table_name not in REFERENCE_TABLES:
            raise ValueError(
                "Không phải reference table: "
                f"{table_name}"
            )

        _validate_batch_size(batch_size)

        sql = text(
            f"""
            SELECT *
            FROM retail_v1."{table_name}"
            ORDER BY id
            """
        )

        with get_source_engine().connect() as connection:
            result = connection.execution_options(
                stream_results=True
            ).execute(sql).mappings()

            while True:
                records = result.fetchmany(
                    batch_size
                )

                if not records:
                    break

                yield [
                    dict(record)
                    for record in records
                ]

    def iter_fact_batches(
        self,
        table_name: str,
        start_date: datetime,
        end_date: datetime,
        batch_size: int,
    ) -> Iterator[RowBatch]:
        if table_name not in FACT_TABLES:
            raise ValueError(
                f"Không phải fact table: {table_name}"
            )

        if start_date >= end_date:
            raise ValueError(
                "start_date phải nhỏ hơn end_date"
            )

        _validate_batch_size(batch_size)

        if table_name == "orders":
            sql = text(
                """
                SELECT *
                FROM retail_v1.orders
                WHERE order_date >= :start_date
                  AND order_date < :end_date
                ORDER BY id
                """
            )
        else:
            sql = text(
                """
                SELECT oi.*
                FROM retail_v1.order_items AS oi
                JOIN retail_v1.orders AS o
                  ON o.id = oi.order_id
                WHERE o.order_date >= :start_date
                  AND o.order_date < :end_date
                ORDER BY oi.id
                """
            )

        with get_source_engine().connect() as connection:
            connection.execute(
                text("SET statement_timeout = 0")
            )

            result = connection.execution_options(
                stream_results=True
            ).execute(
                sql,
                {
                    "start_date": start_date,
                    "end_date": end_date,
                },
            ).mappings()

            while True:
                records = result.fetchmany(
                    batch_size
                )

                if not records:
                    break

                yield [
                    dict(record)
                    for record in records
                ]