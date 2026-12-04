"""Create a BigQuery sample dataset, its two tables, and load sample CSVs.

The script is non-destructive: it creates missing resources, refuses schema
mismatches, and never overwrites a non-empty table.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from google.api_core.exceptions import NotFound
from google.cloud import bigquery

from sample_data.retail_export.bigquery_schemas import (
    CUSTOMERS_SCHEMA,
    ORDER_ITEMS_SCHEMA,
)


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLE_DIR = ROOT / "sample_data" / "retail_export"


def normalized_type(value: str) -> str:
    aliases = {
        "INTEGER": "INT64",
        "BIGINT": "INT64",
        "BOOLEAN": "BOOL",
        "FLOAT": "FLOAT64",
    }
    upper = value.upper()
    return aliases.get(upper, upper)


def schema_signature(schema: list[bigquery.SchemaField]) -> list[tuple[str, str, str]]:
    return [
        (field.name, normalized_type(field.field_type), field.mode.upper())
        for field in schema
    ]


def ensure_dataset(
    client: bigquery.Client,
    *,
    project_id: str,
    dataset_id: str,
    location: str,
) -> None:
    dataset_ref = f"{project_id}.{dataset_id}"
    try:
        existing = client.get_dataset(dataset_ref)
    except NotFound:
        dataset = bigquery.Dataset(dataset_ref)
        dataset.location = location
        dataset.description = "Sample customer and order-item data for analytics."
        client.create_dataset(dataset)
        print(f"[OK] Created dataset {dataset_ref} ({location})")
        return
    except Exception:
        raise

    if existing.location.lower() != location.lower():
        raise RuntimeError(
            f"Dataset location mismatch: existing={existing.location}, requested={location}. "
            "Dataset location cannot be changed; select the existing location or a new dataset ID."
        )
    print(f"[SKIP] Dataset already exists: {dataset_ref} ({existing.location})")


def ensure_table(
    client: bigquery.Client,
    *,
    project_id: str,
    dataset_id: str,
    table_name: str,
    schema: list[bigquery.SchemaField],
    description: str,
) -> str:
    table_id = f"{project_id}.{dataset_id}.{table_name}"
    try:
        existing = client.get_table(table_id)
    except NotFound:
        table = bigquery.Table(table_id, schema=schema)
        table.description = description
        client.create_table(table)
        print(f"[OK] Created table {table_id}")
        return table_id
    except Exception:
        raise

    expected = schema_signature(schema)
    actual = schema_signature(existing.schema)
    if actual != expected:
        raise RuntimeError(
            f"Schema mismatch for {table_id}.\n"
            f"Expected: {expected}\nActual:   {actual}\n"
            "The script will not replace or alter an existing table."
        )
    print(f"[SKIP] Table already exists with matching schema: {table_id}")
    return table_id


def load_csv_if_empty(
    client: bigquery.Client,
    *,
    table_id: str,
    csv_path: Path,
    schema: list[bigquery.SchemaField],
    location: str,
) -> None:
    if not csv_path.is_file():
        raise FileNotFoundError(f"Sample CSV not found: {csv_path}")

    table = client.get_table(table_id)
    if int(table.num_rows or 0) > 0:
        print(f"[SKIP] Table already contains {table.num_rows:,} rows: {table_id}")
        return

    job_config = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.CSV,
        skip_leading_rows=1,
        schema=schema,
        write_disposition=bigquery.WriteDisposition.WRITE_EMPTY,
        allow_quoted_newlines=True,
    )
    with csv_path.open("rb") as source_file:
        job = client.load_table_from_file(
            source_file,
            table_id,
            rewind=True,
            job_config=job_config,
            location=location,
        )
    job.result()
    loaded = client.get_table(table_id)
    print(f"[OK] Loaded {loaded.num_rows:,} rows into {table_id}")


def validate_relationship(
    client: bigquery.Client,
    *,
    project_id: str,
    dataset_id: str,
    location: str,
) -> dict[str, int]:
    customers = f"`{project_id}.{dataset_id}.customers`"
    order_items = f"`{project_id}.{dataset_id}.order_items`"
    query = f"""
        SELECT
          (SELECT COUNT(*) FROM {customers}) AS customer_rows,
          (SELECT COUNT(DISTINCT id) FROM {customers}) AS distinct_customer_ids,
          (SELECT COUNTIF(id IS NULL) FROM {customers}) AS null_customer_ids,
          COUNT(*) AS order_item_rows,
          COUNTIF(oi.res_partner IS NULL) AS null_res_partner_rows,
          COUNTIF(oi.res_partner IS NOT NULL AND c.id IS NULL) AS orphan_res_partner_rows
        FROM {order_items} AS oi
        LEFT JOIN {customers} AS c
          ON c.id = oi.res_partner
    """
    row = next(iter(client.query(query, location=location).result()))
    result = {key: int(row[key] or 0) for key in row.keys()}
    if result["customer_rows"] != result["distinct_customer_ids"]:
        raise RuntimeError("customers.id không duy nhất; không thể khai báo primary key.")
    if result["null_customer_ids"]:
        raise RuntimeError("customers.id có NULL; không thể khai báo primary key.")
    if result["orphan_res_partner_rows"]:
        raise RuntimeError(
            f"Có {result['orphan_res_partner_rows']:,} res_partner không khớp customers.id."
        )
    print(
        "[OK] Relationship data check: "
        f"customers={result['customer_rows']:,}, "
        f"order_items={result['order_item_rows']:,}, "
        f"NULL res_partner={result['null_res_partner_rows']:,}, "
        "orphan res_partner=0"
    )
    return result


def ensure_constraints(
    client: bigquery.Client,
    *,
    project_id: str,
    dataset_id: str,
    location: str,
) -> None:
    constraints_view = (
        f"`{project_id}.{dataset_id}.INFORMATION_SCHEMA.TABLE_CONSTRAINTS`"
    )
    query = f"""
        SELECT table_name, constraint_type, constraint_name
        FROM {constraints_view}
        WHERE table_name IN ('customers', 'order_items')
    """
    existing = {
        (row["table_name"], row["constraint_type"], row["constraint_name"])
        for row in client.query(query, location=location).result()
    }

    customers_has_pk = any(
        table_name == "customers" and constraint_type == "PRIMARY KEY"
        for table_name, constraint_type, _ in existing
    )
    if not customers_has_pk:
        client.query(
            f"ALTER TABLE `{project_id}.{dataset_id}.customers` "
            "ADD PRIMARY KEY (id) NOT ENFORCED",
            location=location,
        ).result()
        print("[OK] Added customers PRIMARY KEY (id) NOT ENFORCED")
    else:
        print("[SKIP] customers primary key already declared")

    fk_name = "fk_order_items_res_partner"
    order_items_has_fk = any(
        table_name == "order_items"
        and constraint_type == "FOREIGN KEY"
        and constraint_name == fk_name
        for table_name, constraint_type, constraint_name in existing
    )
    if not order_items_has_fk:
        client.query(
            f"ALTER TABLE `{project_id}.{dataset_id}.order_items` "
            f"ADD CONSTRAINT IF NOT EXISTS {fk_name} "
            "FOREIGN KEY (res_partner) "
            f"REFERENCES `{project_id}.{dataset_id}.customers` (id) NOT ENFORCED",
            location=location,
        ).result()
        print("[OK] Added order_items.res_partner -> customers.id NOT ENFORCED")
    else:
        print("[SKIP] order_items.res_partner foreign key already declared")


def initialize(
    *,
    project_id: str,
    dataset_id: str,
    location: str,
    sample_dir: Path,
) -> None:
    client = bigquery.Client(project=project_id)
    try:
        ensure_dataset(
            client,
            project_id=project_id,
            dataset_id=dataset_id,
            location=location,
        )
        customers_table = ensure_table(
            client,
            project_id=project_id,
            dataset_id=dataset_id,
            table_name="customers",
            schema=CUSTOMERS_SCHEMA,
            description="Customer sample data; phone values are blanked in the sample.",
        )
        order_items_table = ensure_table(
            client,
            project_id=project_id,
            dataset_id=dataset_id,
            table_name="order_items",
            schema=ORDER_ITEMS_SCHEMA,
            description="Order-item sample data; product-line attributes are synthetic.",
        )

        load_csv_if_empty(
            client,
            table_id=customers_table,
            csv_path=sample_dir / "customers_sample.csv",
            schema=CUSTOMERS_SCHEMA,
            location=location,
        )
        load_csv_if_empty(
            client,
            table_id=order_items_table,
            csv_path=sample_dir / "order_items_sample.csv",
            schema=ORDER_ITEMS_SCHEMA,
            location=location,
        )
        validate_relationship(
            client,
            project_id=project_id,
            dataset_id=dataset_id,
            location=location,
        )
        ensure_constraints(
            client,
            project_id=project_id,
            dataset_id=dataset_id,
            location=location,
        )
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create a BigQuery dataset/tables and load the two sample CSVs."
    )
    parser.add_argument(
        "--project",
        default=os.getenv("BQ_PROJECT_ID", "deep-mechanism-381507"),
    )
    parser.add_argument(
        "--dataset",
        default=os.getenv("BQ_DATASET_ID", "retail_sample"),
    )
    parser.add_argument(
        "--location",
        default=os.getenv("BQ_LOCATION", "asia-southeast1"),
    )
    parser.add_argument(
        "--sample-dir",
        type=Path,
        default=DEFAULT_SAMPLE_DIR,
    )
    args = parser.parse_args()

    initialize(
        project_id=args.project,
        dataset_id=args.dataset,
        location=args.location,
        sample_dir=args.sample_dir,
    )
    print("BigQuery sample dataset initialization OK")
    print(f"Target: {args.project}.{args.dataset}")
    print(f"Location: {args.location}")


if __name__ == "__main__":
    main()
