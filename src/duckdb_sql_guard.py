"""Kiểm tra SQL trước khi thực thi trên DuckDB."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import Scope, traverse_scope

from .dataset_catalog import (
    load_dataset_catalog,
)


# Cho phép mặc định các hàm tính toán chỉ đọc của DuckDB. Chỉ chặn nhóm
# có khả năng đọc/ghi file, gọi nguồn ngoài, chạy SQL động hoặc thay đổi
# trạng thái sequence. Runtime còn khóa external access và configuration.
BLOCKED_FUNCTION_NAMES = {
    "GLOB",
    "GETENV",
    "HTTP_GET",
    "HTTP_POST",
    "QUERY",
    "QUERY_TABLE",
    "NEXTVAL",
    "SETVAL",
    "READ_BLOB",
    "READ_TEXT",
    "WRITE_TEXT",
    "PARQUET_SCAN",
    "CSV_SCAN",
    "JSON_SCAN",
    "DUCKDB_SCAN",
    "POSTGRES_SCAN",
    "POSTGRES_QUERY",
    "MYSQL_SCAN",
    "MYSQL_QUERY",
    "SQLITE_SCAN",
    "DELTA_SCAN",
    "ICEBERG_SCAN",
}

BLOCKED_FUNCTION_PREFIXES = (
    "READ_",
    "WRITE_",
    "HTTP_",
    "S3_",
    "AZURE_",
    "GCS_",
    "POSTGRES_",
    "MYSQL_",
    "SQLITE_",
    "DELTA_",
    "ICEBERG_",
)


FORBIDDEN_NODE_TYPES = tuple(
    node_type
    for node_name in (
        "Insert",
        "Update",
        "Delete",
        "Drop",
        "Create",
        "Alter",
        "Command",
        "Merge",
        "Grant",
        "Revoke",
        "Copy",
        "Execute",
        "Transaction",
        "Into",
        "Set",
        "Use",
        "Lock",
        "Attach",
        "Detach",
        "Pragma",
        "Install",
        "Load",
        "Call",
        "Export",
        "Import",
    )
    if (
        node_type := getattr(
            exp,
            node_name,
            None,
        )
    )
    is not None
)


@dataclass(frozen=True)
class CheckedDuckDBSQL:
    sql: str
    referenced_views: list[str]
    fingerprint: str


class DuckDBSQLRejected(ValueError):
    """SQL không đáp ứng chính sách DuckDB."""


MAX_CTES = 10


def _contains_select_star(
    expression: exp.Select,
) -> bool:
    """Phát hiện SELECT * và SELECT alias.*."""

    for projection in expression.expressions:
        if isinstance(
            projection,
            exp.Star,
        ):
            return True

        if (
            isinstance(projection, exp.Column)
            and isinstance(
                projection.this,
                exp.Star,
            )
        ):
            return True

    return False


def _projection_aliases(
    expression: exp.Select,
) -> set[str]:
    aliases: set[str] = set()

    for projection in expression.expressions:
        if isinstance(projection, exp.Alias):
            alias = projection.alias

            if alias:
                aliases.add(alias.lower())

    return aliases


def _validate_grouped_revenue_contribution(
    expression: exp.Select,
) -> None:
    """Bảo đảm tỷ trọng theo nhóm dùng tổng toàn cục."""
    if expression.args.get("group") is None:
        return

    for projection in expression.expressions:
        if not isinstance(projection, exp.Alias):
            continue
        if projection.alias.lower() != "revenue_contribution_pct":
            continue
        if not any(
            isinstance(node, exp.Window)
            for node in projection.walk()
        ):
            raise DuckDBSQLRejected(
                "Tỷ trọng doanh thu theo nhiều nhóm phải chia cho "
                "tổng toàn cục bằng window aggregate"
            )


def _scope_output_columns(scope: Scope) -> set[str]:
    """Lấy schema đầu ra của CTE, subquery hoặc table expression."""

    names = scope.outer_columns or scope.expression.named_selects
    columns = {
        str(name).lower()
        for name in names
        if str(name).strip()
    }

    if not columns:
        raise DuckDBSQLRejected(
            "CTE phải khai báo tên cho các cột kết quả"
        )

    return columns


def _validate_scopes(
    expression: exp.Query,
    datasets: dict,
) -> set[str]:
    """Kiểm tra bảng/cột theo từng scope truy vấn độc lập."""

    referenced_views: set[str] = set()

    for scope in traverse_scope(expression):
        relation_columns: dict[str, set[str]] = {}

        for alias, source in scope.sources.items():
            normalized_alias = alias.lower()

            if isinstance(source, Scope):
                relation_columns[normalized_alias] = (
                    _scope_output_columns(source)
                )
                continue

            if not isinstance(source, exp.Table):
                raise DuckDBSQLRejected(
                    "Nguồn dữ liệu trong SQL chưa được phê duyệt"
                )

            if source.catalog:
                raise DuckDBSQLRejected(
                    "Không cho phép database catalog trong tên bảng"
                )

            schema_name = (source.db or "").lower()
            view_name = (source.name or "").lower()

            if schema_name != "analytics":
                raise DuckDBSQLRejected(
                    "Chỉ được truy cập analytics.<view>"
                )

            if view_name not in datasets:
                raise DuckDBSQLRejected(
                    f"View analytics.{view_name} chưa được phê duyệt"
                )

            relation_columns[normalized_alias] = {
                column.lower()
                for column in datasets[view_name]["columns"]
            }
            referenced_views.add(view_name)

        projection_aliases = (
            _projection_aliases(scope.expression)
            if isinstance(scope.expression, exp.Select)
            else set()
        )

        for column in scope.columns:
            column_name = column.name.lower()

            if column_name == "*":
                continue

            if column.catalog:
                raise DuckDBSQLRejected(
                    "Không cho phép database catalog trong tên cột"
                )

            if column.db and column.db.lower() != "analytics":
                raise DuckDBSQLRejected(
                    "Chỉ cho phép cột thuộc schema analytics"
                )

            table_alias = (column.table or "").lower()

            if table_alias:
                approved_columns = relation_columns.get(table_alias)

                if approved_columns is None:
                    raise DuckDBSQLRejected(
                        f"Table alias chưa được khai báo: {table_alias}"
                    )

                if column_name not in approved_columns:
                    raise DuckDBSQLRejected(
                        f"Cột chưa được phê duyệt: "
                        f"{table_alias}.{column_name}"
                    )

                continue

            # Alias kết quả dùng trong ORDER BY thường không xuất hiện trong
            # scope.columns, nhưng vẫn giữ nhánh này để tương thích parser.
            if column_name in projection_aliases:
                continue

            matching_relations = [
                alias
                for alias, approved_columns in relation_columns.items()
                if column_name in approved_columns
            ]

            if not matching_relations:
                raise DuckDBSQLRejected(
                    f"Cột chưa được phê duyệt: {column_name}"
                )

            if len(matching_relations) > 1:
                raise DuckDBSQLRejected(
                    f"Cột không rõ thuộc nguồn nào: {column_name}"
                )

    return referenced_views


def _function_name(node: exp.Func) -> str:
    """Chuẩn hóa tên hàm do sqlglot parse."""

    function_name = node.sql_name().upper()

    if function_name == "ANONYMOUS":
        function_name = str(node.this).upper()

    return function_name


def _is_blocked_function(function_name: str) -> bool:
    """Chặn I/O, external scan, SQL động và hàm thay đổi trạng thái."""

    return (
        function_name in BLOCKED_FUNCTION_NAMES
        or function_name.startswith(BLOCKED_FUNCTION_PREFIXES)
    )


def check_duckdb_sql(
    sql: str,
) -> CheckedDuckDBSQL:
    """Parse và kiểm tra một câu DuckDB SELECT."""

    if not isinstance(sql, str):
        raise DuckDBSQLRejected(
            "SQL phải là chuỗi"
        )

    if not sql.strip():
        raise DuckDBSQLRejected(
            "SQL không được rỗng"
        )

    if len(sql) > 12_000:
        raise DuckDBSQLRejected(
            "SQL vượt quá 12.000 ký tự"
        )

    try:
        statements = [
            statement
            for statement in sqlglot.parse(
                sql,
                read="duckdb",
            )
            if statement is not None
        ]
    except sqlglot.errors.ParseError as exc:
        raise DuckDBSQLRejected(
            "Không phân tích được DuckDB SQL"
        ) from exc

    if len(statements) != 1:
        raise DuckDBSQLRejected(
            "Chỉ được phép chạy một câu SQL"
        )

    expression = statements[0]

    if not isinstance(expression, exp.Query):
        raise DuckDBSQLRejected(
            "Chỉ cho phép truy vấn SELECT chỉ đọc"
        )

    if any(
        select_node.args.get("into")
        for select_node in expression.find_all(exp.Select)
    ):
        raise DuckDBSQLRejected(
            "SELECT INTO không được phép"
        )

    select_nodes = list(expression.find_all(exp.Select))

    for select_node in select_nodes:
        _validate_grouped_revenue_contribution(select_node)

    cte_nodes = list(expression.find_all(exp.CTE))
    if any(
        with_clause.args.get("recursive")
        for with_clause in expression.find_all(exp.With)
    ):
        raise DuckDBSQLRejected(
            "Không cho phép CTE đệ quy"
        )

    if len(cte_nodes) > MAX_CTES:
        raise DuckDBSQLRejected(
            f"SQL chỉ được dùng tối đa {MAX_CTES} CTE"
        )

    catalog = load_dataset_catalog()
    datasets = catalog["datasets"]

    for node in expression.walk():
        if isinstance(
            node,
            FORBIDDEN_NODE_TYPES,
        ):
            raise DuckDBSQLRejected(
                "Cấu trúc SQL không được phép: "
                f"{type(node).__name__}"
            )

        # AND và OR là toán tử logic, không phải
        # hàm SQL do người dùng gọi.
        if isinstance(node, exp.Connector):
            continue

        if isinstance(node, exp.Func):
            function_name = _function_name(node)

            if not _is_blocked_function(function_name):
                continue

            raise DuckDBSQLRejected(
                "Hàm SQL có khả năng truy cập hoặc thay đổi "
                "nguồn bên ngoài nên bị chặn: "
                f"{function_name}"
            )

    referenced_views = _validate_scopes(
        expression,
        datasets,
    )

    if not referenced_views:
        raise DuckDBSQLRejected(
            "SQL phải sử dụng ít nhất "
            "một analytics view"
        )

    # DuckDB dùng named parameters dạng $parameter.
    execution_sql = expression.sql(
        dialect="duckdb"
    )

    normalized_sql = execution_sql

    fingerprint = hashlib.sha256(
        normalized_sql.encode("utf-8")
    ).hexdigest()[:16]

    return CheckedDuckDBSQL(
        sql=execution_sql,
        referenced_views=sorted(
            referenced_views
        ),
        fingerprint=fingerprint,
    )
