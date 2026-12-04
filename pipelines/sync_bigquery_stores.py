"""Đồng bộ dimension stores từ PostgreSQL Replica lên BigQuery."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any
from uuid import uuid4

from sqlalchemy import text

from pipelines.bigquery_snapshot_loader import (
    SnapshotTarget,
    prepare_snapshot_rows,
    snapshot_target,
    sync_snapshot,
)
from pipelines.postgres_source_provider import PostgresSourceProvider
from pipelines.source_database import get_source_engine


SOURCE_SQL = text(
    """
    SELECT
        s.id,
        s.store_code,
        s.store_name,
        s.province_id,
        p.province_code,
        p.province_name,
        s.manager_id,
        e.employee_code AS manager_code,
        e.full_name AS manager_name,
        s.address,
        s.phone,
        s.opened_at,
        s.status,
        s.created_at,
        s.updated_at
    FROM retail_v1.stores AS s
    JOIN retail_v1.provinces AS p
        ON p.id = s.province_id
    LEFT JOIN retail_v1.employees AS e
        ON e.id = s.manager_id
    ORDER BY s.id
    """
)

REQUIRED_COLUMNS = (
    "id",
    "store_code",
    "store_name",
    "status",
)


def prepare_store_rows(
    records: Iterable[Mapping[str, Any]],
    *,
    target: SnapshotTarget,
    run_id: str,
) -> list[dict[str, Any]]:
    return prepare_snapshot_rows(
        records,
        target=target,
        run_id=run_id,
        required_columns=REQUIRED_COLUMNS,
    )


def read_source_rows(
    *,
    target: SnapshotTarget,
    run_id: str,
) -> list[dict[str, Any]]:
    source_info = PostgresSourceProvider().check_connection()

    print("Source provider:", source_info.provider)
    print("Source database:", source_info.source_name)
    print("Source identity:", source_info.identity)
    print(
        "Replica:",
        "yes" if source_info.is_replica else "no",
    )
    print(
        "Read only:",
        "on" if source_info.read_only else "off",
    )

    with get_source_engine().connect() as connection:
        records = (
            connection.execute(SOURCE_SQL)
            .mappings()
            .all()
        )

    return prepare_store_rows(
        records,
        target=target,
        run_id=run_id,
    )


def main() -> None:
    run_id = uuid4().hex
    target = snapshot_target("stores")

    print("BigQuery stores synchronization")
    print("Run ID:", run_id)
    print("Target:", target.table_id)

    rows = read_source_rows(
        target=target,
        run_id=run_id,
    )
    print(f"Source rows: {len(rows):,}")

    sync_snapshot(
        target=target,
        rows=rows,
    )

    print("Stores synchronization OK")


if __name__ == "__main__":
    main()
