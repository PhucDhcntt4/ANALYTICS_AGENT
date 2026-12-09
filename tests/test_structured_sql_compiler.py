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
    assert "COALESCE(f.has_purchase_after_start, FALSE) IS TRUE" in result.sql
    assert "COALESCE(f.no_purchase_in_excluded_period, FALSE) IS FALSE" in result.sql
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
    assert "NULLIF(TRIM(CAST(c.phone AS STRING)), '') IS NOT NULL" in result.sql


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
    validate_generated_sql(plan, result, catalog())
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


def test_monthly_ecommerce_compiler_accepts_repeated_canonical_rules() -> None:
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
            "filters": [
                {
                    "field": "order_items.order_source",
                    "operator": "eq",
                    "value": "sale",
                    "source": "metric",
                },
                {
                    "field": "order_items.kenh",
                    "operator": "eq",
                    "value": "Ecom",
                    "source": "metric",
                },
                {
                    "field": "order_items.loai_don",
                    "operator": "eq",
                    "value": "Bán",
                    "source": "business_rule",
                },
            ],
            "concepts": ["valid_sale"],
            "time_range": {
                "field": "order_items.ngay_gio_don",
                "start": "2026-01-01",
                "end": "2026-11-01",
            },
            "sort": [{"field": "period_month", "direction": "asc"}],
            "clarification": "",
            "explanation": "Canonical monthly ecommerce cohort.",
        }
    )

    result = compile_plan(plan, catalog(), "data_analytics")

    assert result is not None
    assert "GENERATE_DATE_ARRAY" in result.sql
    assert "COUNTIF(is_new) AS new_customers" in result.sql
    validate_generated_sql(plan, result, catalog())


def test_monthly_ecommerce_compiler_rejects_additional_filter() -> None:
    payload = {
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
        "filters": [
            {
                "field": "customers.tinh_thanh_moi",
                "operator": "eq",
                "value": "Hồ Chí Minh",
                "source": "user",
            }
        ],
        "time_range": {
            "field": "order_items.ngay_gio_don",
            "start": "2026-01-01",
            "end": "2026-11-01",
        },
        "sort": [{"field": "period_month", "direction": "asc"}],
        "clarification": "",
        "explanation": "Filtered monthly ecommerce cohort.",
    }

    assert compile_plan(
        AnalysisPlan.model_validate(payload), catalog(), "data_analytics"
    ) is None


def test_monthly_ecommerce_compiler_rejects_list_filter_without_type_error() -> None:
    payload = {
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
        "filters": [
            {
                "field": "order_items.kenh",
                "operator": "in",
                "value": ["Ecom", "Online"],
                "source": "user",
            }
        ],
        "time_range": {
            "field": "order_items.ngay_gio_don",
            "start": "2026-01-01",
            "end": "2026-11-01",
        },
        "sort": [{"field": "period_month", "direction": "asc"}],
        "clarification": "",
        "explanation": "List-valued channel filter.",
    }

    result = compile_plan(
        AnalysisPlan.model_validate(payload), catalog(), "data_analytics"
    )

    assert result is None


def test_monthly_ecommerce_compiler_accepts_duplicate_time_between_filter() -> None:
    payload = {
        "status": "analysis",
        "entity": "customer",
        "metrics": [
            {"name": "monthly_ecommerce_customer_report", "alias": "report"}
        ],
        "dimensions": [
            {
                "field": "order_items.ngay_gio_don",
                "time_grain": "month",
                "alias": "period_month",
            }
        ],
        "filters": [
            {
                "field": "order_items.ngay_gio_don",
                "operator": "between",
                "value": ["2026-01-01T00:00:00", "2026-11-01T00:00:00"],
                "source": "user",
            },
            {
                "field": "order_items.order_source",
                "operator": "eq",
                "value": "sale",
                "source": "business_rule",
            },
            {
                "field": "order_items.kenh",
                "operator": "eq",
                "value": "Ecom",
                "source": "business_rule",
            },
        ],
        "time_range": {
            "field": "order_items.ngay_gio_don",
            "start": "2026-01-01T00:00:00",
            "end": "2026-11-01T00:00:00",
        },
        "sort": [{"field": "period_month", "direction": "asc"}],
        "clarification": "",
        "explanation": "Duplicate explicit reporting range.",
    }
    plan = AnalysisPlan.model_validate(payload)

    result = compile_plan(plan, catalog(), "data_analytics")

    assert result is not None
    assert "GENERATE_DATE_ARRAY" in result.sql
    validate_generated_sql(plan, result, catalog())


def test_new_customer_platform_cohort_finds_first_order_before_period_filter() -> None:
    plan = AnalysisPlan.model_validate(
        {
            "status": "analysis",
            "entity": "customer",
            "metrics": [
                {
                    "name": "new_customer_count",
                    "alias": "so_khach_moi",
                    "scope": "ecom_scope",
                }
            ],
            "dimensions": [
                {"field": "order_items.cua_hang", "alias": "san_tm_dt"}
            ],
            "concepts": ["new_customer"],
            "scopes": [
                {
                    "name": "ecom_scope",
                    "source": "order_items",
                    "event_type": "purchase",
                    "filters": [
                        {
                            "field": "order_items.order_source",
                            "operator": "eq",
                            "value": "sale",
                        },
                        {
                            "field": "order_items.kenh",
                            "operator": "eq",
                            "value": "Ecom",
                        },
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
                        },
                    ],
                    "time_range": {
                        "field": "order_items.ngay_gio_don",
                        "start": "2025-01-01T00:00:00+07:00",
                        "end": "2026-01-01T00:00:00+07:00",
                    },
                }
            ],
            "time_range": {
                "field": "order_items.ngay_gio_don",
                "start": "2025-01-01T00:00:00+07:00",
                "end": "2026-01-01T00:00:00+07:00",
            },
            "sort": [{"field": "so_khach_moi", "direction": "desc"}],
            "explanation": "New ecommerce customers by first-order platform.",
        }
    )
    metadata = catalog()

    result = compile_plan(plan, metadata, "data_analytics")

    assert result is not None
    assert "valid_events AS" in result.sql
    assert "first_events AS" in result.sql
    assert "THEN 'Shopee'" in result.sql
    assert "COUNT(DISTINCT c.id) AS so_khach_moi" in result.sql
    assert "dimension_values AS" in result.sql
    assert "'Tiki'" in result.sql
    assert "COALESCE(cc.so_khach_moi, 0) AS so_khach_moi" in result.sql
    assert result.sql.count("2025-01-01") == 0  # Boundaries stay parameterized.
    assert {parameter.value for parameter in result.parameters} >= {
        "Bán",
        "sale",
        "Ecom",
        "2025-01-01T00:00:00+07:00",
        "2026-01-01T00:00:00+07:00",
    }
    history_sql, cohort_sql = result.sql.split("FROM first_events AS fo", 1)
    for parameter in result.parameters:
        if parameter.value in {
            "2025-01-01T00:00:00+07:00",
            "2026-01-01T00:00:00+07:00",
        }:
            assert f"@{parameter.name}" not in history_sql
            assert f"@{parameter.name}" in cohort_sql
    validate_generated_sql(plan, result, metadata)


def test_monthly_revenue_comparison_validates_aggregate_lineage_through_ctes() -> None:
    plan = AnalysisPlan.model_validate(
        {
            "status": "analysis",
            "entity": "sales",
            "metrics": [{"name": "sales_amount"}],
            "dimensions": [
                {
                    "field": "order_items.ngay_gio_don",
                    "time_grain": "month",
                    "alias": "month",
                }
            ],
            # The planner commonly emits both the typed range and equivalent
            # user filters. The compiler must de-duplicate these for MoM.
            "filters": [
                {
                    "field": "order_items.ngay_gio_don",
                    "operator": "gte",
                    "value": "2025-01-01 00:00:00+07:00",
                },
                {
                    "field": "order_items.ngay_gio_don",
                    "operator": "lt",
                    "value": "2026-01-01 00:00:00+07:00",
                },
            ],
            "time_range": {
                "field": "order_items.ngay_gio_don",
                "start": "2025-01-01T00:00:00+07:00",
                "end": "2026-01-01T00:00:00+07:00",
            },
            "sort": [{"field": "month", "direction": "asc"}],
            "comparison": {
                "mode": "previous_period",
                "metric": "sales_amount",
                "include_absolute_change": True,
                "include_percentage_change": True,
            },
            "explanation": "Monthly revenue and month-over-month growth.",
        }
    )
    metadata = catalog()

    result = compile_plan(plan, metadata, "data_analytics")

    assert result is not None
    assert "oi.thanh_tien" in result.sql
    assert "COALESCE(oi.is_ban_si, FALSE)" in result.sql
    assert "LAG(sales_amount, 1)" in result.sql
    assert "sales_amount_change_pct" in result.sql
    start_parameter = next(
        parameter.name
        for parameter in result.parameters
        if parameter.value == "2025-01-01T00:00:00+07:00"
    )
    # The report start is only the final visibility boundary. It must not
    # filter the monthly CTE because that CTE also needs December 2024 as the
    # January 2025 MoM baseline.
    assert result.sql.count(f"@{start_parameter}") == 1
    assert any(
        parameter.value == "2024-12-01T00:00:00+07:00"
        for parameter in result.parameters
    )
    validate_generated_sql(plan, result, metadata)


def test_monthly_revenue_comparison_can_partition_by_channel() -> None:
    plan = AnalysisPlan.model_validate(
        {
            "status": "analysis",
            "entity": "sales",
            "metrics": [{"name": "sales_amount", "alias": "doanh_thu"}],
            "dimensions": [
                {
                    "field": "order_items.ngay_gio_don",
                    "time_grain": "month",
                    "alias": "thang",
                },
                {"field": "order_items.kenh", "alias": "kenh"},
            ],
            "time_range": {
                "field": "order_items.ngay_gio_don",
                "start": "2025-01-01T00:00:00+07:00",
                "end": "2026-01-01T00:00:00+07:00",
            },
            "sort": [
                {"field": "thang", "direction": "asc"},
                {"field": "kenh", "direction": "asc"},
            ],
            "comparison": {
                "mode": "previous_period",
                "metric": "sales_amount",
                "include_absolute_change": True,
                "include_percentage_change": True,
            },
            "explanation": "Monthly revenue growth for every channel.",
        }
    )
    metadata = catalog()

    result = compile_plan(plan, metadata, "data_analytics")

    assert result is not None
    assert "dimension_values AS (SELECT DISTINCT kenh FROM monthly)" in result.sql
    assert "CROSS JOIN dimension_values AS dv" in result.sql
    assert "LEFT JOIN monthly USING (thang, kenh)" in result.sql
    assert "PARTITION BY kenh ORDER BY thang" in result.sql
    assert "doanh_thu - previous_value AS doanh_thu_change" in result.sql
    assert "SAFE_DIVIDE(doanh_thu - previous_value, previous_value)" in result.sql
    assert "TIMESTAMP_ADD" not in result.sql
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
            "concepts": [],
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


def test_revenue_sums_amount_without_sale_type_filter() -> None:
    plan = AnalysisPlan.model_validate(
        {
            "status": "analysis",
            "entity": "sales",
            "metrics": [
                {"name": "sales_amount", "alias": "doanh_thu"}
            ],
            "dimensions": [],
            "filters": [],
            "concepts": [],
            "time_range": {
                "field": "order_items.ngay_gio_don",
                "start": "2025-01-01T00:00:00+07:00",
                "end": "2026-01-01T00:00:00+07:00",
            },
            "sort": [],
            "clarification": "",
            "explanation": "Total revenue from thanh_tien.",
        }
    )

    result = compile_plan(plan, catalog(), "data_analytics")

    assert result is not None
    assert "oi.thanh_tien" in result.sql
    assert "COALESCE(oi.is_ban_si, FALSE)" in result.sql
    assert "loai_don" not in result.sql
    assert "Bán" not in {parameter.value for parameter in result.parameters}


def test_direct_store_disables_default_wholesale_exclusion() -> None:
    plan = AnalysisPlan.model_validate(
        {
            "status": "analysis",
            "entity": "sales",
            "metrics": [{"name": "sales_amount", "alias": "doanh_thu"}],
            "filters": [
                {
                    "field": "order_items.cua_hang",
                    "operator": "eq",
                    "value": "DIRECT",
                }
            ],
            "time_range": {
                "field": "order_items.ngay_gio_don",
                "start": "2025-01-01T00:00:00+07:00",
                "end": "2026-01-01T00:00:00+07:00",
            },
            "explanation": "Wholesale revenue for DIRECT.",
        }
    )

    result = compile_plan(plan, catalog(), "data_analytics")

    assert result is not None
    assert "is_ban_si" not in result.sql
    assert "DIRECT" in {parameter.value for parameter in result.parameters}


def test_customer_query_applies_default_analysis_exclusion() -> None:
    payload = customer_campaign_plan().model_dump()
    payload["filters"] = []
    plan = AnalysisPlan.model_validate(payload)

    result = compile_customer_plan(plan, catalog(), "data_analytics")

    assert result is not None
    assert "COALESCE(c.khong_phan_tich, FALSE)" in result.sql
    assert "true" in {parameter.value for parameter in result.parameters}


def test_compiles_rfm_quintile_summary_and_top_monetary() -> None:
    plan = AnalysisPlan.model_validate(
        {
            "status": "analysis",
            "entity": "customer",
            "metrics": [{"name": "rfm_scored_report"}],
            "filters": [
                {
                    "field": "customers.gioi_tinh",
                    "operator": "eq",
                    "value": "nam",
                }
            ],
            "time_range": {
                "field": "order_items.ngay_gio_don",
                "start": "2025-01-01T00:00:00+07:00",
                "end": "2026-01-01T00:00:00+07:00",
            },
            "limit": 5,
            "explanation": "RFM quintiles for male customers in 2025.",
        }
    )

    result = compile_plan(plan, catalog(), "data_analytics")

    assert result is not None
    assert "CUME_DIST() OVER (ORDER BY recency_days DESC)" in result.sql
    assert "CUME_DIST() OVER (ORDER BY frequency ASC)" in result.sql
    assert "CUME_DIST() OVER (ORDER BY monetary ASC)" in result.sql
    assert "rfm_555_customers" in result.sql
    assert "LIMIT 5" in result.sql
    assert "COALESCE(c.khong_phan_tich, FALSE)" in result.sql
    assert "COALESCE(oi.is_ban_si, FALSE)" in result.sql
    assert "DATE_SUB(DATE(" in result.sql
