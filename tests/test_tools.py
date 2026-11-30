import pytest

import src.tools as tools
from src.semantic import CatalogError


def test_list_tables_uses_current_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        tools,
        "list_bigquery_tables",
        lambda: {
            "available": ["customers", "order_items"],
            "missing_in_runtime": [],
            "not_in_catalog": [],
        },
    )

    result = tools.list_tables()

    assert {table["name"] for table in result["tables"]} == {
        "customers",
        "order_items",
    }
    assert result["missing_in_runtime"] == []
    assert result["not_in_catalog"] == []


def test_get_sales_metric() -> None:
    result = tools.get_business_metrics("paid_sales_revenue")

    assert result["metric"]["source"] == "order_items"
    assert result["business"]["currency"] == "VND"
    assert result["business"]["paid_only_source"] is True


def test_unknown_metric_is_rejected() -> None:
    with pytest.raises(CatalogError):
        tools.get_business_metrics("unknown_metric")


def test_get_relationships() -> None:
    result = tools.get_relationships()

    assert result["count"] == 1
    assert result["relationships"][0]["from"] == "order_items.id"
    assert result["relationships"][0]["to"] == "customers.id"


def test_get_distinct_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        tools,
        "execute_bigquery_sql",
        lambda *args, **kwargs: {
            "rows": [{"value": "POS"}, {"value": "Facebook"}],
            "truncated": False,
        },
    )

    result = tools.get_distinct_values("order_items", "kenh")

    assert result["values"] == ["POS", "Facebook"]
    assert result["truncated"] is False


def test_disallowed_distinct_column_is_rejected() -> None:
    with pytest.raises(ValueError, match="distinct values"):
        tools.get_distinct_values("order_items", "thanh_tien")


def test_validate_sql() -> None:
    accepted = tools.validate_sql(
        "SELECT COUNT(*) AS total FROM analytics.order_items"
    )
    rejected = tools.validate_sql("DELETE FROM analytics.order_items")

    assert accepted["valid"] is True
    assert accepted["referenced_views"] == ["order_items"]
    assert rejected["valid"] is False
