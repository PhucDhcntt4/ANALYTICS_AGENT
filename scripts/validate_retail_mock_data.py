import csv
from pathlib import Path

import duckdb

from scripts.generate_retail_mock_data import (
    CLASSIFICATION_VALUES,
    CUSTOMER_COUNT,
    CUSTOMERS_FILE,
    ORDER_ITEM_COUNT,
    ORDER_ITEMS_FILE,
    RECENT_PURCHASE_EXCLUSION_START,
)

ORDER_ITEMS_PARQUET_FILE = ORDER_ITEMS_FILE.with_suffix(".parquet")


ORDER_ITEM_FIELDS = {
    "brand",
    "category",
    "chat_lieu",
    "cua_hang",
    "is_ban_si",
    "kenh",
    "la_dich_vu",
    "la_qua_tang",
    "loai_don",
    "mau",
    "nha_cung_cap",
    "order_source",
    "parent_category",
    "size",
}
CUSTOMER_FIELDS = {
    "gioi_tinh",
    "khong_phan_tich",
    "loai_khach",
    "tinh_thanh",
}


def sql_path(path: Path) -> str:
    return path.resolve().as_posix().replace("'", "''")


def allowed_values(field: str) -> set[object]:
    values: set[object] = set()
    for value, _count in CLASSIFICATION_VALUES[field]:
        if field in {
            "is_ban_si",
            "khong_phan_tich",
            "la_dich_vu",
            "la_qua_tang",
        }:
            values.add(value == "true")
        else:
            values.add(value)
    return values


def validate_distinct_values(
    connection: duckdb.DuckDBPyConnection,
    source_sql: str,
    fields: set[str],
) -> None:
    for field in sorted(fields):
        actual = {
            row[0]
            for row in connection.execute(
                f'SELECT DISTINCT "{field}" FROM {source_sql}'
            ).fetchall()
        }
        unexpected = actual - allowed_values(field)
        if unexpected:
            raise RuntimeError(
                f"{field} có giá trị ngoài từ điển: {sorted(unexpected, key=str)}"
            )


def main() -> None:
    if not CUSTOMERS_FILE.exists():
        raise FileNotFoundError(f"Không tìm thấy {CUSTOMERS_FILE}")
    if not ORDER_ITEMS_PARQUET_FILE.exists():
        raise FileNotFoundError(f"Không tìm thấy {ORDER_ITEMS_PARQUET_FILE}")

    customers_path = sql_path(CUSTOMERS_FILE)
    order_items_path = sql_path(ORDER_ITEMS_PARQUET_FILE)
    customers_sql = (
        f"read_csv_auto('{customers_path}', header=true, all_varchar=false)"
    )
    order_items_sql = f"read_parquet('{order_items_path}')"

    connection = duckdb.connect()
    try:
        customer_stats = connection.execute(
            f"""
            SELECT COUNT(*), COUNT(DISTINCT id)
            FROM {customers_sql}
            """
        ).fetchone()
        item_stats = connection.execute(
            f"""
            SELECT
                COUNT(*),
                COUNT(DISTINCT line_id),
                COUNT(DISTINCT order_id),
                COUNT(DISTINCT id),
                MIN(ngay_gio_don),
                MAX(ngay_gio_don)
            FROM {order_items_sql}
            """
        ).fetchone()

        if customer_stats != (CUSTOMER_COUNT, CUSTOMER_COUNT):
            raise RuntimeError(f"Sai số khách hàng: {customer_stats}")
        if item_stats[0] != ORDER_ITEM_COUNT or item_stats[1] != ORDER_ITEM_COUNT:
            raise RuntimeError(f"Sai số dòng hoặc line_id: {item_stats}")

        validate_distinct_values(
            connection,
            order_items_sql,
            ORDER_ITEM_FIELDS,
        )
        validate_distinct_values(
            connection,
            customers_sql,
            CUSTOMER_FIELDS,
        )

        invalid_source_channel = connection.execute(
            f"""
            SELECT COUNT(*)
            FROM {order_items_sql}
            WHERE NOT (
                (order_source = 'sale' AND kenh IN ('Online', 'Ecom'))
                OR
                (order_source = 'pos' AND kenh IN ('Offline', 'S2D', 'TTTM'))
            )
            """
        ).fetchone()[0]
        wholesale_inconsistent = connection.execute(
            f"""
            SELECT COUNT(*)
            FROM (
                SELECT id
                FROM {order_items_sql}
                GROUP BY id
                HAVING COUNT(DISTINCT is_ban_si) > 1
            )
            """
        ).fetchone()[0]
        wholesale_employees = connection.execute(
            f"""
            SELECT COUNT(DISTINCT oi.id)
            FROM {order_items_sql} AS oi
            JOIN {customers_sql} AS c USING (id)
            WHERE oi.is_ban_si AND c.loai_khach = 'employee'
            """
        ).fetchone()[0]
        dormant_recent_rows = connection.execute(
            f"""
            SELECT COUNT(*)
            FROM {order_items_sql}
            WHERE MOD(id, 5) = 0
              AND ngay_gio_don >= ?
            """,
            [RECENT_PURCHASE_EXCLUSION_START],
        ).fetchone()[0]

        failures = {
            "invalid_source_channel": invalid_source_channel,
            "wholesale_inconsistent": wholesale_inconsistent,
            "wholesale_employees": wholesale_employees,
            "dormant_recent_rows": dormant_recent_rows,
        }
        if any(failures.values()):
            raise RuntimeError(f"Kiểm tra quan hệ thất bại: {failures}")

        channel_distribution = connection.execute(
            f"""
            SELECT order_source, kenh, COUNT(*)
            FROM {order_items_sql}
            GROUP BY ALL
            ORDER BY order_source, kenh
            """
        ).fetchall()
        customer_distribution = connection.execute(
            f"""
            SELECT loai_khach, khong_phan_tich, COUNT(*)
            FROM {customers_sql}
            GROUP BY ALL
            ORDER BY loai_khach, khong_phan_tich
            """
        ).fetchall()

        print("Retail mock validation OK")
        print(f"Customers: {customer_stats[0]:,}")
        print(f"Order-item rows: {item_stats[0]:,}")
        print(f"Distinct orders: {item_stats[2]:,}")
        print(f"Customers with orders: {item_stats[3]:,}")
        print(f"Date range: {item_stats[4]} -> {item_stats[5]}")
        print("Source/channel distribution:")
        for source, channel, count in channel_distribution:
            print(f"  - {source}/{channel}: {count:,}")
        print("Customer distribution:")
        for customer_type, excluded, count in customer_distribution:
            print(f"  - {customer_type}, excluded={excluded}: {count:,}")
    finally:
        connection.close()


if __name__ == "__main__":
    main()
