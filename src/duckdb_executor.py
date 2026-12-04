"""Thực thi SQL an toàn trên DuckDB/Parquet."""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

import duckdb
import sqlglot
from sqlglot import exp

from .config import load_settings
from .duckdb_runtime import duckdb_connection
from .duckdb_sql_guard import (
    check_duckdb_sql,
)


class DuckDBExecutionError(RuntimeError):
    """Không thể thực thi DuckDB SQL an toàn."""


def _jsonable(value: Any) -> Any:
    """Chuyển kiểu DuckDB thành dữ liệu JSON."""

    if isinstance(value, Decimal):
        return str(value)

    if isinstance(
        value,
        (date, datetime, time),
    ):
        return value.isoformat()

    if isinstance(value, (bytes, bytearray)):
        return "<binary omitted>"

    if isinstance(value, (list, tuple)):
        return [
            _jsonable(item)
            for item in value
        ]

    if isinstance(value, dict):
        return {
            key: _jsonable(item)
            for key, item in value.items()
        }

    return value


def _parameter_names(
    sql: str,
) -> set[str]:
    """Đọc named parameters dạng $parameter."""

    expression = sqlglot.parse_one(
        sql,
        read="duckdb",
    )

    return {
        node.name
        for node in expression.find_all(
            exp.Placeholder
        )
        if node.name
    }


def _validate_parameters(
    sql: str,
    parameters: dict[str, Any] | None,
) -> dict[str, Any]:
    """Kiểm tra parameters trước khi gửi cho DuckDB."""

    values = parameters or {}

    if not isinstance(values, dict):
        raise ValueError(
            "parameters phải là dictionary"
        )

    if len(values) > 30:
        raise ValueError(
            "Chỉ cho phép tối đa 30 parameters"
        )

    allowed_types = (
        str,
        int,
        float,
        bool,
        Decimal,
        date,
        datetime,
        type(None),
    )

    for name, value in values.items():
        if (
            not isinstance(name, str)
            or not name
            or not name.replace(
                "_",
                "a",
            ).isalnum()
            or name[0].isdigit()
        ):
            raise ValueError(
                f"Tên parameter không hợp lệ: "
                f"{name!r}"
            )

        if name.startswith("_agent_"):
            raise ValueError(
                "Tên parameter bắt đầu bằng "
                "_agent_ được dành riêng"
            )

        if not isinstance(
            value,
            allowed_types,
        ):
            raise ValueError(
                f"Kiểu parameter không được hỗ trợ: "
                f"{name}"
            )

        if (
            isinstance(value, str)
            and len(value) > 500
        ):
            raise ValueError(
                f"Parameter {name} vượt quá "
                "500 ký tự"
            )

    required = _parameter_names(sql)
    provided = set(values)

    missing = required - provided
    extra = provided - required

    if missing:
        raise ValueError(
            f"Thiếu SQL parameters: "
            f"{sorted(missing)}"
        )

    if extra:
        raise ValueError(
            "Parameters không được SQL sử dụng: "
            f"{sorted(extra)}"
        )

    return values


def execute_duckdb_sql(
    sql: str,
    parameters: dict[str, Any] | None = None,
    max_rows: int | None = None,
) -> dict[str, Any]:
    """Kiểm tra rồi thực thi một câu DuckDB SELECT."""

    settings = load_settings()

    checked = check_duckdb_sql(sql)

    values = _validate_parameters(
        checked.sql,
        parameters,
    )

    if max_rows is None:
        row_limit = settings.max_rows
    else:
        if (
            isinstance(max_rows, bool)
            or not isinstance(max_rows, int)
        ):
            raise ValueError(
                "max_rows phải là số nguyên"
            )

        row_limit = min(
            max(1, max_rows),
            settings.max_rows,
        )

    # Wrapper do hệ thống tạo, không phải do AI tạo.
    bounded_sql = f"""
        SELECT *
        FROM (
            {checked.sql}
        ) AS _agent_result
        LIMIT $_agent_row_limit
    """

    execution_parameters = {
        **values,
        "_agent_row_limit": row_limit + 1,
    }

    try:
        with duckdb_connection() as connection:
            cursor = connection.execute(
                bounded_sql,
                execution_parameters,
            )

            columns = [
                description[0]
                for description
                in cursor.description
            ]

            raw_rows = cursor.fetchall()

    except duckdb.Error as exc:
        raise DuckDBExecutionError(
            "Không thể thực thi DuckDB SQL an toàn"
        ) from exc

    truncated = len(raw_rows) > row_limit

    selected_rows = raw_rows[:row_limit]

    rows = [
        {
            column: _jsonable(value)
            for column, value
            in zip(columns, raw_row)
        }
        for raw_row in selected_rows
    ]

    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "row_limit": row_limit,
        "truncated": truncated,
        "sql_hash": checked.fingerprint,
        "referenced_views": (
            checked.referenced_views
        ),
        "engine": "duckdb",
    }