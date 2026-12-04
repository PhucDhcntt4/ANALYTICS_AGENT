"""Lấy dimension được duyệt từ BigQuery và tạo cache cho Planner."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from src.config import load_settings
from src.semantic import catalog
from src.tools import get_distinct_values


def build_dimension_values() -> dict[str, dict[str, object]]:
    """Lấy cache phân loại trực tiếp từ các cột đã duyệt."""

    values: dict[str, dict[str, object]] = {}
    for table_name, table in catalog()["tables"].items():
        for column_name in table.get("distinct_allowed", []):
            result = get_distinct_values(
                table_name,
                column_name,
                limit=50,
            )
            values[f"{table_name}.{column_name}"] = {
                "values": result["values"],
                "truncated": result["truncated"],
            }
    return values


def main() -> None:
    settings = load_settings()
    output_path = settings.semantic_path.with_name(
        "dimension_values.json"
    )
    pending_path = output_path.with_suffix(".pending.json")

    print("Refreshing dimension values from BigQuery...")
    values = build_dimension_values()
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dimension_values": values,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    pending_path.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    os.replace(pending_path, output_path)

    print("Dimension cache refresh OK")
    print(f"Output: {output_path}")
    print(f"Columns: {len(values)}")
    for reference, spec in values.items():
        print(
            f"  - {reference}: "
            f"{len(spec['values'])} values"
            f"{' (truncated)' if spec['truncated'] else ''}"
        )


if __name__ == "__main__":
    main()
