import csv
import random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# Quy mô dữ liệu
CUSTOMER_COUNT = 2_000
ORDER_ITEM_COUNT = 7_000_000
SEED = 20261127

# Ngày kết thúc là exclusive, vì vậy dữ liệu có thể đến hết 26/11/2026.
START_DATE = datetime(2020, 1, 1)
END_DATE_EXCLUSIVE = datetime(2026, 11, 27)

# Tỷ trọng số đơn theo năm; có thể điều chỉnh để tạo xu hướng doanh thu khác.
YEAR_WEIGHTS = {
    2020: 6,
    2021: 8,
    2022: 11,
    2023: 14,
    2024: 17,
    2025: 21,
    2026: 23,
}

# 70% POS, 30% Facebook.
POS_SHARE = 0.70

OUTPUT_DIR = Path("data_lake/temporary/bigquery_test_data")
CUSTOMERS_FILE = OUTPUT_DIR / "customers.csv"
ORDER_ITEMS_FILE = OUTPUT_DIR / "order_items.csv"

CUSTOMER_COLUMNS = [
    "id",
    "phone",
    "loai_khach",
    "gioi_tinh",
    "ngay_sinh",
    "ngay_tao_khach",
    "tinh_thanh",
    "tinh_thanh_moi",
    "synced_at",
]

# Thứ tự cột khớp chính xác với bảng BigQuery data_analytics.order_items.
# id là FK khách hàng; line_id là mã duy nhất của dòng sản phẩm.
ORDER_ITEM_COLUMNS = [
    "id",
    "ma_don",
    "order_source",
    "order_id",
    "line_id",
    "ngay_gio_don",
    "kenh",
    "cua_hang",
    "loai_don",
    "ma_don_goc",
    "ma_voucher",
    "ma_bien_the",
    "SKU",
    "size",
    "mau",
    "qty",
    "gia_ban",
    "thanh_tien",
    "la_qua_tang",
    "la_dich_vu",
    "brand",
    "category",
    "parent_category",
    "chat_lieu",
    "nha_cung_cap",
    "ngay_tao_sp",
    "ngay_ra_mat",
    "synced_at",
]

PROVINCES = [
    "Hà Nội",
    "TP Hồ Chí Minh",
    "Đà Nẵng",
    "Hải Phòng",
    "Cần Thơ",
    "Bình Dương",
    "Đồng Nai",
    "Khánh Hòa",
    "Nghệ An",
    "Quảng Ninh",
    "Lâm Đồng",
    "Thừa Thiên Huế",
]

STORES = [
    "Kho 222",
    "Kho 229",
    "Kho 238",
    "Kho 24",
    "Kho 2527 CMTT",
    "Kho 284 XVNT",
    "Kho 4547-2527",
    "Kho 516",
    "Kho Aeon Bình Tân",
    "Kho Pearl Plaza",
    "Kho Quang Trung",
    "Kho Sale",
    "Kho ThiSo Mall",
    "Kho Trường Chinh",
    "Kho Vạn Hạnh",
]

BRANDS = ["ZUCIA", "ĐÔNG HẢI", "ZUCIANI"]

CATEGORIES = [
    ("GIAY BUP BE (WGU)", "GIAY DEP NU"),
    ("DEP QUAI (MDQ)", "GIAY DEP NAM"),
    ("GIAY TAY (MGT)", "GIAY DEP NAM"),
    ("GIAY CAO GOT", "GIAY DEP NU"),
    ("TUI XACH NU", "PHU KIEN NU"),
    ("DICH VU", "All"),
    ("GIFT", "All"),
]

SIZES = ["35", "36", "37", "38", "39", "40", "41", "42", None]
COLORS = ["Đen", "Trắng", "Xanh", "Đỏ", "Be", "Nâu"]
MATERIALS = ["Leather", "Microfiber (da vi sợi)", "Da tổng hợp", None]
SUPPLIERS = ["RIXI", "Red Dragonfly", "Út (Giày)", "Đông Hải"]


def random_datetime(
    rng: random.Random,
    start: datetime,
    end_exclusive: datetime,
) -> datetime:
    seconds = int((end_exclusive - start).total_seconds())
    if seconds <= 0:
        return start
    return start + timedelta(seconds=rng.randrange(seconds))


def generate_customers(
    rng: random.Random,
    synced_at: str,
) -> dict[int, datetime]:
    """Tạo CSV khách hàng và trả về ngày đăng ký theo ID."""

    created_at_by_customer: dict[int, datetime] = {}
    birth_start = date(1970, 1, 1)
    birth_end = date(2008, 1, 1)

    with CUSTOMERS_FILE.open("w", encoding="utf-8", newline="") as file:
        output = csv.writer(file)
        output.writerow(CUSTOMER_COLUMNS)

        for customer_id in range(1, CUSTOMER_COUNT + 1):
            registered_at = random_datetime(
                rng,
                START_DATE,
                END_DATE_EXCLUSIVE,
            )
            birth_date = birth_start + timedelta(
                days=rng.randrange((birth_end - birth_start).days)
            )
            province = rng.choice(PROVINCES)

            output.writerow([
                customer_id,
                f"SAMPLE-{customer_id:05d}",
                rng.choices(["customer", "employee"], weights=[95, 5], k=1)[0],
                rng.choice(["nam", "nu"]),
                birth_date.isoformat(),
                registered_at.strftime("%Y-%m-%d %H:%M:%S"),
                province,
                province,
                synced_at,
            ])

            created_at_by_customer[customer_id] = registered_at

    return created_at_by_customer


def choose_order_datetime(
    rng: random.Random,
    registered_at: datetime,
) -> datetime:
    """Chọn ngày đơn sau ngày đăng ký khách hàng."""

    options = []

    for year, weight in YEAR_WEIGHTS.items():
        year_start = datetime(year, 1, 1)
        year_end = datetime(year + 1, 1, 1)

        start = max(START_DATE, registered_at, year_start)
        end = min(END_DATE_EXCLUSIVE, year_end)

        if start < end:
            options.append((start, end, weight))

    if not options:
        raise RuntimeError("Không tìm được khoảng ngày hợp lệ cho đơn hàng.")

    start, end, _weight = rng.choices(
        options,
        weights=[option[2] for option in options],
        k=1,
    )[0]

    return random_datetime(rng, start, end)


def generate_order_items(
    rng: random.Random,
    created_at_by_customer: dict[int, datetime],
    synced_at: str,
) -> int:
    """Tạo đúng ORDER_ITEM_COUNT dòng, ghi lần lượt ra CSV để tiết kiệm RAM."""

    item_id = 0
    order_id = 0
    report_every = 25_000 if ORDER_ITEM_COUNT <= 500_000 else 500_000
    next_report = report_every

    product_created_at = "2019-01-01 08:00:00"
    product_release_date = "2019-12-01"

    with ORDER_ITEMS_FILE.open("w", encoding="utf-8", newline="") as file:
        output = csv.writer(file)
        output.writerow(ORDER_ITEM_COLUMNS)

        while item_id < ORDER_ITEM_COUNT:
            order_id += 1
            line_count = min(
                rng.randint(1, 5),
                ORDER_ITEM_COUNT - item_id,
            )

            customer_id = rng.randint(1, CUSTOMER_COUNT)
            order_datetime = choose_order_datetime(
                rng,
                created_at_by_customer[customer_id],
            )
            order_year = order_datetime.year

            if rng.random() < POS_SHARE:
                order_source = "pos"
                channel = "Offline"
                store_name = rng.choice(STORES)
            else:
                order_source = "sale"
                channel = "Online"
                store_name = "FACEBOOK (SO)"

            order_type = rng.choices(
                ["Bán", "Đổi", "Trả đặt"],
                weights=[85, 10, 5],
                k=1,
            )[0]
            original_order_code = (
                f"ORD-{rng.randint(1, order_id - 1):09d}"
                if order_type == "Đổi" and order_id > 1
                else ""
            )

            order_code = f"ORD-{order_id:09d}"
            voucher_code = (
                f"VC-{order_year}-{rng.randint(1, 50):03d}"
                if rng.random() < 0.12
                else ""
            )

            for _line_number in range(1, line_count + 1):
                item_id += 1

                product_id = rng.randint(1, 200)
                category, parent_category = CATEGORIES[
                    (product_id - 1) % len(CATEGORIES)
                ]
                brand = rng.choice(BRANDS)
                sku = f"SKU-{product_id:04d}"

                qty = rng.randint(1, 5)
                if order_type == "Đổi" and _line_number == 1:
                    qty = -qty

                # Giá tăng nhẹ theo năm để có biến động khi so sánh doanh thu.
                base_price = rng.randint(100, 3_000) * 1_000
                year_factor = 1 + 0.035 * (order_year - 2020)
                price_unit = int(round(base_price * year_factor / 1_000) * 1_000)
                line_amount = qty * price_unit

                is_gift = category == "GIFT" or rng.random() < 0.01
                is_service = category == "DICH VU"
                color = rng.choice(COLORS)
                size = rng.choice(SIZES)
                material = rng.choice(MATERIALS)
                supplier = rng.choice(SUPPLIERS)

                row = [
                    customer_id,
                    order_code,
                    order_source,
                    order_id,
                    item_id,
                    order_datetime.strftime("%Y-%m-%d %H:%M:%S"),
                    channel,
                    store_name,
                    order_type,
                    original_order_code,
                    voucher_code,
                    product_id,
                    sku,
                    size,
                    color,
                    qty,
                    f"{price_unit:.2f}",
                    f"{line_amount:.2f}",
                    "TRUE" if is_gift else "FALSE",
                    "TRUE" if is_service else "FALSE",
                    brand,
                    category,
                    parent_category,
                    material,
                    supplier,
                    product_created_at,
                    product_release_date,
                    synced_at,
                ]
                if len(row) != len(ORDER_ITEM_COLUMNS):
                    raise RuntimeError(
                        "Số giá trị order_items không khớp schema: "
                        f"expected={len(ORDER_ITEM_COLUMNS)}, actual={len(row)}"
                    )
                output.writerow(row)

            if item_id >= next_report:
                print(f"Generated {item_id:,}/{ORDER_ITEM_COUNT:,} order-item rows")
                next_report += report_every

    return order_id


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    rng = random.Random(SEED)
    synced_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    print("Generating customers...")
    created_at_by_customer = generate_customers(rng, synced_at)
    print(f"Customers: {len(created_at_by_customer):,}")
    print(f"File: {CUSTOMERS_FILE}")

    print("Generating order items...")
    order_count = generate_order_items(rng, created_at_by_customer, synced_at)
    print(f"Order-item rows: {ORDER_ITEM_COUNT:,}")
    print(f"Distinct orders: {order_count:,}")
    print(f"File: {ORDER_ITEMS_FILE}")
    print(f"File size: {ORDER_ITEMS_FILE.stat().st_size / (1024**3):.2f} GiB")
    print("Generation complete.")


if __name__ == "__main__":
    main()
