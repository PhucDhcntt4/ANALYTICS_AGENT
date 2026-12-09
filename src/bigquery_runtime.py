"""Read-only BigQuery runtime used by the Analytics Agent."""

from __future__ import annotations

import hashlib
import os
import re
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

import sqlglot
from google.api_core.exceptions import GoogleAPICallError
from google.cloud import bigquery
from sqlglot import exp

from .config import load_settings
from .semantic import catalog
from .sql_diagnostics import format_sql_parse_error


class BigQuerySQLRejected(ValueError):
    """Query is outside the BigQuery read-only policy."""


class BigQueryExecutionError(RuntimeError):
    """BigQuery query could not be executed."""

    def __init__(
        self,
        message: str,
        *,
        sql: str = "",
        detail: str = "",
    ) -> None:
        super().__init__(message)
        self.sql = sql
        self.detail = detail or message


def _project() -> str:
    return os.getenv("BIGQUERY_PROJECT_ID", "").strip()


def _dataset() -> str:
    return os.getenv("BIGQUERY_ANALYTICS_DATASET_ID", "data_analytics").strip()


def bigquery_dataset_id() -> str:
    """Dataset vật lý đang được Analytics Agent sử dụng."""
    return _dataset()


def bigquery_project_id() -> str:
    """Google Cloud project đang được Analytics Agent sử dụng."""
    project = _project()
    if not project:
        raise RuntimeError("Thiếu BIGQUERY_PROJECT_ID")
    return project


def bigquery_table_reference(table_name: str) -> str:
    """Tên bảng BigQuery đầy đủ, chỉ cho phép bảng trong Semantic Catalog."""
    if table_name not in catalog()["tables"]:
        raise BigQuerySQLRejected(f"Bảng chưa được phê duyệt: {table_name}")
    project = _project()
    dataset = _dataset()
    if not project or not dataset:
        raise RuntimeError("Thiếu BIGQUERY_PROJECT_ID hoặc BIGQUERY_ANALYTICS_DATASET_ID")
    return f"`{project}.{dataset}.{table_name}`"


def _location() -> str:
    return os.getenv("BIGQUERY_LOCATION", "asia-southeast1").strip()


def _client() -> bigquery.Client:
    project = _project()
    if not project:
        raise RuntimeError("Thiếu BIGQUERY_PROJECT_ID")
    return bigquery.Client(project=project, location=_location())


def _jsonable(value: Any) -> Any:
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return "<binary omitted>"
    return value


def _prepare_sql(sql: str) -> str:
    if not isinstance(sql, str) or not sql.strip():
        raise BigQuerySQLRejected("SQL không được rỗng")
    # Do not impose an application-level limit on analytical complexity.
    # Keep only a generous transport guard near BigQuery's query-size class.
    if len(sql.encode("utf-8")) > 1_000_000:
        raise BigQuerySQLRejected("SQL vượt quá 1 MB")
    # Mô hình có thể sinh $$name hoặc $name;
    # normalize both to GoogleSQL's named parameter syntax.
    normalized = re.sub(r"\$\$([A-Za-z_][A-Za-z0-9_]*)", r"@\1", sql)
    normalized = re.sub(r"(?<!\$)\$([A-Za-z_][A-Za-z0-9_]*)", r"@\1", normalized)
    # Accept SQLAlchemy-style binds that older planner responses may emit.
    normalized = re.sub(r"(?<![:A-Za-z0-9_]):([A-Za-z_][A-Za-z0-9_]*)", r"@\1", normalized)
    # sqlglot 30.27 may parse an untyped temporal array at top level but fail
    # for the same valid BigQuery expression inside a CTE, for example:
    #   UNNEST([DATE('2026-01-01'), DATE('2026-02-01')])
    # Make the element type explicit before parsing.  This is representation
    # only and preserves every value and its order.
    normalized = re.sub(
        r"(?is)(\bUNNEST\s*\(\s*)\[\s*(DATE|DATETIME|TIMESTAMP)\s*\(",
        lambda match: (
            f"{match.group(1)}ARRAY<{match.group(2).upper()}>["
            f"{match.group(2).upper()}("
        ),
        normalized,
    )
    return re.sub(r"(?<![A-Za-z0-9_.])analytics\.", f"{_dataset()}.", normalized)


def check_bigquery_sql(sql: str) -> tuple[str, list[str], str]:
    normalized = _prepare_sql(sql)
    time_column_types = {
        column_name.lower(): str(column.get("data_type", "")).lower()
        for table in catalog()["tables"].values()
        for column_name, column in table.get("columns", {}).items()
        if str(column.get("data_type", "")).lower()
        in {"timestamp", "timestamptz", "timestamp with time zone", "datetime"}
    }
    try:
        statements = [s for s in sqlglot.parse(normalized, read="bigquery") if s]
    except sqlglot.errors.ParseError as exc:
        raise BigQuerySQLRejected(
            format_sql_parse_error(exc, parser_version=getattr(sqlglot, "__version__", ""))
        ) from exc
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise BigQuerySQLRejected("Chỉ cho phép một câu SELECT")
    tree = statements[0]

    # BigQuery only accepts non-ASCII identifier characters when the
    # identifier is quoted with backticks. Models may produce a readable
    # Vietnamese output alias such as `san_tmđt` and then reference that alias
    # in GROUP BY/ORDER BY without quoting it. sqlglot accepts that syntax but
    # BigQuery rejects the first UTF-8 byte (for example \304). Quote every
    # non-ASCII identifier consistently in the AST. This changes only the
    # representation of names; string literals and business logic are intact.
    for identifier in tree.find_all(exp.Identifier):
        if not str(identifier.this).isascii():
            identifier.set("quoted", True)

    # GENERATE_*_ARRAY already returns an ARRAY. Models occasionally emit
    # UNNEST([GENERATE_DATE_ARRAY(...)]) which constructs ARRAY<ARRAY<...>> and
    # BigQuery rejects nested arrays. This is a representation-only repair;
    # removing the redundant array constructor preserves every generated date.
    generated_array_types = (exp.GenerateDateArray, exp.GenerateTimestampArray)
    for array in list(tree.find_all(exp.Array)):
        values = list(array.expressions)
        if (
            isinstance(array.parent, exp.Unnest)
            and len(values) == 1
            and isinstance(values[0], generated_array_types)
        ):
            array.replace(values[0].copy())

    # A planner may mistakenly wrap an already-typed DATETIME/TIMESTAMP in
    # TIMESTAMP(..., timezone) while calculating recency. Correct MAX(time)
    # to DATE(MAX(time)); reject the invalid conversion for other expressions.
    for timestamp_call in list(tree.find_all(exp.Timestamp)):
        zone = timestamp_call.args.get("zone")
        timestamp_expr = timestamp_call.this
        referenced_time_columns = {
            column.name.lower()
            for column in timestamp_expr.find_all(exp.Column)
        }
        matched_time_columns = referenced_time_columns & time_column_types.keys()
        if zone and matched_time_columns:
            if isinstance(timestamp_expr, exp.Max):
                has_datetime_column = any(
                    time_column_types[name] == "datetime"
                    for name in matched_time_columns
                )
                date_expression = exp.Date(this=timestamp_expr.copy())
                if not has_datetime_column:
                    date_expression.set("zone", zone.copy())
                timestamp_call.replace(date_expression)
            else:
                column_name = sorted(matched_time_columns)[0]
                raise BigQuerySQLRejected(
                    f"TIMESTAMP() đang nhận cột {column_name} vốn đã là kiểu "
                    "thời gian. Hãy so sánh trực tiếp với tham số cùng kiểu; "
                    "dùng DATE(cột) khi cần nhóm theo ngày."
                )

    forbidden_names = {
        "Insert", "Update", "Delete", "Drop", "Create", "Alter", "Merge",
        "Grant", "Revoke", "Command", "Copy", "Execute", "Transaction",
        "Set", "Use", "Into", "Call", "Export", "Import",
    }
    forbidden = tuple(getattr(exp, n) for n in forbidden_names if hasattr(exp, n))
    if any(isinstance(node, forbidden) for node in tree.walk()):
        raise BigQuerySQLRejected("Truy vấn có cấu trúc làm thay đổi dữ liệu")

    allowed = set(catalog()["tables"])
    cte_names = {
        cte.alias_or_name.lower()
        for cte in tree.find_all(exp.CTE)
        if cte.alias_or_name
    }
    refs: set[str] = set()
    for table in tree.find_all(exp.Table):
        name = table.name.lower()
        dataset = (table.db or "").lower()
        project = (table.catalog or "").lower()

        # A reference to an unqualified CTE is an in-query result, not a
        # physical BigQuery table. Its underlying physical tables are checked
        # separately by this same walk.
        if not dataset and not project and name in cte_names:
            continue

        if name not in allowed or dataset != _dataset().lower():
            raise BigQuerySQLRejected(
                f"Chỉ được truy cập {_dataset()}.<bảng đã duyệt>; từ chối {table.sql()}"
            )
        if project and project != _project().lower():
            raise BigQuerySQLRejected("Không cho phép truy cập project BigQuery khác")
        if not project:
            # Default project is explicitly set by the configured BigQuery client.
            # Do not change the SQL text here; job metadata identifies the project.
            pass
        refs.add(name)

    if not refs:
        raise BigQuerySQLRejected(
            f"SQL phải đọc ít nhất một bảng trong dataset {_dataset()}"
        )

    # Reject table-valued/external functions; regular scalar and aggregate
    # GoogleSQL functions remain available for analysis.
    blocked_functions = {"EXTERNAL_QUERY", "ML.PREDICT", "ML.GENERATE_TEXT"}
    for fn in tree.find_all(exp.Func):
        fn_name = (fn.name if isinstance(fn, exp.Anonymous) else fn.sql_name()).upper()
        if isinstance(fn.parent, exp.Dot):
            raise BigQuerySQLRejected("Qualified routine calls are not allowed")
        if fn_name in blocked_functions or fn_name.startswith(("REMOTE_", "EXTERNAL_")):
            raise BigQuerySQLRejected(f"Hàm ngoài không được phép: {fn_name}")

    rendered = tree.sql(dialect="bigquery")
    return rendered, sorted(refs), hashlib.sha256(rendered.encode()).hexdigest()[:16]


def _parameters(sql: str, values: dict[str, Any] | None) -> list[bigquery.ScalarQueryParameter]:
    parameters = values or {}
    if not isinstance(parameters, dict) or len(parameters) > 10_000:
        raise ValueError("parameters không hợp lệ hoặc vượt quá 10.000 giá trị")
    used = set(re.findall(r"@([A-Za-z_][A-Za-z0-9_]*)", sql))
    if used != set(parameters):
        raise ValueError(
            "SQL parameters không khớp sau chuẩn hóa: "
            f"cần={sorted(used)}, có={sorted(parameters)}. "
            "Hãy kiểm tra SQL Planner có dùng đúng placeholder cho mọi giá trị không."
        )
    result = []
    for name, value in parameters.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or name.startswith("_agent_"):
            raise ValueError(f"Tên parameter không hợp lệ: {name}")
        if isinstance(value, bool):
            kind = "BOOL"
        elif isinstance(value, int):
            kind = "INT64"
        elif isinstance(value, Decimal):
            kind = "NUMERIC"
        elif isinstance(value, datetime):
            # Python datetime không timezone là BigQuery DATETIME; giá trị có
            # timezone là một thời điểm tuyệt đối và được gửi dưới dạng TIMESTAMP.
            kind = "DATETIME" if value.tzinfo is None else "TIMESTAMP"
        elif isinstance(value, date):
            kind = "DATE"
        elif isinstance(value, float):
            kind = "FLOAT64"
        elif isinstance(value, str):
            if len(value.encode("utf-8")) > 1_000_000:
                raise ValueError(f"Parameter {name} vượt quá 1 MB")
            kind = "STRING"
        else:
            raise ValueError(f"Kiểu parameter không hỗ trợ: {name}")
        result.append(bigquery.ScalarQueryParameter(name, kind, value))
    return result


def execute_bigquery_sql(
    sql: str,
    parameters: dict[str, Any] | None = None,
    max_rows: int | None = None,
) -> dict[str, Any]:
    settings = load_settings()
    checked_sql, refs, fingerprint = check_bigquery_sql(sql)
    query_params = _parameters(checked_sql, parameters)
    row_limit = min(max(1, max_rows or settings.max_rows), settings.max_rows)
    # Limit downloaded results rather than wrap the SQL: an outer SELECT
    # would lose the ORDER BY guarantee of the approved query.
    executed_sql = checked_sql
    config = bigquery.QueryJobConfig(query_parameters=query_params, use_legacy_sql=False)
    if settings.maximum_bytes_billed is not None:
        if settings.maximum_bytes_billed <= 0: raise ValueError("BIGQUERY_MAX_BYTES_BILLED must be positive")
        config.maximum_bytes_billed = settings.maximum_bytes_billed
    config.job_timeout_ms = settings.query_timeout_ms
    try:
        timeout = settings.query_timeout_ms / 1000
        job = _client().query(executed_sql, job_config=config, location=_location(), timeout=timeout)
        try:
            row_iterator = job.result(timeout=timeout, max_results=row_limit + 1)
        except TimeoutError:
            job.cancel()
            raise
        columns = [
            field.name
            for field in (getattr(row_iterator, "schema", None) or job.schema or [])
        ]
        rows = list(row_iterator)
    except GoogleAPICallError as exc:
        raw_detail = getattr(exc, "message", None) or str(exc)
        safe_detail = re.sub(r"\s+", " ", raw_detail).strip()
        raise BigQueryExecutionError(
            "BigQuery không thực thi được truy vấn: "
            f"{safe_detail}",
            sql=checked_sql,
            detail=safe_detail,
        ) from exc
    total_rows = getattr(row_iterator, "total_rows", None)
    truncated = len(rows) > row_limit or (total_rows is not None and total_rows > row_limit)
    chosen = rows[:row_limit]
    return {
        "sql": checked_sql,
        "executed_sql": executed_sql,
        "executed_sql_hash": fingerprint,
        "total_rows": total_rows,
        "bigquery_job_id": job.job_id,
        "bytes_processed": job.total_bytes_processed,
        "bytes_billed": job.total_bytes_billed,
        "column_schema": [{"name": field.name, "data_type": field.field_type} for field in (getattr(row_iterator, "schema", None) or job.schema or [])],
        "columns": columns,
        "rows": [{name: _jsonable(row[name]) for name in columns} for row in chosen],
        "row_count": len(chosen),
        "row_limit": row_limit,
        "truncated": truncated,
        "sql_hash": fingerprint,
        "referenced_views": refs,
        "engine": "bigquery",
    }


def dry_run_bigquery_sql(
    sql: str,
    parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate GoogleSQL against BigQuery without reading result rows.

    BigQuery remains the authoritative checker for column resolution,
    function signatures and DATE/DATETIME/TIMESTAMP compatibility.  The job
    is dry-run only: it does not execute the query or mutate source data.
    """
    settings = load_settings()
    checked_sql, refs, fingerprint = check_bigquery_sql(sql)
    query_params = _parameters(checked_sql, parameters)
    config = bigquery.QueryJobConfig(
        query_parameters=query_params,
        use_legacy_sql=False,
        dry_run=True,
        use_query_cache=False,
    )
    if settings.maximum_bytes_billed is not None:
        if settings.maximum_bytes_billed <= 0:
            raise ValueError("BIGQUERY_MAX_BYTES_BILLED must be positive")
        config.maximum_bytes_billed = settings.maximum_bytes_billed
    try:
        job = _client().query(
            checked_sql,
            job_config=config,
            location=_location(),
            timeout=settings.query_timeout_ms / 1000,
        )
    except GoogleAPICallError as exc:
        raw_detail = getattr(exc, "message", None) or str(exc)
        safe_detail = re.sub(r"\s+", " ", raw_detail).strip()
        raise BigQueryExecutionError(
            "BigQuery Dry Run từ chối truy vấn: " + safe_detail,
            sql=checked_sql,
            detail=safe_detail,
        ) from exc
    return {
        "sql": checked_sql,
        "sql_hash": fingerprint,
        "referenced_views": refs,
        "bigquery_job_id": getattr(job, "job_id", None),
        "bytes_processed": getattr(job, "total_bytes_processed", None),
        "dry_run": True,
    }


def list_bigquery_tables() -> dict[str, list[str]]:
    client = _client()
    dataset_id = f"{_project()}.{_dataset()}"
    actual = {t.table_id for t in client.list_tables(dataset_id)}
    approved = set(catalog()["tables"])
    return {
        "available": sorted(actual & approved),
        "missing_in_runtime": sorted(approved - actual),
        "not_in_catalog": sorted(actual - approved),
    }


def describe_bigquery_table(table_name: str) -> dict[str, Any]:
    spec = catalog()["tables"].get(table_name)
    if spec is None:
        raise ValueError(f"Bảng chưa được duyệt: {table_name}")
    table = _client().get_table(f"{_project()}.{_dataset()}.{table_name}")
    semantic_columns = spec.get("columns", {})
    return {
        "view": f"{_dataset()}.{table_name}",
        "description": spec["description"],
        "primary_key": spec["primary_key"],
        "columns": [
            {
                "name": f.name,
                "database_type": f.field_type,
                "nullable": f.mode != "REQUIRED",
                "description": semantic_columns.get(f.name.lower(), {}).get("description", ""),
                "semantic_type": semantic_columns.get(f.name.lower(), {}).get("semantic_type", "unknown"),
            }
            for f in table.schema
        ],
    }
