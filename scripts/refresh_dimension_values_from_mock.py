"""Tạo cache dimension từ bộ mock cục bộ trước khi nạp BigQuery."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import yaml


ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = ROOT / "semantics" / "data_analytics_catalog.yaml"
OUTPUT_PATH = ROOT / "semantics" / "dimension_values.json"
CUSTOMERS_PATH = (
    ROOT / "data_lake" / "temporary" / "bigquery_test_data" / "customers.csv"
)
ORDER_ITEMS_PATH = (
    ROOT
    / "data_lake"
    / "temporary"
    / "bigquery_test_data"
    / "order_items.parquet"
)


def sql_path(path: Path) -> str:
    return path.resolve().as_posix().replace("'", "''")


def main() -> None:
    catalog = yaml.safe_load(CATALOG_PATH.read_text(encoding="utf-8"))
    sources = {
        "customers": (
            f"read_csv_auto('{sql_path(CUSTOMERS_PATH)}', "
            "header=true, all_varchar=false)"
        ),
        "order_items": f"read_parquet('{sql_path(ORDER_ITEMS_PATH)}')",
    }
    values: dict[str, dict[str, object]] = {}
    connection = duckdb.connect()
    try:
        for table_name, table_spec in catalog["tables"].items():
            source = sources[table_name]
            for column_name in table_spec.get("distinct_allowed", []):
                rows = connection.execute(
                    f"""
                    SELECT DISTINCT "{column_name}"
                    FROM {source}
                    WHERE "{column_name}" IS NOT NULL
                    ORDER BY "{column_name}"
                    LIMIT 51
                    """
                ).fetchall()
                values[f"{table_name}.{column_name}"] = {
                    "values": [row[0] for row in rows[:50]],
                    "truncated": len(rows) > 50,
                }
    finally:
        connection.close()

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "local_mock",
        "dimension_values": values,
    }
    pending_path = OUTPUT_PATH.with_suffix(".pending.json")
    pending_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    os.replace(pending_path, OUTPUT_PATH)

    print("Local mock dimension cache refresh OK")
    print(f"Output: {OUTPUT_PATH}")
    print(f"Columns: {len(values)}")
    for reference, spec in values.items():
        suffix = " (truncated)" if spec["truncated"] else ""
        print(f"  - {reference}: {len(spec['values'])} values{suffix}")


if __name__ == "__main__":
    main()
