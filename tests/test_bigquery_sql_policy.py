import pytest

from src.bigquery_runtime import (
    BigQuerySQLRejected,
    check_bigquery_sql,
)


def test_accepts_multi_stage_readonly_ctes() -> None:
    sql = """
        WITH base_data AS (
            SELECT id, ma_don, thanh_tien
            FROM data_analytics.order_items
            WHERE loai_don = 'Bán'
        ),
        aggregated AS (
            SELECT id, SUM(thanh_tien) AS revenue
            FROM base_data
            GROUP BY id
        ),
        ranked AS (
            SELECT
                id,
                revenue,
                ROW_NUMBER() OVER (
                    ORDER BY revenue DESC, id
                ) AS revenue_rank
            FROM aggregated
        )
        SELECT id, revenue, revenue_rank
        FROM ranked
        WHERE revenue_rank <= 10
    """

    checked, references, fingerprint = check_bigquery_sql(sql)

    assert "WITH base_data AS" in checked
    assert references == ["order_items"]
    assert len(fingerprint) == 16


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE VIEW data_analytics.customer_view AS "
        "SELECT id FROM data_analytics.customers",
        "CREATE TABLE data_analytics.customer_copy AS "
        "SELECT id FROM data_analytics.customers",
        "SELECT id FROM data_analytics.customers; "
        "SELECT id FROM data_analytics.customers",
        "SELECT * FROM EXTERNAL_QUERY('connection', 'SELECT 1')",
    ],
)
def test_rejects_persistent_or_external_sql(sql: str) -> None:
    with pytest.raises(BigQuerySQLRejected):
        check_bigquery_sql(sql)


def test_rejects_unknown_physical_table_behind_ctes() -> None:
    sql = """
        WITH base_data AS (
            SELECT id
            FROM data_analytics.customers
        )
        SELECT id
        FROM calculated_growth
    """

    with pytest.raises(BigQuerySQLRejected, match="calculated_growth"):
        check_bigquery_sql(sql)


def test_accepts_readonly_correlated_subquery_on_approved_tables() -> None:
    sql = """
        SELECT c.id
        FROM data_analytics.customers AS c
        WHERE EXISTS (
            SELECT 1
            FROM data_analytics.order_items AS oi
            WHERE oi.id = c.id
        )
    """

    checked, tables, _ = check_bigquery_sql(sql)

    assert checked
    assert set(tables) == {"customers", "order_items"}


def test_accepts_uncorrelated_subquery() -> None:
    sql = """
        SELECT c.id
        FROM data_analytics.customers AS c
        WHERE c.id IN (
            SELECT oi.id
            FROM data_analytics.order_items AS oi
            WHERE oi.loai_don = 'Bán'
        )
    """

    _checked, references, _fingerprint = check_bigquery_sql(sql)

    assert references == ["customers", "order_items"]


def test_accepts_min_case_for_general_readonly_analysis() -> None:
    sql = """
        SELECT
            id,
            MIN(CASE WHEN kenh = 'Offline' THEN 1 ELSE 0 END)
                AS has_offline_purchase
        FROM data_analytics.order_items
        GROUP BY id
    """

    _checked, references, _fingerprint = check_bigquery_sql(sql)

    assert references == ["order_items"]


def test_accepts_max_case_as_existence_flag() -> None:
    sql = """
        SELECT
            id,
            MAX(CASE WHEN kenh = 'Offline' THEN 1 ELSE 0 END)
                AS has_offline_purchase
        FROM data_analytics.order_items
        GROUP BY id
    """

    _checked, references, _fingerprint = check_bigquery_sql(sql)

    assert references == ["order_items"]


def test_accepts_unused_cte_when_query_is_readonly() -> None:
    sql = """
        WITH latest_purchase AS (
            SELECT id, MAX(ngay_gio_don) AS latest_time
            FROM data_analytics.order_items
            GROUP BY id
        )
        SELECT COUNT(*) AS customer_count
        FROM data_analytics.customers
    """

    _checked, references, _fingerprint = check_bigquery_sql(sql)

    assert references == ["customers", "order_items"]
