"""Generate deterministic large retail data for the retail_v1 schema.

The generator writes only to PostgreSQL primary. It creates small dimensions first,
then inserts orders and order items in set-based chunks. A fixed target plan can be
resumed safely because simulated order IDs are contiguous and deterministic.
"""

from __future__ import annotations

import argparse
import calendar
import math
import os
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_FLOOR
from getpass import getpass
from typing import Iterable
from zoneinfo import ZoneInfo

import psycopg

from scripts.retail_v1_distribution import (
    RETAIL_STORE_COUNT,
    simulated_employee_id,
    simulated_store_id,
    store_id_case_sql,
)


TIMEZONE = ZoneInfo("Asia/Ho_Chi_Minh")
ADVISORY_LOCK_ID = 2_026_111_601
DEFAULT_END_DATE = date.today()

# Tet and year-end periods are intentionally stronger to make monthly analysis useful.
MONTH_VOLUME_FACTORS = (
    Decimal("0.88"),
    Decimal("1.18"),
    Decimal("0.91"),
    Decimal("0.94"),
    Decimal("0.98"),
    Decimal("1.02"),
    Decimal("1.05"),
    Decimal("1.08"),
    Decimal("1.12"),
    Decimal("1.18"),
    Decimal("1.30"),
    Decimal("1.48"),
)
MONTH_PRICE_FACTORS = (
    Decimal("1.00"),
    Decimal("1.04"),
    Decimal("0.99"),
    Decimal("1.00"),
    Decimal("1.00"),
    Decimal("1.01"),
    Decimal("1.01"),
    Decimal("1.02"),
    Decimal("1.02"),
    Decimal("1.03"),
    Decimal("1.05"),
    Decimal("1.08"),
)


@dataclass(frozen=True)
class MonthPlan:
    month_start: date
    month_end: date
    order_count: int
    first_order_id: int
    last_order_id: int
    volume_weight: Decimal
    price_multiplier: Decimal


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Seed large deterministic data into retail_v1 on PostgreSQL primary."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5433)
    parser.add_argument("--database", default="retail_analytics_v1")
    parser.add_argument("--admin-user", default="postgres")
    parser.add_argument("--orders", type=int, default=5_000_000)
    parser.add_argument("--customers", type=int, default=300_000)
    parser.add_argument("--products", type=int, default=200)
    parser.add_argument("--stores", type=int, default=14)
    parser.add_argument("--employees", type=int, default=30)
    parser.add_argument("--start-date", type=date.fromisoformat, default=date(2020, 1, 1))
    parser.add_argument("--end-date", type=date.fromisoformat, default=DEFAULT_END_DATE)
    parser.add_argument("--chunk-size", type=int, default=100_000)
    parser.add_argument(
        "--max-new-orders",
        type=int,
        help="Stop after this many new orders; use --resume later with the same plan.",
    )
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--apply", action="store_true")
    return parser.parse_args()


def validate_args(args: argparse.Namespace) -> None:
    if args.port != 5433:
        raise ValueError("The seed script must target PostgreSQL primary port 5433")
    if not 1 <= args.orders <= 100_000_000:
        raise ValueError("--orders must be between 1 and 100,000,000")
    if not 1 <= args.customers <= 5_000_000:
        raise ValueError("--customers must be between 1 and 5,000,000")
    if not 1 <= args.products <= 100_000:
        raise ValueError("--products must be between 1 and 100,000")
    if args.stores != RETAIL_STORE_COUNT:
        raise ValueError("V1 seed requires exactly 14 stores")
    if args.employees != 30:
        raise ValueError("V1 seed requires exactly 30 employees")
    if args.start_date > args.end_date:
        raise ValueError("--start-date must not be after --end-date")
    if not 10_000 <= args.chunk_size <= 500_000:
        raise ValueError("--chunk-size must be between 10,000 and 500,000")
    if args.max_new_orders is not None and args.max_new_orders < 1:
        raise ValueError("--max-new-orders must be positive")


def next_month(value: date) -> date:
    if value.month == 12:
        return date(value.year + 1, 1, 1)
    return date(value.year, value.month + 1, 1)


def month_ranges(start_date: date, end_date: date) -> list[tuple[date, date]]:
    ranges: list[tuple[date, date]] = []
    cursor = date(start_date.year, start_date.month, 1)
    exclusive_end = end_date + timedelta(days=1)
    while cursor < exclusive_end:
        range_start = max(cursor, start_date)
        range_end = min(next_month(cursor), exclusive_end)
        ranges.append((range_start, range_end))
        cursor = next_month(cursor)
    return ranges


def allocate_orders(total_orders: int, weights: list[Decimal]) -> list[int]:
    weight_sum = sum(weights, Decimal("0"))
    exact = [Decimal(total_orders) * weight / weight_sum for weight in weights]
    allocated = [int(value.to_integral_value(rounding=ROUND_FLOOR)) for value in exact]
    remainder = total_orders - sum(allocated)
    order = sorted(
        range(len(weights)),
        key=lambda index: (exact[index] - Decimal(allocated[index]), -index),
        reverse=True,
    )
    for index in order[:remainder]:
        allocated[index] += 1
    return allocated


def build_month_plan(
    *, total_orders: int, start_date: date, end_date: date
) -> list[MonthPlan]:
    ranges = month_ranges(start_date, end_date)
    weights: list[Decimal] = []
    for range_start, range_end in ranges:
        full_days = calendar.monthrange(range_start.year, range_start.month)[1]
        covered_days = (range_end - range_start).days
        coverage = Decimal(covered_days) / Decimal(full_days)
        year_index = range_start.year - start_date.year
        year_growth = Decimal("1") + Decimal("0.16") * Decimal(year_index)
        weights.append(
            year_growth * MONTH_VOLUME_FACTORS[range_start.month - 1] * coverage
        )

    counts = allocate_orders(total_orders, weights)
    plans: list[MonthPlan] = []
    next_order_id = 1
    for (range_start, range_end), count, weight in zip(ranges, counts, weights):
        first_id = next_order_id
        last_id = first_id + count - 1
        year_index = range_start.year - start_date.year
        price_growth = Decimal("1") + Decimal("0.035") * Decimal(year_index)
        plans.append(
            MonthPlan(
                month_start=range_start,
                month_end=range_end,
                order_count=count,
                first_order_id=first_id,
                last_order_id=last_id,
                volume_weight=weight,
                price_multiplier=(
                    price_growth * MONTH_PRICE_FACTORS[range_start.month - 1]
                ).quantize(Decimal("0.0001")),
            )
        )
        next_order_id = last_id + 1
    return plans


def configure_console() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")


def print_plan(args: argparse.Namespace, plan: list[MonthPlan]) -> None:
    estimated_items = args.orders * 3
    scale = Decimal(args.orders) / Decimal(5_000_000)
    minimum_node_gb = max(2, math.ceil(Decimal("7") * scale))
    maximum_node_gb = max(4, math.ceil(Decimal("12") * scale))
    recommended_free_gb = max(30, maximum_node_gb * 2 + 20)
    print("Retail V1 seed plan:")
    print(f"  Database: {args.database} on {args.host}:{args.port}")
    print(f"  Period: {args.start_date} -> {args.end_date}")
    print(f"  Stores: {args.stores}")
    print("  Customer sources: Facebook, Website")
    print(f"  Employees: {args.employees}")
    print(f"  Products: {args.products}")
    print(f"  Customers: {args.customers:,}")
    print(f"  Orders: {args.orders:,}")
    print(f"  Estimated order items: {estimated_items:,}")
    print(f"  Months: {len(plan)}")
    print(f"  Chunk size: {args.chunk_size:,}")
    print(
        "  Expected storage: approximately "
        f"{minimum_node_gb}-{maximum_node_gb} GB per PostgreSQL node"
    )
    print(
        "  Recommended free space when primary and replica share one disk: "
        f"at least {recommended_free_gb} GB"
    )
    print("\nYear allocation:")
    by_year: dict[int, int] = {}
    for month in plan:
        by_year[month.month_start.year] = (
            by_year.get(month.month_start.year, 0) + month.order_count
        )
    for year, count in by_year.items():
        print(f"  - {year}: {count:,} orders")
    if not args.apply:
        print("\nDry run OK. No data was written. Add --apply to execute.")


def insert_dimensions(
    connection: psycopg.Connection[object], args: argparse.Namespace
) -> dict[str, int]:
    province_names = (
        "Hà Nội",
        "Hải Phòng",
        "Quảng Ninh",
        "Thanh Hóa",
        "Nghệ An",
        "Đà Nẵng",
        "Khánh Hòa",
        "Bình Định",
        "Đắk Lắk",
        "Bình Dương",
        "Đồng Nai",
        "Hồ Chí Minh",
        "Cần Thơ",
        "An Giang",
    )
    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO retail_v1.provinces
                (id, province_code, province_name, country_code)
            VALUES (%s, %s, %s, 'VN')
            ON CONFLICT (id) DO UPDATE SET
                province_code = EXCLUDED.province_code,
                province_name = EXCLUDED.province_name,
                updated_at = CURRENT_TIMESTAMP
            """,
            [
                (index, f"P{index:02d}", name)
                for index, name in enumerate(province_names, start=1)
            ],
        )
        cursor.executemany(
            """
            INSERT INTO retail_v1.stores
                (id, store_code, store_name, province_id, opened_at, status)
            VALUES (%s, %s, %s, %s, %s, 'active')
            ON CONFLICT (id) DO UPDATE SET
                store_code = EXCLUDED.store_code,
                store_name = EXCLUDED.store_name,
                province_id = EXCLUDED.province_id,
                updated_at = CURRENT_TIMESTAMP
            """,
            [
                (
                    index,
                    f"STORE-{index:02d}",
                    f"Cửa hàng {index:02d}",
                    index,
                    date(2015, 1, 1) + timedelta(days=index * 90),
                )
                for index in range(1, args.stores + 1)
            ],
        )
        cursor.executemany(
            """
            INSERT INTO retail_v1.employees
                (id, employee_code, full_name, store_id, province_id,
                 position_name, hire_date, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'active')
            ON CONFLICT (id) DO UPDATE SET
                employee_code = EXCLUDED.employee_code,
                full_name = EXCLUDED.full_name,
                store_id = EXCLUDED.store_id,
                updated_at = CURRENT_TIMESTAMP
            """,
            [
                (
                    index,
                    f"EMP-{index:03d}",
                    f"Nhân viên {index:03d}",
                    ((index - 1) // 2) + 1 if index <= 28 else index - 28,
                    ((index - 1) // 2) + 1 if index <= 28 else index - 28,
                    "Quản lý cửa hàng" if index <= 28 and index % 2 == 1 else "Nhân viên bán hàng",
                    date(2016, 1, 1) + timedelta(days=index * 30),
                )
                for index in range(1, args.employees + 1)
            ],
        )
        cursor.execute(
            """
            UPDATE retail_v1.stores AS s
            SET manager_id = e.id, updated_at = CURRENT_TIMESTAMP
            FROM retail_v1.employees AS e
            WHERE e.id = ((s.id - 1) * 2 + 1)
              AND s.manager_id IS DISTINCT FROM e.id
            """
        )
        cursor.executemany(
            """
            INSERT INTO retail_v1.customer_sources
                (id, source_code, source_name, description)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                source_code = EXCLUDED.source_code,
                source_name = EXCLUDED.source_name,
                description = EXCLUDED.description
            """,
            [
                (1, "FACEBOOK", "Facebook", "Customers acquired from Facebook"),
                (2, "WEBSITE", "Website", "Customers acquired from the website"),
            ],
        )
        cursor.executemany(
            """
            INSERT INTO retail_v1.categories
                (id, category_code, category_name)
            VALUES (%s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                category_code = EXCLUDED.category_code,
                category_name = EXCLUDED.category_name,
                updated_at = CURRENT_TIMESTAMP
            """,
            [
                (index, f"CAT-{index:02d}", f"Danh mục {index:02d}")
                for index in range(1, 15)
            ],
        )
        cursor.executemany(
            """
            INSERT INTO retail_v1.brands
                (id, brand_code, brand_name, country_code)
            VALUES (%s, %s, %s, 'VN')
            ON CONFLICT (id) DO UPDATE SET
                brand_code = EXCLUDED.brand_code,
                brand_name = EXCLUDED.brand_name
            """,
            [
                (index, f"BRAND-{index:02d}", f"Thương hiệu {index:02d}")
                for index in range(1, 21)
            ],
        )
        cursor.executemany(
            """
            INSERT INTO retail_v1.suppliers
                (id, supplier_code, supplier_name, province_id, status)
            VALUES (%s, %s, %s, %s, 'active')
            ON CONFLICT (id) DO UPDATE SET
                supplier_code = EXCLUDED.supplier_code,
                supplier_name = EXCLUDED.supplier_name,
                updated_at = CURRENT_TIMESTAMP
            """,
            [
                (
                    index,
                    f"SUP-{index:02d}",
                    f"Nhà cung cấp {index:02d}",
                    ((index - 1) % 14) + 1,
                )
                for index in range(1, 21)
            ],
        )
        cursor.executemany(
            """
            INSERT INTO retail_v1.products
                (id, sku, product_name, category_id, brand_id, supplier_id,
                 barcode, cost_price, sale_price, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'active')
            ON CONFLICT (id) DO UPDATE SET
                sku = EXCLUDED.sku,
                product_name = EXCLUDED.product_name,
                category_id = EXCLUDED.category_id,
                brand_id = EXCLUDED.brand_id,
                supplier_id = EXCLUDED.supplier_id,
                cost_price = EXCLUDED.cost_price,
                sale_price = EXCLUDED.sale_price,
                updated_at = CURRENT_TIMESTAMP
            """,
            [
                (
                    index,
                    f"SKU-{index:05d}",
                    f"Sản phẩm {index:05d}",
                    ((index - 1) % 14) + 1,
                    ((index - 1) % 20) + 1,
                    ((index * 7 - 1) % 20) + 1,
                    f"893{index:010d}",
                    Decimal(50_000 + (index % 20) * 25_000),
                    Decimal(75_000 + (index % 20) * 40_000),
                )
                for index in range(1, args.products + 1)
            ],
        )
        cursor.executemany(
            """
            INSERT INTO retail_v1.payment_methods
                (id, method_code, method_name, description)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                method_code = EXCLUDED.method_code,
                method_name = EXCLUDED.method_name,
                description = EXCLUDED.description
            """,
            [
                (1, "CASH", "Tiền mặt", "Thanh toán tiền mặt"),
                (2, "CARD", "Thẻ ngân hàng", "Thanh toán bằng thẻ ngân hàng"),
                (3, "BANK", "Chuyển khoản", "Chuyển khoản ngân hàng"),
                (4, "EWALLET", "Ví điện tử", "Thanh toán bằng ví điện tử"),
                (5, "COD", "Thanh toán khi nhận hàng", "Thu tiền khi giao hàng"),
            ],
        )
        cursor.execute(
            """
            INSERT INTO retail_v1.customers
                (id, customer_code, full_name, gender, birth_date, province_id,
                 customer_source_id, registered_store_id, status)
            SELECT
                n,
                'CUS-' || LPAD(n::text, 9, '0'),
                'Khách hàng ' || LPAD(n::text, 9, '0'),
                CASE MOD(n, 3) WHEN 0 THEN 'female' WHEN 1 THEN 'male' ELSE 'other' END,
                DATE '1970-01-01' + MOD(n * 37, 12000)::integer,
                1 + MOD(n * 5, 14),
                1 + MOD(n, 2),
                1 + MOD(n * 11, 14),
                'active'
            FROM generate_series(1, %s) AS generated(n)
            ON CONFLICT (id) DO NOTHING
            """,
            (args.customers,),
        )
    connection.commit()

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT state_code, id
            FROM retail_v1.order_states
            WHERE state_code IN ('paid', 'cancelled', 'exchanged')
            """
        )
        state_ids = {code: state_id for code, state_id in cursor.fetchall()}
    missing = {"paid", "cancelled", "exchanged"} - set(state_ids)
    if missing:
        raise RuntimeError(f"Missing required order states: {sorted(missing)}")
    return state_ids


def existing_simulated_orders(
    connection: psycopg.Connection[object], target_orders: int
) -> tuple[int, int]:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT COALESCE(MAX(id), 0), COUNT(*)
            FROM retail_v1.orders
            WHERE id BETWEEN 1 AND %s
              AND order_code LIKE 'SIM-%%'
            """,
            (target_orders,),
        )
        maximum_id, row_count = cursor.fetchone()
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM retail_v1.orders
            WHERE NOT (id BETWEEN 1 AND %s AND order_code LIKE 'SIM-%%')
            """,
            (target_orders,),
        )
        other_orders = cursor.fetchone()[0]
    if other_orders:
        raise RuntimeError(
            "retail_v1.orders contains non-simulated data; refusing to mix datasets"
        )
    if maximum_id != row_count:
        raise RuntimeError(
            "Simulated order IDs are not contiguous; cannot resume safely"
        )
    return int(maximum_id), int(row_count)


def create_order_chunk(
    connection: psycopg.Connection[object],
    *,
    first_id: int,
    last_id: int,
    month: MonthPlan,
    args: argparse.Namespace,
    state_ids: dict[str, int],
) -> tuple[int, int]:
    start_at = datetime.combine(month.month_start, time.min, tzinfo=TIMEZONE)
    end_at = datetime.combine(month.month_end, time.min, tzinfo=TIMEZONE)
    seconds = max(1, int((end_at - start_at).total_seconds()))
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL synchronous_commit = off")
        cursor.execute("SET LOCAL statement_timeout = 0")
        cursor.execute("SET LOCAL work_mem = '128MB'")
        target_store_sql = store_id_case_sql(
            "n"
        )
        cursor.execute(
            f"""
            CREATE TEMP TABLE seed_chunk_orders ON COMMIT DROP AS
            WITH generated AS (
                SELECT
                    n::bigint AS id,
                    ({target_store_sql})::bigint
                        AS store_id
                FROM generate_series(%s::bigint, %s::bigint) AS series(n)
            )
            SELECT
                id,
                'SIM-' || LPAD(id::text, 12, '0') AS order_code,
                (1 + MOD(id * 17, %s))::bigint AS customer_id,
                store_id,
                (((store_id - 1) * 2) + 1 + MOD(id, 2))::bigint AS employee_id,
                CASE
                    WHEN MOD(id * 37, 100) < 88 THEN %s::bigint
                    WHEN MOD(id * 37, 100) < 98 THEN %s::bigint
                    ELSE %s::bigint
                END AS order_state_id,
                (1 + MOD(id * 13, 5))::bigint AS payment_method_id,
                %s::timestamptz
                    + MOD(id * 104729, %s)::double precision
                      * INTERVAL '1 second' AS order_date
            FROM generated
            """,
            (
                first_id,
                last_id,
                args.customers,
                state_ids["paid"],
                state_ids["cancelled"],
                state_ids["exchanged"],
                start_at,
                seconds,
            ),
        )
        cursor.execute(
            """
            CREATE TEMP TABLE seed_chunk_items ON COMMIT DROP AS
            WITH line_base AS (
                SELECT
                    o.id AS order_id,
                    line.line_no,
                    (1 + MOD(o.id * 31 + line.line_no * 17, %s))::bigint AS product_id,
                    (1 + MOD(o.id + line.line_no * 3, 4))::numeric(18,3) AS quantity
                FROM seed_chunk_orders AS o
                CROSS JOIN LATERAL generate_series(
                    1,
                    (1 + MOD(o.id, 5))::integer
                ) AS line(line_no)
            ), priced AS (
                SELECT
                    b.order_id,
                    b.line_no,
                    b.product_id,
                    b.quantity,
                    ROUND(p.sale_price * %s::numeric, 2)::numeric(18,2) AS price_unit
                FROM line_base AS b
                JOIN retail_v1.products AS p ON p.id = b.product_id
            )
            SELECT
                ((order_id - 1) * 5 + line_no)::bigint AS id,
                order_id,
                product_id,
                quantity,
                price_unit,
                0::numeric(18,2) AS discount_amount,
                0::numeric(18,2) AS tax_amount,
                ROUND(quantity * price_unit, 2)::numeric(18,2) AS line_total
            FROM priced
            """,
            (args.products, month.price_multiplier),
        )
        cursor.execute(
            """
            INSERT INTO retail_v1.orders
                (id, order_code, customer_id, store_id, employee_id,
                 order_state_id, payment_method_id, order_date, subtotal,
                 discount_amount, tax_amount, shipping_amount, amount_total)
            SELECT
                o.id,
                o.order_code,
                o.customer_id,
                o.store_id,
                o.employee_id,
                o.order_state_id,
                o.payment_method_id,
                o.order_date,
                SUM(i.line_total)::numeric(18,2),
                0,
                0,
                0,
                SUM(i.line_total)::numeric(18,2)
            FROM seed_chunk_orders AS o
            JOIN seed_chunk_items AS i ON i.order_id = o.id
            GROUP BY
                o.id, o.order_code, o.customer_id, o.store_id, o.employee_id,
                o.order_state_id, o.payment_method_id, o.order_date
            ORDER BY o.id
            """
        )
        inserted_orders = cursor.rowcount
        cursor.execute(
            """
            INSERT INTO retail_v1.order_items
                (id, order_id, product_id, quantity, price_unit,
                 discount_amount, tax_amount, line_total)
            SELECT
                id, order_id, product_id, quantity, price_unit,
                discount_amount, tax_amount, line_total
            FROM seed_chunk_items
            ORDER BY id
            """
        )
        inserted_items = cursor.rowcount
    connection.commit()
    return inserted_orders, inserted_items


def relevant_months(
    plan: Iterable[MonthPlan], next_order_id: int
) -> Iterable[MonthPlan]:
    for month in plan:
        if month.order_count and month.last_order_id >= next_order_id:
            yield month


def advance_sequences(connection: psycopg.Connection[object]) -> None:
    tables = (
        "provinces",
        "stores",
        "employees",
        "customer_sources",
        "customers",
        "categories",
        "brands",
        "suppliers",
        "products",
        "order_states",
        "payment_methods",
        "orders",
        "order_items",
    )
    with connection.cursor() as cursor:
        for table in tables:
            cursor.execute(
                f"""
                SELECT setval(
                    pg_get_serial_sequence('retail_v1.{table}', 'id'),
                    GREATEST((SELECT COALESCE(MAX(id), 1) FROM retail_v1.{table}), 1),
                    true
                )
                """
            )
        cursor.execute("ANALYZE retail_v1.orders")
        cursor.execute("ANALYZE retail_v1.order_items")
    connection.commit()


def seed_database(args: argparse.Namespace, plan: list[MonthPlan]) -> None:
    password = os.getenv("PGPASSWORD") or getpass(
        f"Password for {args.admin_user}@{args.host}:{args.port}: "
    )
    with psycopg.connect(
        host=args.host,
        port=args.port,
        dbname=args.database,
        user=args.admin_user,
        password=password,
        connect_timeout=10,
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_is_in_recovery(), current_database(), inet_server_port()"
            )
            in_recovery, database_name, server_port = cursor.fetchone()
            if in_recovery or server_port != 5433:
                raise RuntimeError("Refusing to seed a replica or non-primary port")
            if database_name != args.database:
                raise RuntimeError("Connected to an unexpected database")
            cursor.execute("SELECT pg_try_advisory_lock(%s)", (ADVISORY_LOCK_ID,))
            if not cursor.fetchone()[0]:
                raise RuntimeError("Another retail seed process is already running")

        try:
            state_ids = insert_dimensions(connection, args)
            maximum_id, existing_count = existing_simulated_orders(
                connection, args.orders
            )
            if existing_count and not args.resume:
                raise RuntimeError(
                    f"Found {existing_count:,} simulated orders. Use --resume to continue."
                )
            if maximum_id >= args.orders:
                print("Target order count is already complete.")
                advance_sequences(connection)
                return

            next_order_id = maximum_id + 1
            remaining_run_limit = args.max_new_orders
            inserted_total_orders = 0
            inserted_total_items = 0
            print(f"Starting at simulated order ID {next_order_id:,}")

            for month in relevant_months(plan, next_order_id):
                chunk_start = max(next_order_id, month.first_order_id)
                while chunk_start <= month.last_order_id:
                    if remaining_run_limit is not None and remaining_run_limit <= 0:
                        break
                    chunk_end = min(
                        chunk_start + args.chunk_size - 1,
                        month.last_order_id,
                    )
                    if remaining_run_limit is not None:
                        chunk_end = min(
                            chunk_end,
                            chunk_start + remaining_run_limit - 1,
                        )
                    orders, items = create_order_chunk(
                        connection,
                        first_id=chunk_start,
                        last_id=chunk_end,
                        month=month,
                        args=args,
                        state_ids=state_ids,
                    )
                    inserted_total_orders += orders
                    inserted_total_items += items
                    if remaining_run_limit is not None:
                        remaining_run_limit -= orders
                    print(
                        f"[OK] {month.month_start:%Y-%m}: "
                        f"orders {chunk_start:,}-{chunk_end:,}; "
                        f"items {items:,}"
                    )
                    chunk_start = chunk_end + 1
                    next_order_id = chunk_start
                if remaining_run_limit is not None and remaining_run_limit <= 0:
                    break

            advance_sequences(connection)
            print("\nRetail V1 seed finished:")
            print(f"  New orders: {inserted_total_orders:,}")
            print(f"  New order items: {inserted_total_items:,}")
            print(f"  Last order ID: {next_order_id - 1:,}")
            if next_order_id <= args.orders:
                print("  Status: partial; rerun the same plan with --resume")
            else:
                print("  Status: complete")
        finally:
            connection.rollback()
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", (ADVISORY_LOCK_ID,))
            connection.commit()


def main() -> None:
    configure_console()
    args = parse_args()
    validate_args(args)
    plan = build_month_plan(
        total_orders=args.orders,
        start_date=args.start_date,
        end_date=args.end_date,
    )
    print_plan(args, plan)
    if args.apply:
        seed_database(args, plan)


if __name__ == "__main__":
    main()
