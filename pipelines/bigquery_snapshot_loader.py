"""Shared, Sandbox-safe snapshot loader for small BigQuery dimensions."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google.cloud import bigquery

from init_db import bigquery_table_specs


ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class SnapshotTarget:
    project_id: str
    dataset_id: str
    location: str
    table_name: str
    schema: tuple[bigquery.SchemaField, ...]
    clustering_fields: tuple[str, ...]

    @property
    def table_id(self) -> str:
        return (
            f"{self.project_id}."
            f"{self.dataset_id}."
            f"{self.table_name}"
        )

    @property
    def columns(self) -> tuple[str, ...]:
        return tuple(field.name for field in self.schema)


def snapshot_target(table_name: str) -> SnapshotTarget:
    specs = bigquery_table_specs()
    if table_name not in specs:
        raise ValueError(
            f"Bảng BigQuery chưa được khai báo: {table_name}"
        )

    project_id = os.getenv(
        "BIGQUERY_PROJECT_ID",
        "analytics-ai-platform-515102",
    ).strip()
    dataset_id = os.getenv(
        "BIGQUERY_ANALYTICS_DATASET_ID",
        "retail_analytics",
    ).strip()
    location = os.getenv(
        "BIGQUERY_LOCATION",
        "asia-southeast1",
    ).strip()

    project_pattern = re.compile(
        r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$"
    )
    dataset_pattern = re.compile(
        r"^[A-Za-z_][A-Za-z0-9_]*$"
    )
    if not project_pattern.fullmatch(project_id):
        raise ValueError(
            "BIGQUERY_PROJECT_ID không hợp lệ"
        )
    if not dataset_pattern.fullmatch(dataset_id):
        raise ValueError(
            "BIGQUERY_ANALYTICS_DATASET_ID không hợp lệ"
        )
    if not location:
        raise ValueError(
            "BIGQUERY_LOCATION không được rỗng"
        )

    spec = specs[table_name]
    schema = spec["schema"]
    if not isinstance(schema, list):
        raise RuntimeError(
            f"Schema {table_name} trong init_db.py không hợp lệ"
        )

    return SnapshotTarget(
        project_id=project_id,
        dataset_id=dataset_id,
        location=location,
        table_name=table_name,
        schema=tuple(schema),
        clustering_fields=tuple(
            str(value)
            for value in spec["clustering_fields"]
        ),
    )


def json_value(value: Any) -> Any:
    """Normalize PostgreSQL/BigQuery values for JSON loading and comparison."""

    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return value


def prepare_snapshot_rows(
    records: Iterable[Mapping[str, Any]],
    *,
    target: SnapshotTarget,
    run_id: str,
    required_columns: Sequence[str],
    loaded_at: datetime | None = None,
) -> list[dict[str, Any]]:
    """Add ETL metadata, enforce target shape, required values and unique IDs."""

    if loaded_at is None:
        loaded_at = datetime.now(timezone.utc)
    if loaded_at.tzinfo is None:
        raise ValueError("loaded_at phải có timezone")
    if not run_id:
        raise ValueError("run_id không được rỗng")

    loaded_at_text = json_value(loaded_at)
    rows: list[dict[str, Any]] = []
    target_columns = target.columns

    for record in records:
        transformed = {
            key: json_value(value)
            for key, value in dict(record).items()
        }
        transformed["etl_loaded_at"] = loaded_at_text
        transformed["etl_run_id"] = run_id

        missing = set(target_columns) - set(transformed)
        if missing:
            raise RuntimeError(
                f"Thiếu cột {target.table_name} sau transform: "
                f"{sorted(missing)}"
            )

        row = {
            column: transformed[column]
            for column in target_columns
        }
        invalid = [
            column
            for column in required_columns
            if row.get(column) is None
            or (
                isinstance(row.get(column), str)
                and not str(row[column]).strip()
            )
        ]
        if invalid:
            raise RuntimeError(
                f"{target.table_name} id={row.get('id')} "
                f"thiếu giá trị bắt buộc: {invalid}"
            )
        rows.append(row)

    if not rows:
        raise RuntimeError(
            f"PostgreSQL không trả về dòng nào cho {target.table_name}"
        )

    identifiers = [int(row["id"]) for row in rows]
    if len(set(identifiers)) != len(identifiers):
        raise RuntimeError(
            f"PostgreSQL {target.table_name} có ID trùng"
        )

    return rows


def normalize_remote_row(
    row: Mapping[str, Any],
    target: SnapshotTarget,
) -> dict[str, Any]:
    return {
        column: json_value(row[column])
        for column in target.columns
    }


def load_snapshot(
    client: bigquery.Client,
    *,
    target: SnapshotTarget,
    rows: list[dict[str, Any]],
) -> bigquery.Table:
    """Replace one small dimension atomically with a free-tier Load Job."""

    job_config = bigquery.LoadJobConfig(
        schema=list(target.schema),
        write_disposition=(
            bigquery.WriteDisposition.WRITE_TRUNCATE
        ),
    )
    client.load_table_from_json(
        rows,
        target.table_id,
        location=target.location,
        job_config=job_config,
    ).result()

    table = client.get_table(target.table_id)
    if int(table.num_rows) != len(rows):
        raise RuntimeError(
            f"Số dòng {target.table_name} không khớp: "
            f"source={len(rows)}, target={table.num_rows}"
        )

    actual_clusters = tuple(
        table.clustering_fields or ()
    )
    if actual_clusters != target.clustering_fields:
        raise RuntimeError(
            f"Clustering {target.table_name} bị thay đổi: "
            f"expected={list(target.clustering_fields)}, "
            f"actual={list(actual_clusters)}"
        )

    print(
        f"[OK] Snapshot load: {table.num_rows:,} rows"
    )
    return table


def validate_snapshot(
    client: bigquery.Client,
    *,
    target: SnapshotTarget,
    expected_rows: list[dict[str, Any]],
) -> None:
    """Compare every target row with the transformed PostgreSQL snapshot."""

    table = client.get_table(target.table_id)
    actual = [
        normalize_remote_row(
            dict(row.items()),
            target,
        )
        for row in client.list_rows(table)
    ]
    expected = sorted(
        expected_rows,
        key=lambda row: int(row["id"]),
    )
    actual.sort(key=lambda row: int(row["id"]))

    if len(actual) != len(expected):
        raise RuntimeError(
            f"Target {target.table_name} row count không khớp: "
            f"expected={len(expected)}, actual={len(actual)}"
        )
    if len({int(row["id"]) for row in actual}) != len(actual):
        raise RuntimeError(
            f"Target {target.table_name} có ID trùng"
        )
    if actual != expected:
        expected_by_id = {
            int(row["id"]): row
            for row in expected
        }
        actual_by_id = {
            int(row["id"]): row
            for row in actual
        }
        different_ids = sorted(
            identifier
            for identifier in (
                set(expected_by_id)
                | set(actual_by_id)
            )
            if expected_by_id.get(identifier)
            != actual_by_id.get(identifier)
        )
        raise RuntimeError(
            f"BigQuery {target.table_name} khác PostgreSQL; "
            f"IDs={different_ids[:20]}"
        )

    print(f"[OK] Target: {len(actual):,} rows")
    print("[OK] Duplicate IDs: 0")
    print("[OK] PostgreSQL và BigQuery giống nhau")


def sync_snapshot(
    *,
    target: SnapshotTarget,
    rows: list[dict[str, Any]],
) -> None:
    client = bigquery.Client(
        project=target.project_id,
        location=target.location,
    )

    # init_db.py must create and validate the destination table first.
    client.get_table(target.table_id)
    load_snapshot(
        client,
        target=target,
        rows=rows,
    )
    validate_snapshot(
        client,
        target=target,
        expected_rows=rows,
    )
