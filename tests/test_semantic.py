from pathlib import Path

import pytest

from src.semantic import CatalogError, load_catalog


ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "semantics" / "data_analytics_catalog.yaml"


def test_active_catalog_describes_current_bigquery_dataset() -> None:
    data = load_catalog(CATALOG)

    assert data["schema"] == "analytics"
    assert data["business"]["kpis_verified"] is True
    assert data["business"]["paid_only_source"] is True
    assert set(data["tables"]) == {"customers", "order_items"}
    assert data["relationships"][0]["from"] == "order_items.id"
    assert data["relationships"][0]["to"] == "customers.id"


def test_sales_metrics_use_paid_sales_source_rules() -> None:
    data = load_catalog(CATALOG)

    revenue = data["metrics"]["paid_sales_revenue"]
    orders = data["metrics"]["order_count"]

    assert revenue["source"] == "order_items"
    assert "oi.loai_don = 'Bán'" in revenue["expression"]
    assert orders["source"] == "order_items"
    assert "COUNT(DISTINCT" in orders["expression"]
    assert orders["time_column"] == "order_items.ngay_gio_don"


def test_invalid_relationship_is_rejected(tmp_path: Path) -> None:
    invalid_catalog = tmp_path / "invalid.yaml"
    invalid_catalog.write_text(
        """
version: 1
schema: analytics
business:
  currency: VND
  timezone: Asia/Ho_Chi_Minh
  kpis_verified: true
  valid_order_states: [paid]
tables:
  orders:
    description: Orders
    primary_key: id
    columns:
      id: {description: ID, data_type: bigint}
    distinct_allowed: []
relationships:
  - from: orders.missing_column
    to: orders.id
    cardinality: many-to-one
metrics:
  total_orders:
    description: Count orders
    source: orders
    expression: COUNT(id)
""",
        encoding="utf-8",
    )

    with pytest.raises(CatalogError, match="không tồn tại"):
        load_catalog(invalid_catalog)
