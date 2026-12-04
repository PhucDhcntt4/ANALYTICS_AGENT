"""Sinh thêm dữ liệu bán hàng giả lập cho database analytics_demo.

Script chỉ ghi vào schema demo_raw bằng tài khoản quản trị. Các ID được đặt trong
vùng riêng và câu lệnh INSERT dùng ON CONFLICT DO NOTHING, vì vậy có thể chạy lại
mà không làm nhân đôi hoặc thay đổi các record demo gốc.
"""

from __future__ import annotations

import argparse
import random
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from getpass import getpass
from itertools import islice
from typing import Iterable, Iterator, Sequence, TypeVar
from zoneinfo import ZoneInfo

import psycopg


STORE_ID_START = 1_000
PRODUCT_ID_START = 10_000
ORDER_ID_START = 1_000_000
ORDER_ITEM_ID_START = 10_000_000
TIMEZONE = ZoneInfo("Asia/Ho_Chi_Minh")
T = TypeVar("T")


@dataclass(frozen=True)
class GeneratedData:
    stores: list[tuple[int, str]]
    products: list[tuple[int, str, str]]
    orders: list[tuple[int, int, datetime, Decimal, str]]
    order_items: list[tuple[int, int, int, Decimal, Decimal]]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sinh dữ liệu giả lập lớn hơn cho analytics_demo"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5433)
    parser.add_argument("--database", default="analytics_demo")
    parser.add_argument("--admin-user", default="postgres")
    parser.add_argument("--stores", type=int, default=10)
    parser.add_argument("--products", type=int, default=200)
    parser.add_argument("--orders", type=int, default=10_000)
    parser.add_argument("--start-date", type=date.fromisoformat, default=date(2025, 1, 1))
    parser.add_argument("--end-date", type=date.fromisoformat, default=date(2026, 11, 1))
    parser.add_argument("--seed", type=int, default=20261106)
    return parser.parse_args()


def validate_args(args: argparse.Namespace) -> None:
    if not 1 <= args.port <= 65_535:
        raise ValueError("Port PostgreSQL không hợp lệ")
    if not 1 <= args.stores <= 1_000:
        raise ValueError("--stores phải nằm trong khoảng 1..1000")
    if not 5 <= args.products <= 10_000:
        raise ValueError("--products phải nằm trong khoảng 5..10000")
    if not 1 <= args.orders <= 1_000_000:
        raise ValueError("--orders phải nằm trong khoảng 1..1000000")
    if args.start_date >= args.end_date:
        raise ValueError("--start-date phải nhỏ hơn --end-date")


def batched(values: Iterable[T], size: int) -> Iterator[list[T]]:
    iterator = iter(values)
    while batch := list(islice(iterator, size)):
        yield batch


def generate_data(
    *,
    store_count: int,
    product_count: int,
    order_count: int,
    start_date: date,
    end_date: date,
    seed: int,
) -> GeneratedData:
    """Tạo dữ liệu xác định được từ seed mà không truy cập database."""

    randomizer = random.Random(seed)
    stores = [
        (STORE_ID_START + index, f"Cửa hàng Demo {index + 1:02d}")
        for index in range(store_count)
    ]

    price_steps = (
        50_000,
        75_000,
        100_000,
        150_000,
        200_000,
        250_000,
        350_000,
        500_000,
        750_000,
        1_000_000,
        1_500_000,
        2_000_000,
    )
    products: list[tuple[int, str, str]] = []
    product_prices: dict[int, Decimal] = {}
    for index in range(product_count):
        product_id = PRODUCT_ID_START + index
        category_number = index % 12 + 1
        products.append(
            (
                product_id,
                f"Sản phẩm Demo {index + 1:03d}",
                f"Danh mục {category_number:02d}",
            )
        )
        product_prices[product_id] = Decimal(price_steps[index % len(price_steps)])

    start_at = datetime.combine(start_date, time.min, tzinfo=TIMEZONE)
    end_at = datetime.combine(end_date, time.min, tzinfo=TIMEZONE)
    total_seconds = int((end_at - start_at).total_seconds())
    store_ids = [row[0] for row in stores]
    product_ids = [row[0] for row in products]
    orders: list[tuple[int, int, datetime, Decimal, str]] = []
    order_items: list[tuple[int, int, int, Decimal, Decimal]] = []
    next_item_id = ORDER_ITEM_ID_START

    for index in range(order_count):
        order_id = ORDER_ID_START + index
        store_id = randomizer.choice(store_ids)
        ordered_at = start_at + timedelta(seconds=randomizer.randrange(total_seconds))
        state = "paid" if randomizer.random() < 0.88 else "cancelled"
        line_count = randomizer.randint(1, min(5, product_count))
        selected_products = randomizer.sample(product_ids, line_count)
        amount_total = Decimal("0")

        for product_id in selected_products:
            quantity = Decimal(randomizer.randint(1, 5))
            unit_price = product_prices[product_id]
            amount_total += quantity * unit_price
            order_items.append(
                (next_item_id, order_id, product_id, quantity, unit_price)
            )
            next_item_id += 1

        orders.append((order_id, store_id, ordered_at, amount_total, state))

    return GeneratedData(
        stores=stores,
        products=products,
        orders=orders,
        order_items=order_items,
    )


def insert_batches(
    cursor: psycopg.Cursor[object],
    statement: str,
    rows: Sequence[tuple[object, ...]],
    *,
    batch_size: int = 1_000,
) -> None:
    for batch in batched(rows, batch_size):
        cursor.executemany(statement, batch)


def seed_database(args: argparse.Namespace, password: str) -> GeneratedData:
    data = generate_data(
        store_count=args.stores,
        product_count=args.products,
        order_count=args.orders,
        start_date=args.start_date,
        end_date=args.end_date,
        seed=args.seed,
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
            insert_batches(
                cursor,
                """
                INSERT INTO demo_raw.stores (id, store_name)
                VALUES (%s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                data.stores,
            )
            insert_batches(
                cursor,
                """
                INSERT INTO demo_raw.products (id, product_name, category_name)
                VALUES (%s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                data.products,
            )
            insert_batches(
                cursor,
                """
                INSERT INTO demo_raw.orders
                    (id, location_id, date_order, amount_total, state)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                data.orders,
            )
            insert_batches(
                cursor,
                """
                INSERT INTO demo_raw.order_items
                    (id, order_id, product_id, qty, price_unit)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                data.order_items,
            )
        connection.commit()

    return data


def read_counts(args: argparse.Namespace, password: str) -> dict[str, int]:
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
                """
                SELECT
                    (SELECT COUNT(*) FROM demo_raw.stores),
                    (SELECT COUNT(*) FROM demo_raw.products),
                    (SELECT COUNT(*) FROM demo_raw.orders),
                    (SELECT COUNT(*) FROM demo_raw.order_items)
                """
            )
            stores, products, orders, order_items = cursor.fetchone()
    return {
        "stores": stores,
        "products": products,
        "orders": orders,
        "order_items": order_items,
    }


def configure_console() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")


def main() -> None:
    configure_console()
    args = parse_args()
    validate_args(args)
    password = getpass(
        f"Password quản trị cho {args.admin_user}@{args.host}:{args.port}: "
    )

    generated = seed_database(args, password)
    counts = read_counts(args, password)

    print("\nĐã sinh dữ liệu demo:")
    print(f"  Cửa hàng mới theo cấu hình: {len(generated.stores):,}")
    print(f"  Sản phẩm mới theo cấu hình: {len(generated.products):,}")
    print(f"  Đơn hàng mới theo cấu hình: {len(generated.orders):,}")
    print(f"  Dòng sản phẩm mới theo cấu hình: {len(generated.order_items):,}")
    print("\nTổng record hiện có trong database:")
    print(f"  stores: {counts['stores']:,}")
    print(f"  products: {counts['products']:,}")
    print(f"  orders: {counts['orders']:,}")
    print(f"  order_items: {counts['order_items']:,}")
    print("\nHoàn tất. Script không xóa hoặc sửa dữ liệu demo gốc.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, psycopg.Error) as exc:
        print(f"\n[ERROR] {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
