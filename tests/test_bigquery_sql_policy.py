import pytest
from types import SimpleNamespace

import src.bigquery_runtime as bigquery_runtime
from src.bigquery_runtime import (
    BigQuerySQLRejected,
    check_bigquery_sql,
    dry_run_bigquery_sql,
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


def test_removes_redundant_array_around_generate_date_array() -> None:
    sql = """
        WITH months AS (
            SELECT month_start
            FROM UNNEST([
                GENERATE_DATE_ARRAY('2026-01-01', '2026-10-01', INTERVAL 1 MONTH)
            ]) AS month_start
        )
        SELECT month_start, COUNT(*) AS row_count
        FROM months
        CROSS JOIN data_analytics.order_items AS oi
        GROUP BY month_start
    """

    checked, references, _ = check_bigquery_sql(sql)

    assert "UNNEST(GENERATE_DATE_ARRAY" in checked
    assert "UNNEST([GENERATE_DATE_ARRAY" not in checked
    assert references == ["order_items"]


def test_normalizes_untyped_date_array_inside_cte_before_parsing() -> None:
    sql = """
        WITH months AS (
            SELECT period_month
            FROM UNNEST([
                DATE('2026-01-01'),
                DATE('2026-02-01'),
                DATE('2026-03-01'),
                DATE('2026-04-01'),
                DATE('2026-05-01'),
                DATE('2026-06-01'),
                DATE('2026-07-01'),
                DATE('2026-08-01'),
                DATE('2026-09-01'),
                DATE('2026-10-01')
            ]) AS period_month
        )
        SELECT m.period_month, COUNT(*) AS row_count
        FROM months AS m
        CROSS JOIN data_analytics.order_items AS oi
        GROUP BY m.period_month
    """

    checked, references, _ = check_bigquery_sql(sql)

    assert "ARRAY<DATE>" in checked
    assert references == ["order_items"]


def test_quotes_non_ascii_output_alias_and_its_references() -> None:
    sql = """
        SELECT cua_hang AS san_tmđt, SUM(thanh_tien) AS doanh_thu
        FROM data_analytics.order_items
        GROUP BY san_tmđt
        ORDER BY san_tmđt
    """

    checked, references, _ = check_bigquery_sql(sql)

    assert "AS `san_tmđt`" in checked
    assert "GROUP BY `san_tmđt`" in checked
    assert "ORDER BY `san_tmđt`" in checked
    assert references == ["order_items"]


def test_bigquery_dry_run_never_fetches_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = {}

    class FakeClient:
        def query(self, sql, *, job_config, location, timeout):
            captured.update(
                sql=sql,
                dry_run=job_config.dry_run,
                use_query_cache=job_config.use_query_cache,
                location=location,
                timeout=timeout,
            )
            return SimpleNamespace(
                job_id="dry-job",
                total_bytes_processed=456,
            )

    monkeypatch.setattr(bigquery_runtime, "_client", lambda: FakeClient())
    monkeypatch.setattr(
        bigquery_runtime,
        "load_settings",
        lambda: SimpleNamespace(
            maximum_bytes_billed=None,
            query_timeout_ms=5000,
        ),
    )

    result = dry_run_bigquery_sql(
        "SELECT COUNT(*) AS total FROM data_analytics.order_items",
        {},
    )

    assert captured["dry_run"] is True
    assert captured["use_query_cache"] is False
    assert result["dry_run"] is True
    assert result["bytes_processed"] == 456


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
