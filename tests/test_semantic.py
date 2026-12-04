from pathlib import Path

import pytest
import yaml

from src.semantic import CatalogError, load_catalog


ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "semantics" / "data_analytics_catalog.yaml"


def write_catalog(tmp_path: Path, data: dict, name: str) -> Path:
    path = tmp_path / name
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return path


def test_active_catalog_describes_current_bigquery_dataset() -> None:
    data = load_catalog(CATALOG)

    assert data["schema"] == "analytics"
    assert data["business"]["kpis_verified"] is True
    assert data["business"]["paid_only_source"] is True
    assert set(data["tables"]) == {"customers", "order_items"}
    assert data["relationships"][0]["from"] == "order_items.id"
    assert data["relationships"][0]["to"] == "customers.id"
    aliases = data["business"]["dimension_aliases"]
    assert aliases["customers.gioi_tinh"]["nữ"] == "nu"
    assert (
        aliases["customers.tinh_thanh_moi"]["HCM"]
        == "Hồ Chí Minh"
    )
    assert aliases["order_items.kenh"]["TMĐT"] == "Ecom"
    policy = data["business"]["query_policy"]
    assert policy["allow_cte"] is True
    assert policy["allow_window_functions"] is True
    assert policy["allow_persistent_objects"] is False
    assert set(data["entities"]) == {"sales", "order", "customer"}
    assert data["entities"]["order"]["grain"] == ["order_items.ma_don"]
    assert data["dimensions"]["period"]["supported_grains"] == [
        "day",
        "week",
        "month",
        "quarter",
        "year",
    ]
    exclusion = data["filter_rules"]["customers.khong_phan_tich"]
    assert exclusion["type"] == "exclusion_flag"
    assert exclusion["null_as"] is False
    eligible = data["business_concepts"]["customer_eligible_for_analysis"]
    assert eligible["type"] == "filter"
    assert eligible["required_filters"][0]["field"] == "customers.khong_phan_tich"
    assert eligible["required_filters"][0]["value"] is False
    assert data["business_concepts"]["customer_not_employee"]["type"] == "filter"
    wholesale = data["business_concepts"]["customer_not_wholesale"]
    assert wholesale["type"] == "event_exclusion"
    assert wholesale["required_filters"][0]["field"] == "order_items.is_ban_si"
    assert data["business_concepts"]["new_customer"]["type"] == "first_event"
    phone_concept = data["business_concepts"]["customer_with_phone"]
    assert phone_concept["type"] == "field_presence"
    assert phone_concept["field"] == "customers.phone"
    assert "chỉ lấy khách có phone" in phone_concept["aliases"]
    valid_sale = data["business_concepts"]["valid_sale"]
    assert "order_items.parent_category" in valid_sale[
        "auto_apply_to_event_fields"
    ]


def test_sales_metrics_use_paid_sales_source_rules() -> None:
    data = load_catalog(CATALOG)

    revenue = data["metrics"]["paid_sales_revenue"]
    orders = data["metrics"]["order_count"]

    assert revenue["source"] == "order_items"
    assert revenue["expression"] == "SUM(COALESCE(oi.thanh_tien, 0))"
    assert "concept" not in revenue["compiler"]
    assert orders["source"] == "order_items"
    assert "COUNT(DISTINCT" in orders["expression"]
    assert orders["time_column"] == "order_items.ngay_gio_don"


def test_revenue_contribution_metric_uses_global_output_total() -> None:
    data = load_catalog(CATALOG)
    metric = data["metrics"]["revenue_contribution_pct"]

    assert metric["source"] == "order_items"
    assert "SAFE_DIVIDE" in metric["expression"]
    assert "SUM(SUM(" in metric["expression"]
    assert "OVER ()" in metric["expression"]
    assert "100 *" in metric["expression"]
    assert "loai_don" not in metric["expression"]


def test_new_customer_metric_uses_first_valid_order_rule() -> None:
    data = load_catalog(CATALOG)

    metric = data["metrics"]["new_customer_count"]
    notes = "\n".join(data["business"]["notes"])

    assert metric["source"] == "order_items"
    assert metric["time_column"] == "order_items.ngay_gio_don"
    assert "toàn bộ lịch sử" in metric["formula"]
    assert "COUNT(DISTINCT customer_id)" in metric["formula"]
    assert "không xác định theo customers.ngay_tao_khach" in notes
    assert "không được lọc kỳ trước khi tìm đơn đầu tiên" in notes
    assert "không có lịch sử trạng thái hủy" in notes


def test_catalog_defines_consistent_product_purchase_scope() -> None:
    data = load_catalog(CATALOG)
    notes = "\n".join(data["business"]["notes"])

    assert "đã mua, từng mua" in notes
    assert "order_items.loai_don = 'Bán'" in notes
    assert "ngày mua gần nhất và tổng tiền" in notes
    assert "không được lấy MAX" in notes
    assert "LEFT JOIN" in notes
    assert "Mặc định loại dòng bán sỉ" in notes
    assert "mặc định loại khách" in notes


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


def test_entity_with_unknown_base_table_is_rejected(tmp_path: Path) -> None:
    data = load_catalog(CATALOG)
    data["entities"]["sales"]["base_table"] = "missing_table"

    with pytest.raises(CatalogError, match="base_table không tồn tại"):
        load_catalog(write_catalog(tmp_path, data, "invalid_entity.yaml"))


def test_dimension_with_unknown_column_is_rejected(tmp_path: Path) -> None:
    data = load_catalog(CATALOG)
    data["dimensions"]["channel_group"]["field"] = "order_items.missing"

    with pytest.raises(CatalogError, match="column không tồn tại"):
        load_catalog(write_catalog(tmp_path, data, "invalid_dimension.yaml"))


def test_filter_rule_requires_boolean_column(tmp_path: Path) -> None:
    data = load_catalog(CATALOG)
    rule = data["filter_rules"].pop("customers.khong_phan_tich")
    data["filter_rules"]["customers.phone"] = rule

    with pytest.raises(CatalogError, match="cột BOOL"):
        load_catalog(write_catalog(tmp_path, data, "invalid_flag.yaml"))


def test_business_concept_rejects_unknown_filter_operator(
    tmp_path: Path,
) -> None:
    data = load_catalog(CATALOG)
    data["business_concepts"]["valid_sale"]["required_filters"][0][
        "operator"
    ] = "approximately"

    with pytest.raises(CatalogError, match="required_filters.*không hợp lệ"):
        load_catalog(write_catalog(tmp_path, data, "invalid_concept.yaml"))


def test_business_concept_rejects_invalid_aliases(tmp_path: Path) -> None:
    data = load_catalog(CATALOG)
    data["business_concepts"]["customer_with_phone"]["aliases"] = [""]

    with pytest.raises(CatalogError, match="aliases phải là danh sách chuỗi"):
        load_catalog(write_catalog(tmp_path, data, "invalid_alias.yaml"))


def test_metric_rejects_duplicate_aliases(tmp_path: Path) -> None:
    data = load_catalog(CATALOG)
    data["metrics"]["sales_amount"]["aliases"] = ["Doanh thu", "doanh thu"]

    with pytest.raises(CatalogError, match="alias trùng nhau"):
        load_catalog(write_catalog(tmp_path, data, "duplicate_metric_alias.yaml"))


def test_field_rejects_invalid_aliases(tmp_path: Path) -> None:
    data = load_catalog(CATALOG)
    data["tables"]["customers"]["columns"]["id"]["aliases"] = [""]

    with pytest.raises(CatalogError, match="aliases phải là danh sách"):
        load_catalog(write_catalog(tmp_path, data, "invalid_field_alias.yaml"))


def test_business_concept_rejects_unknown_auto_event_field(
    tmp_path: Path,
) -> None:
    data = load_catalog(CATALOG)
    data["business_concepts"]["valid_sale"][
        "auto_apply_to_event_fields"
    ] = ["order_items.missing"]

    with pytest.raises(CatalogError, match="column không tồn tại"):
        load_catalog(write_catalog(tmp_path, data, "invalid_trigger.yaml"))
