"""Sửa phân bổ cửa hàng của dữ liệu mô phỏng Retail V1.

Script chỉ ghi vào PostgreSQL Primary cổng 5433. Mặc định là
dry-run; phải truyền --apply mới thực hiện UPDATE theo từng batch.
"""

from __future__ import annotations

import argparse
import os
import sys
from getpass import getpass

import psycopg

from scripts.retail_v1_distribution import (
    RETAIL_STORE_COUNT,
    store_id_case_sql,
)


ADVISORY_LOCK_ID = 2_026_111_702


def configure_console() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Repair Retail V1 orders so all 14 stores receive data."
        )
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5433)
    parser.add_argument(
        "--database",
        default="retail_analytics_v1",
    )
    parser.add_argument(
        "--admin-user",
        default="postgres",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=100_000,
    )
    parser.add_argument(
        "--apply",
        action="store_true",
    )
    return parser.parse_args()


def validate_args(args: argparse.Namespace) -> None:
    if args.port != 5433:
        raise ValueError(
            "Script repair chỉ được chạy trên Primary cổng 5433"
        )
    if not 10_000 <= args.batch_size <= 500_000:
        raise ValueError(
            "--batch-size phải từ 10.000 đến 500.000"
        )


def read_distribution(
    connection: psycopg.Connection[object],
) -> list[tuple[int, int]]:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT store_id, COUNT(*)::bigint
            FROM retail_v1.orders
            GROUP BY store_id
            ORDER BY store_id
            """
        )
        return [
            (int(store_id), int(order_count))
            for store_id, order_count in cursor.fetchall()
        ]


def read_expected_distribution(
    connection: psycopg.Connection[object],
) -> list[tuple[int, int]]:
    with connection.cursor() as cursor:
        target_store_sql = store_id_case_sql(
            "id"
        )
        cursor.execute(
            f"""
            SELECT
                ({target_store_sql})::bigint
                    AS target_store_id,
                COUNT(*)::bigint
            FROM retail_v1.orders
            GROUP BY target_store_id
            ORDER BY target_store_id
            """
        )
        return [
            (int(store_id), int(order_count))
            for store_id, order_count in cursor.fetchall()
        ]


def print_distribution(
    title: str,
    distribution: list[tuple[int, int]],
) -> None:
    print(title)
    for store_id, order_count in distribution:
        print(
            f"  - Store {store_id:02d}: "
            f"{order_count:,} orders"
        )


def validate_source(
    connection: psycopg.Connection[object],
    expected_database: str,
) -> tuple[int, int, int]:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                pg_is_in_recovery(),
                current_database(),
                inet_server_port()
            """
        )
        in_recovery, database_name, server_port = cursor.fetchone()

        if in_recovery or int(server_port) != 5433:
            raise RuntimeError(
                "Từ chối repair Replica hoặc cổng không phải 5433"
            )
        if database_name != expected_database:
            raise RuntimeError(
                "Kết nối nhầm database: "
                f"{database_name}"
            )

        cursor.execute(
            """
            SELECT
                COALESCE(MIN(id), 0),
                COALESCE(MAX(id), 0),
                COUNT(*)::bigint,
                COUNT(*) FILTER (
                    WHERE order_code LIKE 'SIM-%'
                )::bigint
            FROM retail_v1.orders
            """
        )
        (
            minimum_id,
            maximum_id,
            row_count,
            simulated_count,
        ) = cursor.fetchone()

        if int(simulated_count) != int(row_count):
            raise RuntimeError(
                "Database có đơn không phải dữ liệu "
                "SIM; từ chối phân phố lại"
            )

        cursor.execute(
            """
            SELECT COUNT(*)::integer
            FROM retail_v1.stores
            WHERE id BETWEEN 1 AND %s
            """,
            (RETAIL_STORE_COUNT,),
        )
        store_count = int(cursor.fetchone()[0])

        if store_count != RETAIL_STORE_COUNT:
            raise RuntimeError(
                "Thiếu danh mục cửa hàng 1.."
                f"{RETAIL_STORE_COUNT}"
            )

        cursor.execute(
            """
            SELECT COUNT(*)::integer
            FROM retail_v1.employees AS e
            WHERE e.id BETWEEN 1 AND %s
              AND e.store_id = (
                  (e.id - 1) / 2
              ) + 1
            """,
            (RETAIL_STORE_COUNT * 2,),
        )
        mapped_employees = int(
            cursor.fetchone()[0]
        )

        if mapped_employees != RETAIL_STORE_COUNT * 2:
            raise RuntimeError(
                "Danh mục nhân viên 1..28 không "
                "khớp cửa hàng; từ chối repair"
            )

    return (
        int(minimum_id),
        int(maximum_id),
        int(row_count),
    )


def repair_batch(
    connection: psycopg.Connection[object],
    *,
    first_id: int,
    last_id: int,
) -> int:
    with connection.cursor() as cursor:
        cursor.execute(
            "SET LOCAL statement_timeout = 0"
        )
        cursor.execute(
            "SET LOCAL synchronous_commit = off"
        )
        target_store_sql = store_id_case_sql(
            "id"
        )
        cursor.execute(
            f"""
            WITH target AS (
                SELECT
                    id,
                    ({target_store_sql})::bigint
                        AS target_store_id
                FROM retail_v1.orders
                WHERE id BETWEEN %s AND %s
            ), updated AS (
                UPDATE retail_v1.orders AS o
                SET
                    store_id = t.target_store_id,
                    employee_id = (
                        (t.target_store_id - 1) * 2
                        + 1
                        + MOD(o.id, 2)
                    )::bigint,
                    updated_at = CURRENT_TIMESTAMP
                FROM target AS t
                WHERE o.id = t.id
                  AND (
                      o.store_id IS DISTINCT FROM
                          t.target_store_id
                      OR o.employee_id IS DISTINCT FROM (
                          (t.target_store_id - 1) * 2
                          + 1
                          + MOD(o.id, 2)
                      )::bigint
                  )
                RETURNING o.id
            )
            SELECT COUNT(*)::bigint
            FROM updated
            """,
            (
                first_id,
                last_id,
            ),
        )
        updated_rows = int(
            cursor.fetchone()[0]
        )

    connection.commit()
    return updated_rows


def validate_repair(
    connection: psycopg.Connection[object],
) -> None:
    distribution = read_distribution(
        connection
    )

    if len(distribution) != RETAIL_STORE_COUNT:
        raise RuntimeError(
            "Sau repair, orders chưa phân bổ đủ "
            f"{RETAIL_STORE_COUNT} cửa hàng"
        )

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT COUNT(*)::bigint
            FROM retail_v1.orders AS o
            JOIN retail_v1.employees AS e
                ON e.id = o.employee_id
            WHERE e.store_id <> o.store_id
            """
        )
        invalid_employee_store = int(
            cursor.fetchone()[0]
        )

    if invalid_employee_store:
        raise RuntimeError(
            f"Có {invalid_employee_store:,} đơn gắn "
            "nhân viên sai cửa hàng"
        )


def repair_database(
    connection: psycopg.Connection[object],
    *,
    minimum_id: int,
    maximum_id: int,
    batch_size: int,
) -> int:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_try_advisory_lock(%s)",
            (ADVISORY_LOCK_ID,),
        )
        if not cursor.fetchone()[0]:
            raise RuntimeError(
                "Một tiến trình repair khác đang chạy"
            )

    updated_total = 0

    try:
        first_id = minimum_id
        while first_id <= maximum_id:
            last_id = min(
                first_id + batch_size - 1,
                maximum_id,
            )
            updated_rows = repair_batch(
                connection,
                first_id=first_id,
                last_id=last_id,
            )
            updated_total += updated_rows
            print(
                f"[OK] Orders {first_id:,}-{last_id:,}: "
                f"updated {updated_rows:,}"
            )
            first_id = last_id + 1

        with connection.cursor() as cursor:
            cursor.execute(
                "ANALYZE retail_v1.orders"
            )
        connection.commit()

        validate_repair(connection)
        return updated_total
    finally:
        connection.rollback()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_unlock(%s)",
                (ADVISORY_LOCK_ID,),
            )
        connection.commit()


def main() -> None:
    configure_console()
    args = parse_args()
    validate_args(args)

    password = os.getenv("PGPASSWORD") or getpass(
        f"Password for {args.admin_user}@"
        f"{args.host}:{args.port}: "
    )

    with psycopg.connect(
        host=args.host,
        port=args.port,
        dbname=args.database,
        user=args.admin_user,
        password=password,
        connect_timeout=10,
    ) as connection:
        minimum_id, maximum_id, row_count = (
            validate_source(
                connection,
                args.database,
            )
        )

        print("Retail V1 store distribution repair:")
        print(
            f"  Primary: {args.host}:{args.port}/"
            f"{args.database}"
        )
        print(f"  Orders: {row_count:,}")
        print(
            f"  ID range: {minimum_id:,}-"
            f"{maximum_id:,}"
        )
        print(f"  Batch size: {args.batch_size:,}")
        print()

        print_distribution(
            "Current distribution:",
            read_distribution(connection),
        )
        print()
        print_distribution(
            "Expected distribution after repair:",
            read_expected_distribution(
                connection
            ),
        )

        if not args.apply:
            print(
                "\nDry run OK. Chưa có dữ liệu "
                "nào bị thay đổi."
            )
            return

        updated_rows = repair_database(
            connection,
            minimum_id=minimum_id,
            maximum_id=maximum_id,
            batch_size=args.batch_size,
        )

        print()
        print_distribution(
            "Final distribution:",
            read_distribution(connection),
        )
        print("\nRetail V1 store repair OK")
        print(
            f"Updated rows: {updated_rows:,}"
        )


if __name__ == "__main__":
    main()
