from src.analysis_plan import AnalysisPlan
from src.semantic import catalog
from src.bigquery_runtime import check_bigquery_sql
from src.result_validator import output_metadata
from src.sql_generator import validate_generated_sql
from src.structured_sql_compiler import compile_customer_plan, compile_plan


def customer_campaign_plan() -> AnalysisPlan:
    return AnalysisPlan.model_validate(
        {
            "status": "analysis",
            "entity": "customer",
            "metrics": [
                {"name": "sales_order_count", "alias": "tong_so_don"},
                {"name": "sales_amount", "alias": "tong_doanh_thu"},
            ],
            "dimensions": [
                {"field": "customers.id", "alias": "ma_khach_hang"},
                {"field": "customers.phone", "alias": "phone"},
                {
                    "field": "customers.tinh_thanh_moi",
                    "alias": "tinh_thanh",
                },
            ],
            "filters": [
                {
                    "field": "customers.gioi_tinh",
                    "operator": "eq",
                    "value": "nu",
                },
                {
                    "field": "customers.khong_phan_tich",
                    "operator": "ne",
                    "value": True,
                },
            ],
            "calculations": [
                {
                    "alias": "ngay_mua_gan_nhat",
                    "operation": "max",
                    "field": "order_items.ngay_gio_don",
                    "filters": [
                        {
                            "field": "order_items.loai_don",
                            "operator": "eq",
                            "value": "Bán",
                            "source": "business_rule",
                        }
                    ],
                }
            ],
            "event_conditions": [
                {
                    "name": "has_purchase_after_start",
                    "source": "order_items",
                    "quantifier": "exists",
                    "filters": [
                        {
                            "field": "order_items.loai_don",
                            "operator": "eq",
                            "value": "Bán",
                        },
                        {
                            "field": "order_items.ngay_gio_don",
                            "operator": "gte",
                            "value": "2024-11-01T00:00:00+07:00",
                        },
                    ],
                },
                {
                    "name": "no_purchase_in_excluded_period",
                    "source": "order_items",
                    "quantifier": "not_exists",
                    "filters": [
                        {
                            "field": "order_items.loai_don",
                            "operator": "eq",
                            "value": "Bán",
                        },
                        {
                            "field": "order_items.ngay_gio_don",
                            "operator": "gte",
                            "value": "2026-10-01T00:00:00+07:00",
                        },
                        {
                            "field": "order_items.ngay_gio_don",
                            "operator": "lt",
                            "value": "2026-12-01T00:00:00+07:00",
                        },
                    ],
                },
            ],
            "concepts": ["valid_sale"],
            "sort": [{"field": "ma_khach_hang", "direction": "asc"}],
            "clarification": "",
            "explanation": "Campaign customer list.",
        }
    )


def test_customer_plan_compiles_one_fact_scan_and_event_flags() -> None:
    result = compile_customer_plan(
        customer_campaign_plan(),
        catalog(),
        "data_analytics",
    )

    assert result is not None
    assert result.sql.count("data_analytics.order_items") == 1
    assert result.sql.count("JOIN fact_by_customer") == 1
    assert "COUNTIF" in result.sql
    assert "f.has_purchase_after_start IS TRUE" in result.sql
    assert "f.no_purchase_in_excluded_period IS FALSE" in result.sql
    assert "MAX(IF(" in result.sql
    assert "MIN(oi.ngay_gio_don)" not in result.sql
    assert {item.value for item in result.parameters} >= {
        "nu",
        "Bán",
        "2024-11-01T00:00:00+07:00",
        "2026-10-01T00:00:00+07:00",
        "2026-12-01T00:00:00+07:00",
    }


def test_customer_plan_compiler_keeps_nullable_exclusion_flag() -> None:
    result = compile_customer_plan(
        customer_campaign_plan(),
        catalog(),
        "data_analytics",
    )

    assert result is not None
    assert "COALESCE(c.khong_phan_tich, FALSE) !=" in result.sql


def test_customer_plan_compiles_phone_presence_concept() -> None:
    payload = customer_campaign_plan().model_dump()
    payload["concepts"].append("customer_with_phone")
    plan = AnalysisPlan.model_validate(payload)

    result = compile_customer_plan(
        plan,
        catalog(),
        "data_analytics",
    )

    assert result is not None
    assert "c.phone IS NOT NULL" in result.sql
    assert "TRIM(CAST(c.phone AS STRING)) != ''" in result.sql


def test_monthly_ecommerce_report_compiles_all_documented_outputs() -> None:
    plan = AnalysisPlan.model_validate(
        {
            "status": "analysis",
            "entity": "customer",
            "metrics": [{"name": "monthly_ecommerce_customer_report"}],
            "dimensions": [
                {
                    "field": "order_items.ngay_gio_don",
                    "time_grain": "month",
                    "alias": "period_month",
                }
            ],
            "time_range": {
                "field": "order_items.ngay_gio_don",
                "start": "2026-01-01T00:00:00+07:00",
                "end": "2026-11-01T00:00:00+07:00",
            },
            "sort": [{"field": "period_month", "direction": "asc"}],
            "clarification": "",
            "explanation": "Monthly ecommerce cohort.",
        }
    )
    metadata = catalog()

    result = compile_plan(plan, metadata, "data_analytics")

    assert result is not None
    assert "GENERATE_DATE_ARRAY" in result.sql
    assert "cohort AS" in result.sql
    assert "first_orders AS" in result.sql
    assert "latest_orders AS" in result.sql
    assert "prior_other_source AS" in result.sql
    assert "COUNTIF(is_new) AS new_customers" in result.sql
    assert "returning_with_phone_latest_ecommerce" in result.sql
    assert "customers_dong_nai" in result.sql
    checked, tables, _ = check_bigquery_sql(result.sql)
    assert checked
    assert set(tables) == {"customers", "order_items"}
    assert {parameter.value for parameter in result.parameters} >= {
        "2026-01-01T00:00:00+07:00",
        "2026-11-01T00:00:00+07:00",
        "Bán",
        "sale",
        "Ecom",
        "Hồ Chí Minh",
        "Hà Nội",
        "Đồng Nai",
    }
    fields = output_metadata(plan, metadata)
    assert len(fields) == 19
    assert fields[0]["name"] == "period_month"
    assert fields[-1]["name"] == "customers_dong_nai"
    validate_generated_sql(plan, result, metadata)


def test_ecommerce_platform_comparison_compiles_all_metrics_and_groups_shopee() -> None:
    plan = AnalysisPlan.model_validate(
        {
            "status": "analysis",
            "entity": "sales",
            "metrics": [
                {"name": "sales_order_count", "alias": "so_don"},
                {"name": "unique_customer_count", "alias": "so_khach"},
                {"name": "total_quantity", "alias": "so_luong"},
                {"name": "sales_amount", "alias": "doanh_thu"},
                {"name": "average_order_value", "alias": "aov"},
                {
                    "name": "revenue_contribution_pct",
                    "alias": "revenue_contribution_pct",
                },
            ],
            "dimensions": [
                {"field": "order_items.cua_hang", "alias": "cua_hang"}
            ],
            "filters": [
                {
                    "field": "order_items.cua_hang",
                    "operator": "in",
                    "value": [
                        "SHOPEE (SÀN)",
                        "SHOPEE ZUCIA (SÀN)",
                        "TIKTOK (SÀN)",
                        "LAZADA (SÀN)",
                        "TIKI (SÀN)",
                    ],
                }
            ],
            "concepts": ["valid_sale"],
            "time_range": {
                "field": "order_items.ngay_gio_don",
                "start": "2025-01-01T00:00:00+07:00",
                "end": "2026-01-01T00:00:00+07:00",
            },
            "sort": [{"field": "doanh_thu", "direction": "desc"}],
            "clarification": "",
            "explanation": "Compare ecommerce platforms.",
        }
    )
    metadata = catalog()

    result = compile_plan(plan, metadata, "data_analytics")

    assert result is not None
    assert "THEN 'Shopee'" in result.sql
    assert "COUNT(DISTINCT IF" in result.sql
    assert "oi.id" in result.sql
    assert "SAFE_DIVIDE" in result.sql
    assert "OVER ()" in result.sql
    assert "ORDER BY doanh_thu DESC" in result.sql
    validate_generated_sql(plan, result, metadata)
