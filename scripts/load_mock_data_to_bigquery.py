"""Load the current two-table mock dataset into BigQuery.

This is a data-preparation entrypoint only. It is not imported by the Agent
runtime. Tables must already exist from ``schema.sql``.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from google.cloud import bigquery

from src.config import ROOT
from src.bigquery_runtime import bigquery_dataset_id, bigquery_project_id


DEFAULT_ROOT = ROOT / "data_lake" / "temporary" / "bigquery_test_data"


def _source_format(path: Path) -> str:
    suffix = path.suffix.casefold()
    if suffix == ".parquet":
        return bigquery.SourceFormat.PARQUET
    if suffix == ".csv":
        return bigquery.SourceFormat.CSV
    raise ValueError(f"Chỉ hỗ trợ CSV hoặc Parquet: {path}")


def load_file(
    client: bigquery.Client,
    *,
    table_name: str,
    source: Path,
    replace: bool,
) -> int:
    if not source.is_file():
        raise FileNotFoundError(f"Không tìm thấy file: {source}")

    table_id = f"{bigquery_project_id()}.{bigquery_dataset_id()}.{table_name}"
    table = client.get_table(table_id)
    source_format = _source_format(source)
    config = bigquery.LoadJobConfig(
        source_format=source_format,
        write_disposition=(
            bigquery.WriteDisposition.WRITE_TRUNCATE
            if replace
            else bigquery.WriteDisposition.WRITE_APPEND
        ),
    )
    if source_format == bigquery.SourceFormat.CSV:
        config.schema = table.schema
        config.skip_leading_rows = 1
        config.encoding = "UTF-8"

    with source.open("rb") as stream:
        job = client.load_table_from_file(
            stream,
            table_id,
            job_config=config,
            location=table.location,
            rewind=True,
        )
        job.result()

    rows = client.get_table(table_id).num_rows
    print(f"[OK] {table_name}: {rows:,} rows <- {source}")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--customers",
        type=Path,
        default=DEFAULT_ROOT / "customers.csv",
    )
    parser.add_argument(
        "--order-items",
        type=Path,
        default=DEFAULT_ROOT / "order_items.parquet",
    )
    parser.add_argument(
        "--append",
        action="store_true",
        help="Append thay vì thay thế toàn bộ bảng.",
    )
    args = parser.parse_args()

    client = bigquery.Client(project=bigquery_project_id())
    replace = not args.append
    print(
        "BigQuery target: "
        f"{bigquery_project_id()}.{bigquery_dataset_id()} "
        f"({'replace' if replace else 'append'})"
    )
    load_file(
        client,
        table_name="customers",
        source=args.customers.resolve(),
        replace=replace,
    )
    load_file(
        client,
        table_name="order_items",
        source=args.order_items.resolve(),
        replace=replace,
    )


if __name__ == "__main__":
    main()
