"""Chạy thử DuckDB Executor trên dữ liệu Parquet."""

from datetime import datetime
from pprint import pprint
import sys

from src.duckdb_executor import execute_duckdb_sql


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    sql = """
        SELECT
            s.store_name,
            COUNT(o.id) AS total_orders,
            SUM(o.amount_total) AS total_revenue
        FROM analytics.orders AS o
        JOIN analytics.stores AS s
            ON s.id = o.location_id
        WHERE s.store_name = :store_name
          AND o.date_order >= :start_date
          AND o.date_order < :end_date
          AND o.state = :valid_state
        GROUP BY s.store_name
    """

    result = execute_duckdb_sql(
        sql,
        parameters={
            "store_name": "Cửa hàng A",
            "start_date": datetime.fromisoformat(
                "2026-10-01T00:00:00+07:00"
            ),
            "end_date": datetime.fromisoformat(
                "2026-11-01T00:00:00+07:00"
            ),
            "valid_state": "paid",
        },
        max_rows=10,
    )

    pprint(result)

    assert result["row_count"] == 1
    assert result["engine"] == "duckdb"
    assert int(result["rows"][0]["total_orders"]) > 0
    assert float(result["rows"][0]["total_revenue"]) > 0
    assert result["truncated"] is False

    print("DuckDB Executor OK")


if __name__ == "__main__":
    main()
