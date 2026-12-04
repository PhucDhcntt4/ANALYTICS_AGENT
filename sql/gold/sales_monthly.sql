SELECT
    DATE_TRUNC(
        'month',
        o.date_order
    ) AS period_month,

    CAST(
        EXTRACT(YEAR FROM o.date_order)
        AS INTEGER
    ) AS sales_year,

    CAST(
        EXTRACT(MONTH FROM o.date_order)
        AS INTEGER
    ) AS sales_month,

    o.location_id AS store_id,
    s.store_name,

    COUNT(o.id) AS total_orders,

    COUNT(o.id) FILTER (
        WHERE o.state = 'paid'
    ) AS paid_orders,

    COUNT(o.id) FILTER (
        WHERE o.state = 'cancelled'
    ) AS cancelled_orders,

    COUNT(o.id) FILTER (
        WHERE o.state = 'exchanged'
    ) AS exchanged_orders,

    COUNT(DISTINCT o.customer_id) FILTER (
        WHERE o.is_revenue_eligible = TRUE
    ) AS unique_customers,

    COALESCE(
        SUM(o.amount_total) FILTER (
            WHERE o.is_revenue_eligible = TRUE
        ),
        0
    ) AS total_revenue,

    COALESCE(
        SUM(o.amount_total) FILTER (
            WHERE o.is_revenue_eligible = TRUE
        )
        / NULLIF(
            COUNT(o.id) FILTER (
                WHERE o.is_revenue_eligible = TRUE
            ),
            0
        ),
        0
    ) AS average_order_value,

    COALESCE(
        COUNT(o.id) FILTER (
            WHERE o.state = 'cancelled'
        ) * 100.0
        / NULLIF(COUNT(o.id), 0),
        0
    ) AS cancellation_rate_pct

FROM analytics.orders AS o

JOIN analytics.stores AS s
    ON s.id = o.location_id

GROUP BY
    DATE_TRUNC('month', o.date_order),
    CAST(EXTRACT(YEAR FROM o.date_order) AS INTEGER),
    CAST(EXTRACT(MONTH FROM o.date_order) AS INTEGER),
    o.location_id,
    s.store_name