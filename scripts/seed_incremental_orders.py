"""Sinh đơn hàng mô phỏng nối tiếp dữ liệu hiện có trên PostgreSQL Primary."""

from __future__ import annotations

import argparse
import random
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from getpass import getpass
from zoneinfo import ZoneInfo

import psycopg


TIMEZONE = ZoneInfo("Asia/Ho_Chi_Minh")
ADVISORY_LOCK_ID = 2_026_111_301
PRICE_STEPS = tuple(
    Decimal(value)
    for value in (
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
)

OrderRow = tuple[int, int, datetime, Decimal, str]
OrderItemRow = tuple[int, int, int, Decimal, Decimal]


@dataclass(frozen=True)
class DailyBatch:
    day: date
    start_at: datetime
    end_at: datetime
    orders: list[OrderRow]
    order_items: list[OrderItemRow]
    next_order_id: int
    next_item_id: int


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Thêm đơn hàng mô phỏng theo từng ngày vào PostgreSQL Primary."
        )
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5433)
    parser.add_argument("--database", default="analytics_demo")
    parser.add_argument("--admin-user", default="postgres")
    parser.add_argument(
        "--start-date",
        type=date.fromisoformat,
        required=True,
        help="Ngày bắt đầu, ví dụ 2026-11-11.",
    )
    parser.add_argument(
        "--orders-per-day",
        type=int,
        default=5_000,
    )
    parser.add_argument(
        "--paid-rate",
        type=float,
        default=0.88,
        help="Xác suất đơn có trạng thái paid.",
    )
    parser.add_argument("--batch-size", type=int, default=1_000)
    parser.add_argument("--seed", type=int, default=20261113)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Thực sự ghi dữ liệu. Không có cờ này chỉ lập kế hoạch.",
    )
    return parser.parse_args()


def validate_args(args: argparse.Namespace) -> None:
    if not 1 <= args.port <= 65_535:
        raise ValueError("Port PostgreSQL không hợp lệ")
    if not 1 <= args.orders_per_day <= 1_000_000:
        raise ValueError("--orders-per-day phải nằm trong khoảng 1..1000000")
    if not 0.0 <= args.paid_rate <= 1.0:
        raise ValueError("--paid-rate phải nằm trong khoảng 0..1")
    if not 1 <= args.batch_size <= 10_000:
        raise ValueError("--batch-size phải nằm trong khoảng 1..10000")


def days_from_start(start_date: date, now: datetime) -> list[date]:
    local_now = now.astimezone(TIMEZONE)
    if start_date > local_now.date():
        raise ValueError("--start-date không được nằm trong tương lai")

    number_of_days = (local_now.date() - start_date).days + 1
    return [
        start_date + timedelta(days=offset)
        for offset in range(number_of_days)
    ]


def interval_for_day(day: date, now: datetime) -> tuple[datetime, datetime]:
    local_now = now.astimezone(TIMEZONE)
    start_at = datetime.combine(day, time.min, tzinfo=TIMEZONE)
    next_day = start_at + timedelta(days=1)
    end_at = min(next_day, local_now)

    if end_at <= start_at:
        raise ValueError(f"Ngày {day.isoformat()} chưa có khoảng thời gian hợp lệ")

    return start_at, end_at


def generate_daily_batch(
    *,
    day: date,
    now: datetime,
    orders_per_day: int,
    paid_rate: float,
    store_ids: list[int],
    product_ids: list[int],
    first_order_id: int,
    first_item_id: int,
    randomizer: random.Random,
) -> DailyBatch:
    """Sinh một ngày dữ liệu, bảo đảm tổng đơn bằng tổng các dòng hàng."""

    if not store_ids:
        raise ValueError("Không có cửa hàng để sinh dữ liệu")
    if not product_ids:
        raise ValueError("Không có sản phẩm để sinh dữ liệu")

    start_at, end_at = interval_for_day(day, now)
    total_seconds = max(1, int((end_at - start_at).total_seconds()))
    orders: list[OrderRow] = []
    order_items: list[OrderItemRow] = []
    next_order_id = first_order_id
    next_item_id = first_item_id

    for _ in range(orders_per_day):
        order_id = next_order_id
        next_order_id += 1
        store_id = randomizer.choice(store_ids)
        ordered_at = start_at + timedelta(
            seconds=randomizer.randrange(total_seconds)
        )
        state = "paid" if randomizer.random() < paid_rate else "cancelled"
        line_count = randomizer.randint(1, min(5, len(product_ids)))
        selected_products = randomizer.sample(product_ids, line_count)
        amount_total = Decimal("0")

        for product_id in selected_products:
            quantity = Decimal(randomizer.randint(1, 5))
            unit_price = randomizer.choice(PRICE_STEPS)
            amount_total += quantity * unit_price
            order_items.append(
                (
                    next_item_id,
                    order_id,
                    product_id,
                    quantity,
                    unit_price,
                )
            )
            next_item_id += 1

        orders.append(
            (
                order_id,
                store_id,
                ordered_at,
                amount_total,
                state,
            )
        )

    return DailyBatch(
        day=day,
        start_at=start_at,
        end_at=end_at,
        orders=orders,
        order_items=order_items,
        next_order_id=next_order_id,
        next_item_id=next_item_id,
    )


def insert_batch(
    cursor: psycopg.Cursor[object],
    batch: DailyBatch,
    batch_size: int,
) -> None:
    for offset in range(0, len(batch.orders), batch_size):
        order_chunk = batch.orders[offset : offset + batch_size]
        first_order_id = order_chunk[0][0]
        last_order_id = order_chunk[-1][0]
        item_chunk = [
            item
            for item in batch.order_items
            if first_order_id <= item[1] <= last_order_id
        ]

        cursor.executemany(
            """
            INSERT INTO demo_raw.orders
                (id, location_id, date_order, amount_total, state)
            VALUES (%s, %s, %s, %s, %s)
            """,
            order_chunk,
        )
        cursor.executemany(
            """
            INSERT INTO demo_raw.order_items
                (id, order_id, product_id, qty, price_unit)
            VALUES (%s, %s, %s, %s, %s)
            """,
            item_chunk,
        )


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
                    CURRENT_TIMESTAMP,
                    pg_is_in_recovery()
                """
            )
            database_now, is_replica = cursor.fetchone()
            if is_replica:
                raise RuntimeError(
                    "Script chỉ được ghi vào Primary; kết nối hiện tại là Replica"
                )

            cursor.execute("SELECT id FROM demo_raw.stores ORDER BY id")
            store_ids = [row[0] for row in cursor.fetchall()]
            cursor.execute("SELECT id FROM demo_raw.products ORDER BY id")
            product_ids = [row[0] for row in cursor.fetchall()]

            planned_days = days_from_start(args.start_date, database_now)
            print("Incremental seed plan:")
            print(f"  Primary: {args.host}:{args.port}/{args.database}")
            print(f"  Database now: {database_now.astimezone(TIMEZONE).isoformat()}")
            print(f"  Days: {len(planned_days)}")
            print(f"  Orders per day: {args.orders_per_day:,}")
            print(f"  Total orders: {len(planned_days) * args.orders_per_day:,}")
            print(f"  Paid rate: {args.paid_rate:.2%}")
            print(f"  Stores: {len(store_ids):,}")
            print(f"  Products: {len(product_ids):,}")

            if not args.apply:
                print("\nDry run OK. Chưa có dữ liệu nào được ghi.")
                return

            cursor.execute("SELECT pg_advisory_xact_lock(%s)", (ADVISORY_LOCK_ID,))
            cursor.execute("SELECT COALESCE(MAX(id), 0) FROM demo_raw.orders")
            next_order_id = cursor.fetchone()[0] + 1
            cursor.execute("SELECT COALESCE(MAX(id), 0) FROM demo_raw.order_items")
            next_item_id = cursor.fetchone()[0] + 1

            randomizer = random.Random(args.seed)
            total_orders = 0
            total_items = 0
            total_paid = 0
            total_cancelled = 0

            for day in planned_days:
                batch = generate_daily_batch(
                    day=day,
                    now=database_now,
                    orders_per_day=args.orders_per_day,
                    paid_rate=args.paid_rate,
                    store_ids=store_ids,
                    product_ids=product_ids,
                    first_order_id=next_order_id,
                    first_item_id=next_item_id,
                    randomizer=randomizer,
                )
                insert_batch(cursor, batch, args.batch_size)
                next_order_id = batch.next_order_id
                next_item_id = batch.next_item_id
                paid = sum(1 for row in batch.orders if row[4] == "paid")
                cancelled = len(batch.orders) - paid
                total_orders += len(batch.orders)
                total_items += len(batch.order_items)
                total_paid += paid
                total_cancelled += cancelled
                print(
                    f"  [OK] {day.isoformat()}: "
                    f"orders={len(batch.orders):,}, "
                    f"items={len(batch.order_items):,}, "
                    f"paid={paid:,}, cancelled={cancelled:,}"
                )

        connection.commit()

    print("\nIncremental seed completed:")
    print(f"  Orders inserted: {total_orders:,}")
    print(f"  Order items inserted: {total_items:,}")
    print(f"  Paid: {total_paid:,}")
    print(f"  Cancelled: {total_cancelled:,}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, psycopg.Error) as exc:
        print(f"\n[ERROR] {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
