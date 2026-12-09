"""Build metadata supplied to the Pipeline v2 Unified Planner."""

from __future__ import annotations

import json
from typing import Any

from .business_dictionary import build_business_dictionary
from .config import ROOT
from .semantic import catalog


def build_analysis_metadata(
    semantic_catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Expose schema and business semantics without executable SQL."""

    data = semantic_catalog or catalog()
    tables = {
        table_name: {
            "description": table["description"],
            "primary_key": table["primary_key"],
            "columns": {
                column_name: {
                    "data_type": column["data_type"],
                    "semantic_type": column.get("semantic_type", "unknown"),
                    "description": column["description"],
                }
                for column_name, column in table["columns"].items()
            },
        }
        for table_name, table in data["tables"].items()
    }
    metrics = {
        metric_name: {
            "description": metric["description"],
            "source": metric["source"],
            **(
                {"time_column": metric["time_column"]}
                if "time_column" in metric
                else {}
            ),
        }
        for metric_name, metric in data["metrics"].items()
    }
    dimension_values: dict[str, dict[str, Any]] = {}
    try:
        raw_values = json.loads(
            (ROOT / "semantics/dimension_values.json").read_text(
                encoding="utf-8"
            )
        )
        for reference, item in raw_values.get("dimension_values", {}).items():
            table_name, column_name = reference.split(".", 1)
            allowed = (
                data["tables"].get(table_name, {}).get("distinct_allowed", [])
            )
            if column_name in allowed and column_name not in {"phone", "id", "nvbh"}:
                values = item.get("values", [])
                dimension_values[reference] = {
                    "values": values[:200],
                    "truncated": item.get("truncated", False) or len(values) > 200,
                }
    except (OSError, ValueError, TypeError, KeyError):
        pass

    business = data["business"]
    return {
        "business_notes": business.get("notes", []),
        "query_policy": business.get("query_policy", {}),
        "default_filters": business.get("default_filters", {}),
        "date_interval": business.get("date_interval", "half_open"),
        "dimension_values": dimension_values,
        "entities": data.get("entities", {}),
        "dimensions": data.get("dimensions", {}),
        "metrics": metrics,
        "filter_rules": data.get("filter_rules", {}),
        "business_concepts": data.get("business_concepts", {}),
        "relationships": data.get("relationships", []),
        "tables": tables,
        "dimension_aliases": business.get("dimension_aliases", {}),
        "business_dictionary": build_business_dictionary(data),
        "timezone": business["timezone"],
        "currency": business["currency"],
    }
