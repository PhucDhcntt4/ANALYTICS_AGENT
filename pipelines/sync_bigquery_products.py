"""Đồng bộ dimension products từ PostgreSQL Replica lên BigQuery."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal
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
        p.id,
        p.sku,
        p.product_name,
        p.category_id,
        c.category_code,
        COALESCE(
            c.category_name,
            'Chưa phân loại'
        ) AS category_name,
        p.brand_id,
        b.brand_code,
        b.brand_name,
        p.supplier_id,
        s.supplier_code,
        s.supplier_name,
        p.barcode,
        p.cost_price,
        p.sale_price,
        p.sale_price - p.cost_price
            AS current_unit_margin,
        p.status,
        p.created_at,
        p.updated_at
    FROM retail_v1.products AS p
    LEFT JOIN retail_v1.categories AS c
        ON c.id = p.category_id
    LEFT JOIN retail_v1.brands AS b
        ON b.id = p.brand_id
    LEFT JOIN retail_v1.suppliers AS s
        ON s.id = p.supplier_id
    ORDER BY p.id
    """
)

REQUIRED_COLUMNS = (
    "id",
    "sku",
    "product_name",
    "status",
)


def prepare_product_rows(
    records: Iterable[Mapping[str, Any]],
    *,
    target: SnapshotTarget,
    run_id: str,
) -> list[dict[str, Any]]:
    rows = prepare_snapshot_rows(
        records,
        target=target,
        run_id=run_id,
        required_columns=REQUIRED_COLUMNS,
    )

    for row in rows:
        cost_price = row["cost_price"]
        sale_price = row["sale_price"]
        margin = row["current_unit_margin"]
        if (
            cost_price is not None
            and sale_price is not None
            and margin is not None
            and Decimal(str(margin))
            != Decimal(str(sale_price))
            - Decimal(str(cost_price))
        ):
            raise RuntimeError(
                "current_unit_margin không khớp: "
                f"product_id={row['id']}"
            )

    return rows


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

    return prepare_product_rows(
        records,
        target=target,
        run_id=run_id,
    )


def main() -> None:
    run_id = uuid4().hex
    target = snapshot_target("products")

    print("BigQuery products synchronization")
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

    print("Products synchronization OK")


if __name__ == "__main__":
    main()
