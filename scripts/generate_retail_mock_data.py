import csv
import os
import random
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from itertools import accumulate
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CUSTOMER_COUNT = int(os.getenv("MOCK_CUSTOMER_COUNT", "2000"))
ORDER_ITEM_COUNT = int(os.getenv("MOCK_ORDER_ITEM_COUNT", "7000000"))
SEED = int(os.getenv("MOCK_RANDOM_SEED", "20261202"))

START_DATE = datetime(2020, 1, 1)
END_DATE_EXCLUSIVE = datetime(2026, 12, 1)
RECENT_PURCHASE_EXCLUSION_START = datetime(2026, 10, 1)
DORMANT_CUSTOMER_MODULUS = 5
YEAR_WEIGHTS = {
    2020: 6,
    2021: 8,
    2022: 11,
    2023: 14,
    2024: 17,
    2025: 21,
    2026: 23,
}

OUTPUT_DIR = Path(
    os.getenv(
        "MOCK_OUTPUT_DIR",
        ROOT / "data_lake" / "temporary" / "bigquery_test_data",
    )
)
CLASSIFICATION_VALUES_FILE = Path(
    os.getenv(
        "MOCK_CLASSIFICATION_VALUES_FILE",
        ROOT / "semantics" / "mock_classification_values.csv",
    )
)
CUSTOMERS_FILE = OUTPUT_DIR / "customers.csv"
ORDER_ITEMS_FILE = OUTPUT_DIR / "order_items.csv"
CUSTOMERS_PENDING_FILE = OUTPUT_DIR / "customers.pending.csv"
ORDER_ITEMS_PENDING_FILE = OUTPUT_DIR / "order_items.pending.csv"

CUSTOMER_COLUMNS = [
    "id", "phone", "loai_khach", "khong_phan_tich", "gioi_tinh",
    "ngay_sinh", "ngay_tao_khach", "tinh_thanh", "tinh_thanh_moi",
    "synced_at",
]
ORDER_ITEM_COLUMNS = [
    "id", "ma_don", "order_source", "order_id", "line_id",
    "ngay_gio_don", "kenh", "cua_hang", "loai_don", "is_ban_si",
    "ma_don_goc", "ma_voucher", "ma_bien_the", "SKU", "size", "mau",
    "qty", "gia_ban", "thanh_tien", "la_qua_tang", "la_dich_vu",
    "brand", "category", "parent_category", "chat_lieu", "nha_cung_cap",
    "ngay_tao_sp", "ngay_ra_mat", "synced_at",
]
REQUIRED_FIELDS = {
    "brand", "category", "chat_lieu", "cua_hang", "gioi_tinh",
    "is_ban_si", "kenh", "khong_phan_tich", "la_dich_vu",
    "la_qua_tang", "loai_don", "loai_khach", "mau", "nha_cung_cap",
    "order_source", "parent_category", "size", "tinh_thanh",
}


def load_classification_values(
    path: Path,
) -> dict[str, list[tuple[str | None, int]]]:
    """Đọc giá trị thật và trọng số; (NULL) được đổi thành None."""
    if not path.exists():
        raise FileNotFoundError(f"Không tìm thấy từ điển phân loại: {path}")
    values: dict[str, list[tuple[str | None, int]]] = defaultdict(list)
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != ["field", "value", "cnt"]:
            raise RuntimeError("File phân loại phải có cột field,value,cnt")
        for row in reader:
            field = row["field"].strip()
            raw_value = row["value"].strip()
            value = None if raw_value == "(NULL)" else raw_value
            count = int(row["cnt"])
            if count <= 0:
                raise RuntimeError(f"Trọng số không hợp lệ: {row}")
            values[field].append((value, count))
    missing = sorted(REQUIRED_FIELDS - values.keys())
    if missing:
        raise RuntimeError(f"Thiếu trường phân loại: {missing}")
    return dict(values)


CLASSIFICATION_VALUES = load_classification_values(CLASSIFICATION_VALUES_FILE)


@lru_cache(maxsize=None)
def classification_pool(
    field: str,
    allow_null: bool,
    accepted: tuple[str, ...] | None,
) -> tuple[tuple[str | None, ...], tuple[int, ...]]:
    accepted_values = None if accepted is None else set(accepted)
    options = [
        (value, count)
        for value, count in CLASSIFICATION_VALUES[field]
        if (allow_null or value is not None)
        and (accepted_values is None or value in accepted_values)
    ]
    if not options:
        raise RuntimeError(f"Không có giá trị phù hợp cho {field}")
    return (
        tuple(value for value, _ in options),
        tuple(accumulate(count for _, count in options)),
    )


def weighted_value(
    rng: random.Random,
    field: str,
    *,
    allow_null: bool = True,
    accepted: set[str] | None = None,
) -> str | None:
    values, cumulative_weights = classification_pool(
        field,
        allow_null,
        None if accepted is None else tuple(sorted(accepted)),
    )
    return rng.choices(
        values,
        cum_weights=cumulative_weights,
        k=1,
    )[0]


def boolean_ratio(field: str) -> float:
    counts = dict(CLASSIFICATION_VALUES[field])
    return counts.get("true", 0) / sum(counts.values())


def choose_customer_ids(
    rng: random.Random,
    ratio: float,
    *,
    at_least_one: bool = False,
) -> set[int]:
    count = round(CUSTOMER_COUNT * ratio)
    if at_least_one and CUSTOMER_COUNT:
        count = max(1, count)
    return set(rng.sample(range(1, CUSTOMER_COUNT + 1), count))


def random_datetime(
    rng: random.Random,
    start: datetime,
    end_exclusive: datetime,
) -> datetime:
    seconds = int((end_exclusive - start).total_seconds())
    return start if seconds <= 0 else start + timedelta(seconds=rng.randrange(seconds))


@lru_cache(maxsize=None)
def stores_for_channel(channel: str) -> set[str]:
    stores = {
        value for value, _ in CLASSIFICATION_VALUES["cua_hang"]
        if value is not None
    }
    ecom = {value for value in stores if "(SÀN)" in value}
    online = {
        value for value in stores if "(SO)" in value or value == "DIRECT"
    }
    events = {
        value for value in stores
        if "Sảnh Sự Kiện" in value or value == "DIRECT"
    }
    malls = {
        value for value in stores
        if any(
            marker in value
            for marker in (
                "AEON", "Mall", "Vincom", "Vạn Hạnh", "Pearl Plaza",
                "Sala", "Taka",
            )
        )
    }
    offline = {
        value for value in stores
        if value.startswith("Kho ") and value not in events
    }
    return {
        "Offline": offline,
        "Online": online,
        "Ecom": ecom,
        "S2D": events,
        "TTTM": malls,
    }.get(channel, stores) or stores


@lru_cache(maxsize=None)
def infer_parent_category(category: str | None) -> str | None:
    if category is None:
        return None
    upper = category.upper()
    if any(token in upper for token in ("(K", "TRẺ EM")):
        return "TRE EM"
    if upper in {"DICH VU", "GIFT", "PHIEU QUA TANG (PQT)", "ALL"}:
        return "All"
    if any(token in upper for token in ("TUI", "VI ", "BALO", "CAP ", "NIT")):
        if any(token in upper for token in (" NAM", "(M", "NKM", "NTD", "VIN", "VID")):
            return "PHU KIEN NAM"
        return "PHU KIEN NU"
    if "(M" in upper:
        return "GIAY DEP NAM"
    if "(W" in upper:
        return "GIAY DEP NU"
    if upper in {"LINH TINH", "VO", "LOT QUE-MUS", "BAN CHAI", "DAU KHOA", "XIRA"}:
        return "LINH TINH"
    # Giá trị ổn định theo tên danh mục, không phụ thuộc thứ tự sinh dòng.
    return weighted_value(random.Random(f"parent:{category}"), "parent_category")


def generate_customers(
    rng: random.Random,
    synced_at: str,
    output_path: Path,
    excluded_customer_ids: set[int],
    wholesale_customer_ids: set[int],
) -> dict[int, datetime]:
    created: dict[int, datetime] = {}
    birth_start = date(1970, 1, 1)
    birth_end = date(2008, 1, 1)
    with output_path.open("w", encoding="utf-8", newline="") as file:
        output = csv.writer(file)
        output.writerow(CUSTOMER_COLUMNS)
        for customer_id in range(1, CUSTOMER_COUNT + 1):
            registration_end = (
                RECENT_PURCHASE_EXCLUSION_START
                if customer_id % DORMANT_CUSTOMER_MODULUS == 0
                else END_DATE_EXCLUSIVE
            )
            registered_at = random_datetime(rng, START_DATE, registration_end)
            birth_date = birth_start + timedelta(
                days=rng.randrange((birth_end - birth_start).days)
            )
            province = weighted_value(rng, "tinh_thanh")
            customer_type = (
                "customer"
                if customer_id in wholesale_customer_ids
                else weighted_value(rng, "loai_khach", allow_null=False)
            )
            output.writerow([
                customer_id,
                f"09{customer_id:08d}" if rng.random() < 0.76 else "",
                customer_type,
                "TRUE" if customer_id in excluded_customer_ids else "FALSE",
                weighted_value(rng, "gioi_tinh"),
                birth_date.isoformat(),
                registered_at.strftime("%Y-%m-%d %H:%M:%S"),
                province,
                province,
                synced_at,
            ])
            created[customer_id] = registered_at
    return created


def choose_order_datetime(
    rng: random.Random,
    registered_at: datetime,
    end_exclusive: datetime,
) -> datetime:
    options: list[tuple[datetime, datetime, int]] = []
    for year, weight in YEAR_WEIGHTS.items():
        start = max(START_DATE, registered_at, datetime(year, 1, 1))
        end = min(end_exclusive, datetime(year + 1, 1, 1))
        if start < end:
            options.append((start, end, weight))
    if not options:
        raise RuntimeError("Không tìm được khoảng ngày hợp lệ cho đơn hàng")
    start, end, _ = rng.choices(
        options, weights=[item[2] for item in options], k=1
    )[0]
    return random_datetime(rng, start, end)


def generate_order_items(
    rng: random.Random,
    created_at_by_customer: dict[int, datetime],
    wholesale_customer_ids: set[int],
    synced_at: str,
    output_path: Path,
) -> int:
    item_id = 0
    order_id = 0
    report_every = 25_000 if ORDER_ITEM_COUNT <= 500_000 else 500_000
    next_report = report_every
    with output_path.open("w", encoding="utf-8", newline="") as file:
        output = csv.writer(file)
        output.writerow(ORDER_ITEM_COLUMNS)
        while item_id < ORDER_ITEM_COUNT:
            order_id += 1
            line_count = min(rng.randint(1, 5), ORDER_ITEM_COUNT - item_id)
            customer_id = rng.randint(1, CUSTOMER_COUNT)
            order_datetime = choose_order_datetime(
                rng,
                created_at_by_customer[customer_id],
                RECENT_PURCHASE_EXCLUSION_START
                if customer_id % DORMANT_CUSTOMER_MODULUS == 0
                else END_DATE_EXCLUSIVE,
            )
            channel = weighted_value(rng, "kenh", allow_null=False)
            assert channel is not None
            order_source = "sale" if channel in {"Online", "Ecom"} else "pos"
            store_name = weighted_value(
                rng,
                "cua_hang",
                allow_null=False,
                accepted=stores_for_channel(channel),
            )
            order_type = weighted_value(rng, "loai_don", allow_null=False)
            assert order_type is not None
            order_code = f"ORD-{order_id:09d}"
            original_order_code = (
                f"ORD-{rng.randint(1, order_id - 1):09d}"
                if order_type != "Bán" and order_id > 1 else ""
            )
            voucher_code = (
                f"VC-{order_datetime.year}-{rng.randint(1, 50):03d}"
                if rng.random() < 0.12 else ""
            )
            for line_number in range(1, line_count + 1):
                item_id += 1
                product_id = rng.randint(1, 200)
                category = weighted_value(rng, "category")
                qty = rng.randint(1, 5)
                if order_type in {"Đổi", "Trả", "Trả sửa", "Trả đặt"} and line_number == 1:
                    qty = -qty
                base_price = rng.randint(100, 3_000) * 1_000
                year_factor = 1 + 0.035 * (order_datetime.year - 2020)
                price = int(round(base_price * year_factor / 1_000) * 1_000)
                product_created = random_datetime(
                    rng,
                    datetime(2015, 1, 1),
                    min(order_datetime, datetime(2026, 1, 1)),
                )
                row = [
                    customer_id, order_code, order_source, order_id, item_id,
                    order_datetime.strftime("%Y-%m-%d %H:%M:%S"), channel,
                    store_name, order_type,
                    "TRUE" if customer_id in wholesale_customer_ids else "FALSE",
                    original_order_code, voucher_code, product_id,
                    f"SKU-{product_id:04d}", weighted_value(rng, "size"),
                    weighted_value(rng, "mau"), qty, f"{price:.2f}",
                    f"{qty * price:.2f}",
                    "TRUE" if category == "GIFT" else "FALSE",
                    "TRUE" if category == "DICH VU" else "FALSE",
                    weighted_value(rng, "brand"), category,
                    infer_parent_category(category),
                    weighted_value(rng, "chat_lieu"),
                    weighted_value(rng, "nha_cung_cap"),
                    product_created.strftime("%Y-%m-%d %H:%M:%S"),
                    product_created.date().isoformat(), synced_at,
                ]
                if len(row) != len(ORDER_ITEM_COLUMNS):
                    raise RuntimeError(
                        f"Sai số cột: expected={len(ORDER_ITEM_COLUMNS)}, actual={len(row)}"
                    )
                output.writerow(row)
            if item_id >= next_report:
                print(f"Generated {item_id:,}/{ORDER_ITEM_COUNT:,} order-item rows")
                next_report += report_every
    return order_id


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for pending in (CUSTOMERS_PENDING_FILE, ORDER_ITEMS_PENDING_FILE):
        pending.unlink(missing_ok=True)
    rng = random.Random(SEED)
    synced_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    wholesale_ids = choose_customer_ids(
        rng, boolean_ratio("is_ban_si"), at_least_one=True
    )
    excluded_ids = choose_customer_ids(
        rng, boolean_ratio("khong_phan_tich"), at_least_one=True
    )
    print(f"Classification values: {CLASSIFICATION_VALUES_FILE}")
    print("Generating customers...")
    created = generate_customers(
        rng,
        synced_at,
        CUSTOMERS_PENDING_FILE,
        excluded_ids,
        wholesale_ids,
    )
    print(f"Customers: {len(created):,}")
    print(f"Wholesale customers: {len(wholesale_ids):,}")
    print(f"Excluded customers: {len(excluded_ids):,}")
    print("Generating order items...")
    order_count = generate_order_items(
        rng, created, wholesale_ids, synced_at, ORDER_ITEMS_PENDING_FILE
    )
    os.replace(CUSTOMERS_PENDING_FILE, CUSTOMERS_FILE)
    os.replace(ORDER_ITEMS_PENDING_FILE, ORDER_ITEMS_FILE)
    print(f"Order-item rows: {ORDER_ITEM_COUNT:,}")
    print(f"Distinct orders: {order_count:,}")
    print(f"Customers file: {CUSTOMERS_FILE}")
    print(f"Order-items file: {ORDER_ITEMS_FILE}")
    print(f"File size: {ORDER_ITEMS_FILE.stat().st_size / (1024**3):.2f} GiB")
    print("Generation complete.")


if __name__ == "__main__":
    main()
