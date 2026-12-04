"""Load Silver sales_items Parquet into an unpartitioned BigQuery snapshot."""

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
from pipelines.load_silver_orders_to_bigquery import timestamp_as_utc_naive


ROOT = Path(__file__).resolve().parents[1]
SILVER_ROOT = ROOT / "data_lake" / "silver" / "facts" / "sales_items"
ORDERS_ROOT = ROOT / "data_lake" / "silver" / "facts" / "orders"
TEMP_ROOT = ROOT / "data_lake" / "temporary" / "bigquery" / "silver_sales_items"


def sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def build_curated_parquet(run_id: str) -> tuple[Path, dict[str, object]]:
    item_files = sorted(SILVER_ROOT.glob("year=*/month=*/part-*.parquet"))
    order_files = sorted(ORDERS_ROOT.glob("year=*/month=*/part-*.parquet"))
    if not item_files:
        raise FileNotFoundError(f"Không tìm thấy Silver sales_items: {SILVER_ROOT}")
    if not order_files:
        raise FileNotFoundError(f"Không tìm thấy Silver orders: {ORDERS_ROOT}")

    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    output = TEMP_ROOT / f"sales_items_{run_id}.parquet"
    items_pattern = str(SILVER_ROOT / "year=*" / "month=*" / "part-*.parquet").replace("\\", "/")
    orders_pattern = str(ORDERS_ROOT / "year=*" / "month=*" / "part-*.parquet").replace("\\", "/")
    output_sql = str(output).replace("\\", "/")
    loaded_at = datetime.now(timezone.utc).isoformat()

    select_sql = f"""
        SELECT
            CAST(si.id AS BIGINT) AS id,
            CAST(si.order_id AS BIGINT) AS order_id,
            CAST(si.product_id AS BIGINT) AS product_id,
            CAST(si.customer_id AS BIGINT) AS customer_id,
            CAST(si.store_id AS BIGINT) AS location_id,
            CAST(si.employee_id AS BIGINT) AS employee_id,
            CAST(NULL AS VARCHAR) AS employee_code,
            CAST(NULL AS VARCHAR) AS employee_name,
            CAST(si.quantity AS DECIMAL(18, 3)) AS qty,
            CAST(si.price_unit AS DECIMAL(18, 2)) AS price_unit,
            CAST(si.discount_amount AS DECIMAL(18, 2)) AS discount_amount,
            CAST(si.tax_amount AS DECIMAL(18, 2)) AS tax_amount,
            CAST(si.line_total AS DECIMAL(18, 2)) AS line_amount,
            CAST(si.order_date AS TIMESTAMPTZ) AS date_order,
            CAST(si.order_year AS BIGINT) AS order_year,
            CAST(si.order_quarter AS BIGINT) AS order_quarter,
            CAST(si.order_month AS BIGINT) AS order_month,
            CAST(EXTRACT(DAY FROM si.order_date) AS BIGINT) AS order_day,
            si.state_code AS order_state,
            si.state_name,
            CAST(si.is_revenue_eligible AS BOOLEAN) AS is_revenue_eligible,
            si.payment_method_code,
            o.payment_method_name,
            si.customer_source_code,
            o.customer_source_name,
            CAST(si.item_created_at AS TIMESTAMPTZ) AS item_created_at,
            CAST({sql_string(loaded_at)} AS TIMESTAMPTZ) AS etl_loaded_at,
            CAST({sql_string(run_id)} AS VARCHAR) AS etl_run_id
        FROM read_parquet({sql_string(items_pattern)}, hive_partitioning = true,
                          union_by_name = true) si
        JOIN read_parquet({sql_string(orders_pattern)}, hive_partitioning = true,
                          union_by_name = true) o
          ON o.id = si.order_id
    """

    connection = duckdb.connect()
    try:
        stats = connection.execute(
            f"""SELECT COUNT(*), COUNT(DISTINCT id), MIN(date_order),
                       MAX(date_order), COALESCE(SUM(qty), 0),
                       COALESCE(SUM(line_amount), 0),
                       COALESCE(SUM(line_amount) FILTER
                           (WHERE is_revenue_eligible), 0)
                FROM ({select_sql}) curated_items"""
        ).fetchone()
        if not stats or int(stats[0]) == 0:
            raise RuntimeError("Silver sales_items không có dòng nào")
        if int(stats[0]) != int(stats[1]):
            raise RuntimeError("ID trùng trong Silver sales_items")
        connection.execute(
            f"COPY ({select_sql}) TO {sql_string(output_sql)} "
            "(FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 100000)"
        )
    finally:
        connection.close()

    return output, {
        "row_count": int(stats[0]),
        "distinct_ids": int(stats[1]),
        "min_date": stats[2],
        "max_date": stats[3],
        "total_qty": Decimal(str(stats[4])),
        "line_amount": Decimal(str(stats[5])),
        "eligible_revenue": Decimal(str(stats[6])),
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
                "--replace-table để xóa và tạo lại riêng sales_items."
            )
        if table.time_partitioning is None:
            return
        client.delete_table(target.table_id)
        print("[OK] Đã xóa bảng sales_items có partition cũ")

    replacement = bigquery.Table(target.table_id, schema=list(target.schema))
    replacement.description = (
        "Một dòng sản phẩm thuộc đơn hàng đã chuẩn hóa cho Agent. "
        "Bảng snapshot không partition để thử lịch sử trên Sandbox."
    )
    replacement.clustering_fields = list(target.clustering_fields)
    client.create_table(replacement)
    print("[OK] Đã tạo bảng sales_items không partition")


def load_and_validate(
    client: bigquery.Client,
    target: SnapshotTarget,
    parquet_path: Path,
    expected: dict[str, object],
) -> None:
    table = client.get_table(target.table_id)
    if table.time_partitioning is not None:
        raise RuntimeError("Bảng sales_items đích vẫn đang partition")

    job_config = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.PARQUET,
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
    )
    with parquet_path.open("rb") as file_obj:
        client.load_table_from_file(
            file_obj,
            target.table_id,
            location=target.location,
            job_config=job_config,
            rewind=True,
        ).result()

    table = client.get_table(target.table_id)
    if table.num_rows != expected["row_count"]:
        raise RuntimeError(
            f"Số dòng BigQuery không khớp: {table.num_rows} "
            f"!= {expected['row_count']}"
        )
    query = f"""
        SELECT COUNT(DISTINCT id) AS distinct_ids,
               MIN(date_order) AS min_date,
               MAX(date_order) AS max_date,
               SUM(qty) AS total_qty,
               SUM(line_amount) AS line_amount,
               SUM(IF(is_revenue_eligible, line_amount, 0)) AS eligible_revenue
        FROM `{target.table_id}`
    """
    row = next(iter(client.query(query, location=target.location).result()))
    actual = {
        "distinct_ids": int(row.distinct_ids),
        "min_date": row.min_date,
        "max_date": row.max_date,
        "total_qty": Decimal(str(row.total_qty)),
        "line_amount": Decimal(str(row.line_amount)),
        "eligible_revenue": Decimal(str(row.eligible_revenue)),
    }
    for key, value in actual.items():
        expected_value = expected[key]
        if key.endswith("_date"):
            value = timestamp_as_utc_naive(value)
            expected_value = timestamp_as_utc_naive(expected_value)
        if value != expected_value:
            raise RuntimeError(
                f"Đối chiếu BigQuery sai ở {key}: "
                f"expected={expected_value!r}, actual={value!r}"
            )
    print(f"[OK] BigQuery rows: {table.num_rows:,}")
    print(f"[OK] Distinct IDs: {actual['distinct_ids']:,}")
    print(f"[OK] Total quantity: {actual['total_qty']:,.2f}")
    print(f"[OK] Line amount: {actual['line_amount']:,.2f}")
    print(f"[OK] Eligible revenue: {actual['eligible_revenue']:,.2f}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Nạp Silver sales_items Parquet vào BigQuery không partition"
    )
    parser.add_argument(
        "--replace-table",
        action="store_true",
        help="Xóa và tạo lại riêng sales_items nếu bảng đang partition",
    )
    args = parser.parse_args()
    target = snapshot_target("sales_items")
    run_id = uuid4().hex
    client = bigquery.Client(project=target.project_id, location=target.location)
    parquet_path: Path | None = None

    print("Silver sales_items -> BigQuery")
    print("Source:", SILVER_ROOT)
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
        print("Silver sales_items load OK")
    finally:
        if parquet_path is not None and parquet_path.exists():
            parquet_path.unlink()
            print("[OK] Đã xóa Parquet tạm")


if __name__ == "__main__":
    main()
