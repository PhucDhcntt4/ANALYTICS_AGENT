"""Các Gold View chuẩn được tạo trong DuckDB runtime."""

from __future__ import annotations

from typing import Any


GOLD_SCHEMA = "gold"

GOLD_VIEWS: dict[str, dict[str, Any]] = {
    "customer_monthly_performance": {
        "description": (
            "Doanh thu, số đơn và AOV của khách hàng theo tháng."
        ),
        "source_views": [
            "analytics.orders",
            "analytics.customers",
        ],
        "columns": [
            "period_month",
            "customer_id",
            "customer_code",
            "customer_label",
            "gender",
            "age_group",
            "province_name",
            "customer_source_name",
            "total_orders",
            "total_revenue",
            "average_order_value",
            "first_order_date",
            "last_order_date",
        ],
        "select_sql": """
            SELECT
                DATE_TRUNC(
                    'month',
                    o.date_order
                ) AS period_month,
                c.id AS customer_id,
                c.customer_code,
                c.customer_label,
                c.gender,
                c.age_group,
                c.province_name,
                c.customer_source_name,
                COUNT(o.id) AS total_orders,
                SUM(o.amount_total) AS total_revenue,
                SUM(o.amount_total)
                    / NULLIF(COUNT(o.id), 0)
                    AS average_order_value,
                MIN(o.date_order) AS first_order_date,
                MAX(o.date_order) AS last_order_date
            FROM analytics.orders AS o
            JOIN analytics.customers AS c
                ON c.id = o.customer_id
            WHERE o.is_revenue_eligible = TRUE
            GROUP BY
                DATE_TRUNC('month', o.date_order),
                c.id,
                c.customer_code,
                c.customer_label,
                c.gender,
                c.age_group,
                c.province_name,
                c.customer_source_name
        """,
    },
}


def create_gold_views(
    connection: Any,
) -> None:
    """Đăng ký các Gold View đáng tin cậy trong DuckDB."""

    connection.execute(
        f'CREATE SCHEMA "{GOLD_SCHEMA}"'
    )

    for view_name, definition in GOLD_VIEWS.items():
        select_sql = definition["select_sql"]

        connection.execute(
            f"""
            CREATE VIEW
                "{GOLD_SCHEMA}"."{view_name}"
            AS
            {select_sql}
            """
        )