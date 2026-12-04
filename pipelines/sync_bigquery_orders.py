"""Backfill or refresh curated orders from PostgreSQL Replica to BigQuery."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq
from google.cloud import bigquery
from sqlalchemy import text

from pipelines.bigquery_snapshot_loader import (
    SnapshotTarget,
    snapshot_target,
)
from pipelines.postgres_source_provider import PostgresSourceProvider
from pipelines.source_database import get_source_engine


ROOT = Path(__file__).resolve().parents[1]
TEMPORARY_ROOT = (
    ROOT
    / "data_lake"
    / "temporary"
    / "bigquery"
    / "retail_analytics"
    / "orders"
)

DEFAULT_BATCH_SIZE = 50_000


ORDER_ARROW_SCHEMA = pa.schema(
    [
        pa.field("id", pa.int64(), nullable=False),
        pa.field("order_code", pa.string(), nullable=False),
        pa.field("customer_id", pa.int64(), nullable=True),
        pa.field("location_id", pa.int64(), nullable=False),
        pa.field("employee_id", pa.int64(), nullable=True),
        pa.field("employee_code", pa.string(), nullable=True),
        pa.field("employee_name", pa.string(), nullable=True),
        pa.field("order_state_id", pa.int64(), nullable=False),
        pa.field("state", pa.string(), nullable=False),
        pa.field("state_name", pa.string(), nullable=False),
        pa.field("is_revenue_eligible", pa.bool_(), nullable=False),
        pa.field("payment_method_id", pa.int64(), nullable=True),
        pa.field("payment_method_code", pa.string(), nullable=True),
        pa.field("payment_method_name", pa.string(), nullable=True),
        pa.field("customer_source_id", pa.int64(), nullable=True),
        pa.field("customer_source_code", pa.string(), nullable=True),
        pa.field("customer_source_name", pa.string(), nullable=True),
        pa.field(
            "date_order",
            pa.timestamp("us", tz="UTC"),
            nullable=False,
        ),
        pa.field("order_year", pa.int64(), nullable=False),
        pa.field("order_quarter", pa.int64(), nullable=False),
        pa.field("order_month", pa.int64(), nullable=False),
        pa.field("order_day", pa.int64(), nullable=False),
        pa.field("subtotal", pa.decimal128(18, 2), nullable=False),
        pa.field("discount_amount", pa.decimal128(18, 2), nullable=False),
        pa.field("tax_amount", pa.decimal128(18, 2), nullable=False),
        pa.field("shipping_amount", pa.decimal128(18, 2), nullable=False),
        pa.field("amount_total", pa.decimal128(18, 2), nullable=False),
        pa.field(
            "created_at",
            pa.timestamp("us", tz="UTC"),
            nullable=True,
        ),
        pa.field(
            "updated_at",
            pa.timestamp("us", tz="UTC"),
            nullable=True,
        ),
        pa.field(
            "etl_loaded_at",
            pa.timestamp("us", tz="UTC"),
            nullable=False,
        ),
        pa.field("etl_run_id", pa.string(), nullable=False),
    ]
)


SOURCE_SELECT = """
    SELECT
        o.id,
        o.order_code,
        o.customer_id,
        o.store_id AS location_id,
        o.employee_id,
        e.employee_code,
        e.full_name AS employee_name,
        o.order_state_id,
        os.state_code AS state,
        os.state_name,
        os.is_revenue_eligible,
        o.payment_method_id,
        pm.method_code AS payment_method_code,
        pm.method_name AS payment_method_name,
        c.customer_source_id,
        cs.source_code AS customer_source_code,
        cs.source_name AS customer_source_name,
        o.order_date AS date_order,
        EXTRACT(YEAR FROM o.order_date)::BIGINT AS order_year,
        EXTRACT(QUARTER FROM o.order_date)::BIGINT AS order_quarter,
        EXTRACT(MONTH FROM o.order_date)::BIGINT AS order_month,
        EXTRACT(DAY FROM o.order_date)::BIGINT AS order_day,
        o.subtotal,
        o.discount_amount,
        o.tax_amount,
        o.shipping_amount,
        o.amount_total,
        o.created_at,
        o.updated_at
    FROM retail_v1.orders AS o
    JOIN retail_v1.order_states AS os
        ON os.id = o.order_state_id
    LEFT JOIN retail_v1.payment_methods AS pm
        ON pm.id = o.payment_method_id
    LEFT JOIN retail_v1.customers AS c
        ON c.id = o.customer_id
    LEFT JOIN retail_v1.customer_sources AS cs
        ON cs.id = c.customer_source_id
    LEFT JOIN retail_v1.employees AS e
        ON e.id = o.employee_id
"""


@dataclass(frozen=True)
class OrderStatistics:
    row_count: int
    min_id: int
    max_id: int
    min_date: datetime
    max_date: datetime
    amount_total: Decimal
    eligible_revenue: Decimal


def source_query(filtered: bool) -> Any:
    date_filter = ""
    if filtered:
        date_filter = """
          AND o.order_date >= :start_date
          AND o.order_date < :end_date
        """
    return text(
        SOURCE_SELECT
        + " WHERE o.id > :after_id"
        + date_filter
        + " ORDER BY o.id LIMIT :batch_size"
    )


def validate_target_schema(target: SnapshotTarget) -> None:
    arrow_columns = ORDER_ARROW_SCHEMA.names
    target_columns = list(target.columns)
    if arrow_columns != target_columns:
        raise RuntimeError(
            "Schema orders không khớp giữa Parquet và BigQuery:\n"
            f"Parquet={arrow_columns}\n"
            f"BigQuery={target_columns}"
        )


def normalize_timestamp(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise RuntimeError(
            "Timestamp orders phải có timezone"
        )
    return value.astimezone(timezone.utc)


def prepare_order_row(
    record: dict[str, Any],
    *,
    run_id: str,
    loaded_at: datetime,
) -> dict[str, Any]:
    row = dict(record)
    row["etl_loaded_at"] = loaded_at
    row["etl_run_id"] = run_id

    required = (
        "id",
        "order_code",
        "location_id",
        "order_state_id",
        "state",
        "state_name",
        "is_revenue_eligible",
        "date_order",
        "order_year",
        "order_quarter",
        "order_month",
        "order_day",
        "subtotal",
        "discount_amount",
        "tax_amount",
        "shipping_amount",
        "amount_total",
        "etl_loaded_at",
        "etl_run_id",
    )
    invalid = [
        column
        for column in required
        if row.get(column) is None
        or (
            isinstance(row.get(column), str)
            and not str(row[column]).strip()
        )
    ]
    if invalid:
        raise RuntimeError(
            f"Order id={row.get('id')} thiếu cột bắt buộc: {invalid}"
        )

    row["date_order"] = normalize_timestamp(row["date_order"])
    if row.get("created_at") is not None:
        row["created_at"] = normalize_timestamp(row["created_at"])
    if row.get("updated_at") is not None:
        row["updated_at"] = normalize_timestamp(row["updated_at"])

    if not 1 <= int(row["order_month"]) <= 12:
        raise RuntimeError(
            f"Order month không hợp lệ: id={row['id']}"
        )
    if not 1 <= int(row["order_quarter"]) <= 4:
        raise RuntimeError(
            f"Order quarter không hợp lệ: id={row['id']}"
        )

    for column in (
        "subtotal",
        "discount_amount",
        "tax_amount",
        "shipping_amount",
        "amount_total",
    ):
        if Decimal(row[column]) < 0:
            raise RuntimeError(
                f"{column} âm: order_id={row['id']}"
            )

    missing = set(ORDER_ARROW_SCHEMA.names) - set(row)
    if missing:
        raise RuntimeError(
            f"Order id={row['id']} thiếu schema: {sorted(missing)}"
        )

    return {
        column: row[column]
        for column in ORDER_ARROW_SCHEMA.names
    }


def build_orders_parquet(
    *,
    run_id: str,
    start_date: datetime | None,
    end_date: datetime | None,
    batch_size: int,
) -> tuple[Path, OrderStatistics]:
    if batch_size < 5_000 or batch_size > 200_000:
        raise ValueError(
            "batch_size phải nằm trong 5000..200000"
        )
    if (start_date is None) != (end_date is None):
        raise ValueError(
            "start_date và end_date phải cùng có hoặc cùng rỗng"
        )
    if start_date is not None:
        start_date = normalize_timestamp(start_date)
        if end_date is None:
            raise ValueError("end_date không được rỗng")
        end_date = normalize_timestamp(end_date)
        if start_date >= end_date:
            raise ValueError("Khoảng thời gian không hợp lệ")

    TEMPORARY_ROOT.mkdir(parents=True, exist_ok=True)
    scope = (
        "full"
        if start_date is None
        else start_date.strftime("%Y%m%d")
    )
    output_path = (
        TEMPORARY_ROOT
        / f"orders_{scope}_{run_id}.parquet"
    )
    if output_path.exists():
        output_path.unlink()

    loaded_at = datetime.now(timezone.utc)
    row_count = 0
    previous_id: int | None = None
    min_id: int | None = None
    max_id: int | None = None
    min_order_date: datetime | None = None
    max_order_date: datetime | None = None
    amount_total = Decimal("0.00")
    eligible_revenue = Decimal("0.00")
    writer: pq.ParquetWriter | None = None

    parameters: dict[str, datetime] = {}
    if start_date is not None and end_date is not None:
        parameters = {
            "start_date": start_date,
            "end_date": end_date,
        }

    try:
        writer = pq.ParquetWriter(
            output_path,
            ORDER_ARROW_SCHEMA,
            compression="zstd",
            use_dictionary=True,
            write_statistics=True,
        )

        with get_source_engine().connect() as connection:
            while True:
                batch_parameters: dict[str, Any] = {
                    **parameters,
                    "after_id": previous_id or 0,
                    "batch_size": batch_size,
                }
                records = connection.execute(
                    source_query(start_date is not None),
                    batch_parameters,
                ).mappings().all()
                if not records:
                    break

                rows: list[dict[str, Any]] = []
                for record in records:
                    row = prepare_order_row(
                        dict(record),
                        run_id=run_id,
                        loaded_at=loaded_at,
                    )
                    identifier = int(row["id"])
                    if (
                        previous_id is not None
                        and identifier <= previous_id
                    ):
                        raise RuntimeError(
                            "Order ID bị trùng hoặc không tăng: "
                            f"previous={previous_id}, current={identifier}"
                        )
                    previous_id = identifier
                    min_id = identifier if min_id is None else min_id
                    max_id = identifier

                    order_date = row["date_order"]
                    min_order_date = (
                        order_date
                        if min_order_date is None
                        else min(min_order_date, order_date)
                    )
                    max_order_date = (
                        order_date
                        if max_order_date is None
                        else max(max_order_date, order_date)
                    )
                    value = Decimal(row["amount_total"])
                    amount_total += value
                    if bool(row["is_revenue_eligible"]):
                        eligible_revenue += value
                    rows.append(row)

                table = pa.Table.from_pylist(
                    rows,
                    schema=ORDER_ARROW_SCHEMA,
                )
                writer.write_table(
                    table,
                    row_group_size=batch_size,
                )
                row_count += table.num_rows
                print(f"[BATCH] {row_count:,} orders")

        writer.close()
        writer = None

        if row_count == 0:
            raise RuntimeError(
                "PostgreSQL không trả về đơn hàng nào"
            )
        if (
            min_id is None
            or max_id is None
            or min_order_date is None
            or max_order_date is None
        ):
            raise RuntimeError(
                "Không tính được thống kê orders"
            )

        parquet_file = pq.ParquetFile(output_path)
        try:
            parquet_rows = parquet_file.metadata.num_rows
            parquet_columns = parquet_file.schema_arrow.names
        finally:
            parquet_file.close()
        if parquet_rows != row_count:
            raise RuntimeError(
                "Parquet orders row count không khớp"
            )
        if parquet_columns != ORDER_ARROW_SCHEMA.names:
            raise RuntimeError(
                "Parquet orders schema không khớp"
            )

        return output_path, OrderStatistics(
            row_count=row_count,
            min_id=min_id,
            max_id=max_id,
            min_date=min_order_date,
            max_date=max_order_date,
            amount_total=amount_total,
            eligible_revenue=eligible_revenue,
        )
    except Exception:
        if writer is not None:
            writer.close()
            writer = None
        if output_path.exists():
            output_path.unlink()
        raise
    finally:
        if writer is not None:
            writer.close()


def load_orders(
    *,
    target: SnapshotTarget,
    parquet_path: Path,
    statistics: OrderStatistics,
    partition_date: date | None,
) -> None:
    client = bigquery.Client(
        project=target.project_id,
        location=target.location,
    )
    client.get_table(target.table_id)

    destination = target.table_id
    if partition_date is not None:
        destination += "$" + partition_date.strftime("%Y%m%d")

    job_config = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.PARQUET,
        write_disposition=(
            bigquery.WriteDisposition.WRITE_TRUNCATE
        ),
    )
    with parquet_path.open("rb") as source_file:
        client.load_table_from_file(
            source_file,
            destination,
            location=target.location,
            job_config=job_config,
            rewind=True,
        ).result()

    table = client.get_table(target.table_id)
    actual_partition = (
        table.time_partitioning.field
        if table.time_partitioning
        else None
    )
    if actual_partition != "date_order":
        raise RuntimeError(
            "Partition orders không còn là date_order"
        )
    if tuple(table.clustering_fields or ()) != target.clustering_fields:
        raise RuntimeError(
            "Clustering orders bị thay đổi"
        )

    validate_bigquery_orders(
        client=client,
        target=target,
        statistics=statistics,
        partition_date=partition_date,
    )


def validate_bigquery_orders(
    *,
    client: bigquery.Client,
    target: SnapshotTarget,
    statistics: OrderStatistics,
    partition_date: date | None,
) -> None:
    where_clause = ""
    job_config: bigquery.QueryJobConfig | None = None
    if partition_date is not None:
        where_clause = "WHERE _PARTITIONDATE = @partition_date"
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter(
                    "partition_date",
                    "DATE",
                    partition_date,
                )
            ]
        )

    sql = f"""
    SELECT
        COUNT(*) AS row_count,
        COUNT(DISTINCT id) AS distinct_ids,
        MIN(id) AS min_id,
        MAX(id) AS max_id,
        MIN(date_order) AS min_date,
        MAX(date_order) AS max_date,
        COALESCE(SUM(amount_total), 0) AS amount_total,
        COALESCE(
            SUM(IF(is_revenue_eligible, amount_total, 0)),
            0
        ) AS eligible_revenue,
        COUNTIF(
            id IS NULL
            OR order_code IS NULL
            OR location_id IS NULL
            OR state IS NULL
            OR state_name IS NULL
            OR is_revenue_eligible IS NULL
            OR date_order IS NULL
            OR amount_total IS NULL
        ) AS invalid_rows
    FROM `{target.table_id}`
    {where_clause}
    """
    row = next(
        iter(
            client.query(
                sql,
                location=target.location,
                job_config=job_config,
            ).result()
        )
    )

    actual = {
        "row_count": int(row.row_count),
        "distinct_ids": int(row.distinct_ids),
        "min_id": int(row.min_id),
        "max_id": int(row.max_id),
        "min_date": normalize_timestamp(row.min_date),
        "max_date": normalize_timestamp(row.max_date),
        "amount_total": Decimal(row.amount_total),
        "eligible_revenue": Decimal(row.eligible_revenue),
        "invalid_rows": int(row.invalid_rows),
    }
    expected = {
        "row_count": statistics.row_count,
        "distinct_ids": statistics.row_count,
        "min_id": statistics.min_id,
        "max_id": statistics.max_id,
        "min_date": statistics.min_date,
        "max_date": statistics.max_date,
        "amount_total": statistics.amount_total,
        "eligible_revenue": statistics.eligible_revenue,
        "invalid_rows": 0,
    }
    if actual != expected:
        raise RuntimeError(
            "BigQuery orders validation thất bại:\n"
            f"expected={expected}\nactual={actual}"
        )

    print(f"[OK] BigQuery: {actual['row_count']:,} rows")
    print("[OK] Duplicate IDs: 0")
    print("[OK] Invalid rows: 0")
    print(
        "[OK] Eligible revenue: "
        f"{actual['eligible_revenue']:,.2f}"
    )


def latest_source_utc_date() -> date:
    query = text(
        """
        SELECT MAX(
            (order_date AT TIME ZONE 'UTC')::DATE
        ) AS latest_date
        FROM retail_v1.orders
        """
    )
    with get_source_engine().connect() as connection:
        latest = connection.execute(query).scalar_one()
    if not isinstance(latest, date):
        raise RuntimeError(
            "Không xác định được ngày mới nhất của orders"
        )
    return latest


def utc_day_range(value: date) -> tuple[datetime, datetime]:
    start = datetime.combine(
        value,
        time.min,
        tzinfo=timezone.utc,
    )
    return start, start + timedelta(days=1)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync curated orders to BigQuery"
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--full",
        action="store_true",
        help="Backfill toàn bộ orders",
    )
    mode.add_argument(
        "--days-back",
        type=int,
        help="Refresh N partition UTC gần nhất",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
    )
    return parser.parse_args()


def print_source() -> None:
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


def sync_one_scope(
    *,
    target: SnapshotTarget,
    run_id: str,
    start_date: datetime | None,
    end_date: datetime | None,
    partition_date: date | None,
    batch_size: int,
) -> None:
    parquet_path, statistics = build_orders_parquet(
        run_id=run_id,
        start_date=start_date,
        end_date=end_date,
        batch_size=batch_size,
    )
    try:
        print(f"[OK] Parquet: {statistics.row_count:,} rows")
        print(f"Parquet size: {parquet_path.stat().st_size:,} bytes")
        load_orders(
            target=target,
            parquet_path=parquet_path,
            statistics=statistics,
            partition_date=partition_date,
        )
    finally:
        if parquet_path.exists():
            parquet_path.unlink()
            print(f"[OK] Removed temporary Parquet: {parquet_path}")


def main() -> None:
    args = parse_args()
    if args.days_back is not None and args.days_back < 1:
        raise ValueError("--days-back phải >= 1")

    target = snapshot_target("orders")
    validate_target_schema(target)
    print_source()
    print("Target:", target.table_id)

    if args.full:
        run_id = uuid4().hex
        print("Mode: full backfill")
        print("Run ID:", run_id)
        sync_one_scope(
            target=target,
            run_id=run_id,
            start_date=None,
            end_date=None,
            partition_date=None,
            batch_size=args.batch_size,
        )
    else:
        latest = latest_source_utc_date()
        days = [
            latest - timedelta(days=offset)
            for offset in reversed(range(args.days_back))
        ]
        print("Mode: incremental UTC partitions")
        print("Partitions: " + ", ".join(day.isoformat() for day in days))
        for day in days:
            start_date, end_date = utc_day_range(day)
            run_id = uuid4().hex
            print(f"\nRefreshing {day.isoformat()} | run={run_id}")
            sync_one_scope(
                target=target,
                run_id=run_id,
                start_date=start_date,
                end_date=end_date,
                partition_date=day,
                batch_size=args.batch_size,
            )

    print("Orders synchronization OK")


if __name__ == "__main__":
    main()
