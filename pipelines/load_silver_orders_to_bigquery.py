"""Load the curated Silver orders Parquet into BigQuery without date partitions.

This supports BigQuery Sandbox historical-data tests. Sandbox tables still
expire after 60 days; removing date partitioning only prevents old order-date
partitions from disappearing immediately.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import duckdb
from google.api_core.exceptions import NotFound
from google.cloud import bigquery

from pipelines.bigquery_snapshot_loader import SnapshotTarget, snapshot_target


ROOT = Path(__file__).resolve().parents[1]
SILVER_ROOT = (
    ROOT
    / "data_lake"
    / "silver"
    / "facts"
    / "orders"
)
SILVER_GLOB = SILVER_ROOT / "year=*" / "month=*" / "part-*.parquet"
TEMP_ROOT = ROOT / "data_lake" / "temporary" / "bigquery" / "silver_orders"


def sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def timestamp_as_utc_naive(value: datetime) -> datetime:
    """Normalize DuckDB aware and BigQuery naive TIMESTAMP results to UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).replace(tzinfo=None)
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def build_curated_parquet(run_id: str) -> tuple[Path, dict[str, object]]:
    files = sorted(SILVER_ROOT.glob("year=*/month=*/part-*.parquet"))
    if not files:
        raise FileNotFoundError(f"Không tìm thấy Silver Parquet: {SILVER_GLOB}")

    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    output = TEMP_ROOT / f"orders_{run_id}.parquet"
    pattern = str(SILVER_GLOB).replace("\\", "/")
    output_sql = str(output).replace("\\", "/")
    loaded_at = datetime.now(timezone.utc).isoformat()

    select_sql = f"""
        SELECT
            CAST(id AS BIGINT) AS id,
            order_code,
            CAST(customer_id AS BIGINT) AS customer_id,
            CAST(store_id AS BIGINT) AS location_id,
            CAST(employee_id AS BIGINT) AS employee_id,
            CAST(NULL AS VARCHAR) AS employee_code,
            CAST(NULL AS VARCHAR) AS employee_name,
            CAST(order_state_id AS BIGINT) AS order_state_id,
            state_code AS state,
            state_name,
            CAST(is_revenue_eligible AS BOOLEAN) AS is_revenue_eligible,
            CAST(payment_method_id AS BIGINT) AS payment_method_id,
            payment_method_code,
            payment_method_name,
            CAST(customer_source_id AS BIGINT) AS customer_source_id,
            customer_source_code,
            customer_source_name,
            CAST(order_date AS TIMESTAMPTZ) AS date_order,
            CAST(order_year AS BIGINT) AS order_year,
            CAST(order_quarter AS BIGINT) AS order_quarter,
            CAST(order_month AS BIGINT) AS order_month,
            CAST(order_day AS BIGINT) AS order_day,
            CAST(subtotal AS DECIMAL(18, 2)) AS subtotal,
            CAST(discount_amount AS DECIMAL(18, 2)) AS discount_amount,
            CAST(tax_amount AS DECIMAL(18, 2)) AS tax_amount,
            CAST(shipping_amount AS DECIMAL(18, 2)) AS shipping_amount,
            CAST(amount_total AS DECIMAL(18, 2)) AS amount_total,
            CAST(created_at AS TIMESTAMPTZ) AS created_at,
            CAST(updated_at AS TIMESTAMPTZ) AS updated_at,
            CAST({sql_string(loaded_at)} AS TIMESTAMPTZ) AS etl_loaded_at,
            CAST({sql_string(run_id)} AS VARCHAR) AS etl_run_id
        FROM read_parquet({sql_string(pattern)}, hive_partitioning = true,
                          union_by_name = true)
    """

    connection = duckdb.connect()
    try:
        stats_row = connection.execute(
            f"""SELECT COUNT(*), COUNT(DISTINCT id), MIN(date_order),
                       MAX(date_order), COALESCE(SUM(amount_total), 0),
                       COALESCE(SUM(amount_total) FILTER
                           (WHERE is_revenue_eligible), 0)
                FROM ({select_sql}) silver_orders"""
        ).fetchone()
        if not stats_row or int(stats_row[0]) == 0:
            raise RuntimeError("Silver orders không có dòng nào")
        if int(stats_row[0]) != int(stats_row[1]):
            raise RuntimeError("ID trùng trong Silver orders")

        connection.execute(
            f"COPY ({select_sql}) TO {sql_string(output_sql)} "
            "(FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 100000)"
        )
    finally:
        connection.close()

    return output, {
        "row_count": int(stats_row[0]),
        "distinct_ids": int(stats_row[1]),
        "min_date": stats_row[2],
        "max_date": stats_row[3],
        "amount_total": Decimal(str(stats_row[4])),
        "eligible_revenue": Decimal(str(stats_row[5])),
    }


def prepare_unpartitioned_table(
    client: bigquery.Client,
    target: SnapshotTarget,
    *,
    replace_table: bool,
) -> None:
    try:
        table = client.get_table(target.table_id)
    except NotFound:
        table = None

    if table is not None:
        if table.time_partitioning is not None and not replace_table:
            raise RuntimeError(
                f"{target.table_id} đang partition theo "
                f"{table.time_partitioning.field}. Chạy lại với "
                "--replace-table để xóa và tạo lại riêng bảng orders."
            )
        if table.time_partitioning is None:
            return
        client.delete_table(target.table_id)
        print("[OK] Đã xóa bảng orders có partition cũ")

    replacement = bigquery.Table(target.table_id, schema=list(target.schema))
    replacement.description = (
        "Một dòng tương ứng một đơn hàng đã chuẩn hóa cho Agent. "
        "Bảng snapshot không partition để thử lịch sử trên Sandbox."
    )
    replacement.clustering_fields = list(target.clustering_fields)
    client.create_table(replacement)
    print("[OK] Đã tạo bảng orders không partition")


def load_and_validate(
    client: bigquery.Client,
    target: SnapshotTarget,
    parquet_path: Path,
    expected: dict[str, object],
) -> None:
    table = client.get_table(target.table_id)
    if table.time_partitioning is not None:
        raise RuntimeError("Bảng orders đích vẫn đang partition")

    config = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.PARQUET,
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
    )
    with parquet_path.open("rb") as file_obj:
        client.load_table_from_file(
            file_obj,
            target.table_id,
            location=target.location,
            job_config=config,
            rewind=True,
        ).result()

    table = client.get_table(target.table_id)
    if table.num_rows != expected["row_count"]:
        raise RuntimeError(
            f"Số dòng BigQuery không khớp: {table.num_rows} "
            f"!= {expected['row_count']}"
        )

    sql = f"""
        SELECT COUNT(DISTINCT id) AS distinct_ids,
               MIN(date_order) AS min_date,
               MAX(date_order) AS max_date,
               SUM(amount_total) AS amount_total,
               SUM(IF(is_revenue_eligible, amount_total, 0)) AS eligible_revenue
        FROM `{target.table_id}`
    """
    row = next(iter(client.query(sql, location=target.location).result()))
    actual = {
        "distinct_ids": int(row.distinct_ids),
        "min_date": row.min_date,
        "max_date": row.max_date,
        "amount_total": Decimal(str(row.amount_total)),
        "eligible_revenue": Decimal(str(row.eligible_revenue)),
    }
    for key in actual:
        expected_value = expected[key]
        actual_value = actual[key]
        if key.endswith("_date"):
            expected_value = timestamp_as_utc_naive(expected_value)
            actual_value = timestamp_as_utc_naive(actual_value)
        if actual_value != expected_value:
            raise RuntimeError(
                f"Đối chiếu BigQuery sai ở {key}: "
                f"expected={expected_value!r}, actual={actual_value!r}"
            )
    print(f"[OK] BigQuery rows: {table.num_rows:,}")
    print(f"[OK] Distinct IDs: {actual['distinct_ids']:,}")
    print(f"[OK] Date range: {actual['min_date']} -> {actual['max_date']}")
    print(f"[OK] Eligible revenue: {actual['eligible_revenue']:,.2f}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Nạp Silver orders Parquet vào BigQuery không partition"
    )
    parser.add_argument(
        "--replace-table",
        action="store_true",
        help="Xóa và tạo lại riêng bảng orders nếu bảng đang partition",
    )
    args = parser.parse_args()

    run_id = uuid4().hex
    target = snapshot_target("orders")
    client = bigquery.Client(project=target.project_id, location=target.location)
    parquet_path: Path | None = None
    print("Silver orders -> BigQuery")
    print("Source:", SILVER_GLOB)
    print("Target:", target.table_id)
    print("Run ID:", run_id)

    try:
        parquet_path, expected = build_curated_parquet(run_id)
        print(f"Silver rows: {expected['row_count']:,}")
        print(f"Temporary Parquet: {parquet_path.stat().st_size:,} bytes")
        prepare_unpartitioned_table(
            client,
            target,
            replace_table=args.replace_table,
        )
        load_and_validate(client, target, parquet_path, expected)
        print("Silver orders load OK")
    finally:
        if parquet_path is not None and parquet_path.exists():
            parquet_path.unlink()
            print("[OK] Đã xóa Parquet tạm")


if __name__ == "__main__":
    main()
