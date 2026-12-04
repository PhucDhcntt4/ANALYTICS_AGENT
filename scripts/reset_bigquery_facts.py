"""Reset and reload BigQuery fact tables from consolidated local Parquet files."""

from __future__ import annotations

import argparse
from pathlib import Path

import pyarrow.parquet as pq
from google.api_core.exceptions import NotFound
from google.cloud import bigquery


PROJECT_ID = "analytics-ai-platform-515102"
DATASET_ID = "retail_db"
LOCATION = "asia-southeast1"

ROOT = Path(__file__).resolve().parents[1]
ORDERS_PARQUET = ROOT / "data_lake" / "temporary" / "bigquery" / "orders.parquet"
ORDER_ITEMS_PARQUET = (
    ROOT / "data_lake" / "temporary" / "bigquery" / "order_items.parquet"
)

EXPECTED_ROWS = {
    "orders": 5_000_000,
    "order_items": 15_000_000,
}

FACT_TABLES_TO_REMOVE = (
    "order_items",
    "orders",
    "orders_full_test",
    "orders_partitioned_backup",
)

REQUIRED_DIMENSIONS = (
    "customers",
    "stores",
    "employees",
    "order_states",
    "payment_methods",
    "products",
)


def table_id(name: str) -> str:
    return f"{PROJECT_ID}.{DATASET_ID}.{name}"


def parquet_rows(path: Path) -> int:
    if not path.is_file():
        raise FileNotFoundError(f"Không tìm thấy Parquet: {path}")
    return pq.read_metadata(path).num_rows


def require_dimensions(client: bigquery.Client) -> None:
    for name in REQUIRED_DIMENSIONS:
        table = client.get_table(table_id(name))
        if table.num_rows == 0:
            raise RuntimeError(f"Dimension {name} đang rỗng")


def print_remote_state(client: bigquery.Client) -> None:
    print("Current BigQuery state:")
    for name in FACT_TABLES_TO_REMOVE:
        try:
            table = client.get_table(table_id(name))
        except NotFound:
            print(f"  - {name}: missing")
            continue
        print(
            f"  - {name}: {table.num_rows:,} rows, "
            f"partitioned={table.time_partitioning is not None}"
        )


def load_parquet(
    client: bigquery.Client,
    name: str,
    path: Path,
) -> None:
    config = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.PARQUET,
        write_disposition=bigquery.WriteDisposition.WRITE_EMPTY,
    )
    print(f"Loading {name} from {path.name}...")
    with path.open("rb") as source:
        job = client.load_table_from_file(
            source,
            table_id(name),
            location=LOCATION,
            job_config=config,
            rewind=True,
        )
        job.result()

    table = client.get_table(table_id(name))
    expected = EXPECTED_ROWS[name]
    if table.num_rows != expected:
        raise RuntimeError(
            f"{name} row count không khớp: "
            f"expected={expected:,}, actual={table.num_rows:,}"
        )
    if table.time_partitioning is not None:
        raise RuntimeError(f"{name} không được partition trong Sandbox")
    print(f"  [OK] {name}: {table.num_rows:,} rows")


def add_constraints(client: bigquery.Client) -> None:
    statements = (
        f"ALTER TABLE `{table_id('orders')}` "
        "ADD PRIMARY KEY (id) NOT ENFORCED",
        f"ALTER TABLE `{table_id('orders')}` "
        "ADD CONSTRAINT fk_orders_customer_id FOREIGN KEY (customer_id) "
        f"REFERENCES `{table_id('customers')}`(id) NOT ENFORCED",
        f"ALTER TABLE `{table_id('orders')}` "
        "ADD CONSTRAINT fk_orders_store_id FOREIGN KEY (store_id) "
        f"REFERENCES `{table_id('stores')}`(id) NOT ENFORCED",
        f"ALTER TABLE `{table_id('orders')}` "
        "ADD CONSTRAINT fk_orders_employee_id FOREIGN KEY (employee_id) "
        f"REFERENCES `{table_id('employees')}`(id) NOT ENFORCED",
        f"ALTER TABLE `{table_id('orders')}` "
        "ADD CONSTRAINT fk_orders_order_state_id FOREIGN KEY (order_state_id) "
        f"REFERENCES `{table_id('order_states')}`(id) NOT ENFORCED",
        f"ALTER TABLE `{table_id('orders')}` "
        "ADD CONSTRAINT fk_orders_payment_method_id "
        "FOREIGN KEY (payment_method_id) "
        f"REFERENCES `{table_id('payment_methods')}`(id) NOT ENFORCED",
        f"ALTER TABLE `{table_id('order_items')}` "
        "ADD PRIMARY KEY (id) NOT ENFORCED",
        f"ALTER TABLE `{table_id('order_items')}` "
        "ADD CONSTRAINT fk_order_items_order_id FOREIGN KEY (order_id) "
        f"REFERENCES `{table_id('orders')}`(id) NOT ENFORCED",
        f"ALTER TABLE `{table_id('order_items')}` "
        "ADD CONSTRAINT fk_order_items_product_id FOREIGN KEY (product_id) "
        f"REFERENCES `{table_id('products')}`(id) NOT ENFORCED",
    )
    print("Restoring constraints...")
    for statement in statements:
        client.query(statement, location=LOCATION).result()
    print("  [OK] 2 primary keys and 7 foreign keys")


def validate(client: bigquery.Client) -> None:
    sql = f"""
    SELECT
      (SELECT COUNT(*) FROM `{table_id('orders')}`) AS orders,
      (SELECT COUNT(DISTINCT id) FROM `{table_id('orders')}`)
        AS distinct_orders,
      (SELECT COUNT(*) FROM `{table_id('order_items')}`) AS order_items,
      (SELECT COUNT(DISTINCT id) FROM `{table_id('order_items')}`)
        AS distinct_order_items,
      (
        SELECT COUNT(*)
        FROM `{table_id('order_items')}` AS oi
        LEFT JOIN `{table_id('orders')}` AS o ON o.id = oi.order_id
        WHERE o.id IS NULL
      ) AS missing_orders,
      (
        SELECT COUNT(*)
        FROM `{table_id('order_items')}` AS oi
        LEFT JOIN `{table_id('products')}` AS p ON p.id = oi.product_id
        WHERE p.id IS NULL
      ) AS missing_products
    """
    row = next(iter(client.query(sql, location=LOCATION).result()))
    values = dict(row.items())
    print("Validation:")
    for key, value in values.items():
        print(f"  - {key}: {value:,}")

    expected = {
        "orders": 5_000_000,
        "distinct_orders": 5_000_000,
        "order_items": 15_000_000,
        "distinct_order_items": 15_000_000,
        "missing_orders": 0,
        "missing_products": 0,
    }
    if values != expected:
        raise RuntimeError("BigQuery fact validation thất bại")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Thực sự xóa và nạp lại các bảng fact BigQuery.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    local_rows = {
        "orders": parquet_rows(ORDERS_PARQUET),
        "order_items": parquet_rows(ORDER_ITEMS_PARQUET),
    }
    if local_rows != EXPECTED_ROWS:
        raise RuntimeError(
            f"Local Parquet row count không khớp: {local_rows}"
        )

    client = bigquery.Client(project=PROJECT_ID, location=LOCATION)
    require_dimensions(client)
    print("Local Parquet:")
    for name, rows in local_rows.items():
        print(f"  - {name}: {rows:,} rows")
    print_remote_state(client)

    if not args.apply:
        print("\nDry run OK. Dùng --apply để xóa và nạp lại.")
        return

    print("\nDeleting old fact and temporary tables...")
    for name in FACT_TABLES_TO_REMOVE:
        client.delete_table(table_id(name), not_found_ok=True)
        print(f"  - removed: {name}")

    load_parquet(client, "orders", ORDERS_PARQUET)
    load_parquet(client, "order_items", ORDER_ITEMS_PARQUET)
    add_constraints(client)
    validate(client)
    print("\nBigQuery fact reset OK")


if __name__ == "__main__":
    main()
