"""Generate customer and synthetic order-item CSVs from two sample exports.

The order source is an order-header export, not a product-line export. Product
attributes and per-line splits are therefore synthetic. Amounts are split so
that line totals reconcile exactly to each source order's amount_total.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any


CUSTOMER_FIELDS = [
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

ORDER_ITEM_FIELDS = [
    "id",
    "ma_don",
    "order_source",
    "order_id",
    "line_id",
    "res_partner",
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
    "la_qua_tang",
    "la_dich_vu",
    "brand",
    "category",
    "parent_category",
    "chat_lieu",
    "nha_cung_cap",
    "ngay_tao_sp",
    "ngay_ra_mat",
    "qty",
    "gia_ban",
    "thanh_tien",
    "synced_at",
]

BRANDS = [f"BRAND-{number:02d}" for number in range(1, 21)]
CATEGORIES = [
    ("Áo", "Thời trang"),
    ("Quần", "Thời trang"),
    ("Váy", "Thời trang"),
    ("Áo khoác", "Thời trang"),
    ("Giày dép", "Phụ kiện"),
    ("Túi xách", "Phụ kiện"),
    ("Phụ kiện", "Phụ kiện"),
    ("Đồ mặc nhà", "Thời trang"),
    ("Đồ thể thao", "Thời trang"),
    ("Khác", "Khác"),
]
SIZES = ["S", "M", "L", "XL", "Free size"]
COLORS = ["Đen", "Trắng", "Xanh", "Đỏ", "Be", "Nâu"]
MATERIALS = ["Cotton", "Polyester", "Linen", "Denim", "Da tổng hợp"]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames:
            raise ValueError(f"CSV không có header: {path}")
        return [
            {str(key).strip(): (value or "").strip() for key, value in row.items()}
            for row in reader
        ]


def require_columns(rows: list[dict[str, str]], required: set[str], path: Path) -> None:
    if not rows:
        raise ValueError(f"CSV không có dữ liệu: {path}")
    columns = set(rows[0])
    missing = sorted(required - columns)
    if missing:
        raise ValueError(f"Thiếu cột trong {path.name}: {missing}")


def parse_optional_int(value: str) -> int | None:
    if not value or value.lower() in {"none", "null", "false"}:
        return None
    number = Decimal(value)
    if number != number.to_integral_value():
        raise ValueError(f"ID không phải số nguyên: {value!r}")
    return int(number)


def parse_datetime(value: str) -> datetime | None:
    if not value or value.lower() in {"none", "null", "false"}:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def format_datetime(value: datetime | None) -> str:
    return value.isoformat(sep=" ", timespec="seconds") if value else ""


def to_cents(value: str) -> int:
    amount = Decimal(value or "0").quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return int(amount * 100)


def from_cents(value: int) -> str:
    return f"{Decimal(value) / 100:.2f}"


def split_cents(total_cents: int, count: int, rng: random.Random) -> list[int]:
    """Split an order amount into deterministic signed line totals."""
    if count == 1:
        return [total_cents]

    sign = -1 if total_cents < 0 else 1
    absolute = abs(total_cents)
    weights = [rng.randint(1, 100) for _ in range(count)]
    weight_sum = sum(weights)
    remaining = absolute
    portions: list[int] = []
    for weight in weights[:-1]:
        portion = (absolute * weight + weight_sum // 2) // weight_sum
        portion = min(portion, remaining)
        portions.append(portion)
        remaining -= portion
    portions.append(remaining)
    return [sign * portion for portion in portions]


def product_attributes(product_id: int) -> dict[str, str]:
    index = product_id - 1
    created = date(2018, 1, 1) + timedelta(days=(index * 17) % 600)
    released = created + timedelta(days=30 + (index * 13) % 180)
    category, parent = CATEGORIES[index % len(CATEGORIES)]
    return {
        "ma_bien_the": str(product_id),
        "SKU": f"SAMPLE-SKU-{product_id:05d}",
        "size": SIZES[index % len(SIZES)],
        "mau": COLORS[(index * 3) % len(COLORS)],
        "la_qua_tang": "FALSE",
        "la_dich_vu": "FALSE",
        "brand": BRANDS[index % len(BRANDS)],
        "category": category,
        "parent_category": parent,
        "chat_lieu": MATERIALS[(index * 7) % len(MATERIALS)],
        "nha_cung_cap": f"SAMPLE-SUP-{(index % 12) + 1:02d}",
        "ngay_tao_sp": datetime.combine(created, datetime.min.time()).isoformat(
            sep=" ", timespec="seconds"
        ),
        "ngay_ra_mat": released.isoformat(),
    }


def write_csv(path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def generate(
    orders_path: Path,
    customers_path: Path,
    output_dir: Path,
    *,
    seed: int = 20261126,
) -> dict[str, Any]:
    source_orders = read_csv(orders_path)
    source_customers = read_csv(customers_path)
    require_columns(
        source_orders,
        {
            "amount_total",
            "date_order",
            "name_store",
            "order_id",
            "order_type",
            "partner_id",
            "store",
        },
        orders_path,
    )
    require_columns(
        source_customers,
        {"id", "loai_khach", "gioi_tinh", "ngay_sinh", "ngay_tao_khach", "tinh_thanh"},
        customers_path,
    )

    synced_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    customer_by_id: dict[int, dict[str, Any]] = {}
    for source in source_customers:
        customer_id = parse_optional_int(source["id"])
        if customer_id is None:
            raise ValueError("customers.csv có id rỗng")
        if customer_id in customer_by_id:
            raise ValueError(f"ID khách hàng bị trùng: {customer_id}")
        # Keep direct phone identifiers out of the generated analytics sample.
        customer_by_id[customer_id] = {
            "id": customer_id,
            "phone": "",
            "loai_khach": source.get("loai_khach", ""),
            "gioi_tinh": source.get("gioi_tinh", ""),
            "ngay_sinh": source.get("ngay_sinh", ""),
            "ngay_tao_khach": format_datetime(
                parse_datetime(source.get("ngay_tao_khach", ""))
            ),
            "tinh_thanh": source.get("tinh_thanh", ""),
            "tinh_thanh_moi": "",
            "synced_at": synced_at,
        }

    order_partner_ids: set[int] = set()
    null_partner_orders = 0
    for source in source_orders:
        partner_id = parse_optional_int(source.get("partner_id", ""))
        if partner_id is None:
            null_partner_orders += 1
        else:
            order_partner_ids.add(partner_id)

    placeholder_customer_count = 0
    for partner_id in sorted(order_partner_ids - customer_by_id.keys()):
        customer_by_id[partner_id] = {
            "id": partner_id,
            "phone": "",
            "loai_khach": "synthetic_placeholder",
            "gioi_tinh": "",
            "ngay_sinh": "",
            "ngay_tao_khach": "",
            "tinh_thanh": "",
            "tinh_thanh_moi": "",
            "synced_at": synced_at,
        }
        placeholder_customer_count += 1

    customer_rows = [customer_by_id[key] for key in sorted(customer_by_id)]

    item_rows: list[dict[str, Any]] = []
    order_totals: dict[int, int] = {}
    expected_line_totals: Counter[int] = Counter()
    rng = random.Random(seed)
    item_id = 1

    for source in source_orders:
        source_order_id = parse_optional_int(source["order_id"])
        if source_order_id is None:
            raise ValueError("orders export có order_id rỗng")
        if source_order_id in order_totals:
            raise ValueError(f"order_id bị trùng trong nguồn: {source_order_id}")

        total_cents = to_cents(source["amount_total"])
        order_totals[source_order_id] = total_cents
        partner_id = parse_optional_int(source.get("partner_id", ""))
        order_date = parse_datetime(source.get("date_order", ""))
        if order_date is None:
            raise ValueError(f"date_order rỗng cho order_id={source_order_id}")

        local_rng = random.Random(seed + source_order_id)
        line_count = 1 + local_rng.randrange(3)
        line_amounts = split_cents(total_cents, line_count, local_rng)

        for line_number, line_cents in enumerate(line_amounts, start=1):
            product_id = ((source_order_id * 17 + line_number * 29) % 200) + 1
            attributes = product_attributes(product_id)
            quantity = 2 if abs(line_cents) % 2 == 0 and local_rng.random() < 0.4 else 1
            unit_cents = abs(line_cents) // quantity
            sale_price = from_cents(unit_cents)
            line_amount = from_cents(line_cents)
            expected_line_totals[source_order_id] += line_cents

            item_rows.append(
                {
                    "id": item_id,
                    "ma_don": source.get("name_store", ""),
                    "order_source": "sample_csv",
                    "order_id": source_order_id,
                    "line_id": line_number,
                    "res_partner": partner_id if partner_id is not None else "",
                    "ngay_gio_don": format_datetime(order_date),
                    "kenh": "",
                    "cua_hang": source.get("store", ""),
                    "loai_don": source.get("order_type", ""),
                    "ma_don_goc": "",
                    "ma_voucher": "",
                    "qty": f"{quantity:.3f}",
                    "gia_ban": sale_price,
                    "thanh_tien": line_amount,
                    "synced_at": synced_at,
                    **attributes,
                }
            )
            item_id += 1

    if expected_line_totals != Counter(order_totals):
        raise RuntimeError("Tổng line amount không khớp amount_total của nguồn")

    known_customers = set(customer_by_id)
    orphan_partner_values = sorted(
        {
            int(row["res_partner"])
            for row in item_rows
            if row["res_partner"] != "" and int(row["res_partner"]) not in known_customers
        }
    )
    if orphan_partner_values:
        raise RuntimeError(f"res_partner không có customer tương ứng: {orphan_partner_values[:10]}")

    output_dir.mkdir(parents=True, exist_ok=True)
    customers_output = output_dir / "customers_sample.csv"
    order_items_output = output_dir / "order_items_sample.csv"
    write_csv(customers_output, CUSTOMER_FIELDS, customer_rows)
    write_csv(order_items_output, ORDER_ITEM_FIELDS, item_rows)

    manifest = {
        "source_order_file": orders_path.name,
        "source_customer_file": customers_path.name,
        "generated_at": synced_at,
        "order_source_rows": len(source_orders),
        "order_item_output_rows": len(item_rows),
        "customers_source_rows": len(source_customers),
        "customers_output_rows": len(customer_rows),
        "unique_non_null_partner_ids": len(order_partner_ids),
        "synthetic_customer_placeholders": placeholder_customer_count,
        "orders_without_partner_id": null_partner_orders,
        "res_partner_orphans": len(orphan_partner_values),
        "order_amount_reconciliation": "exact to 0.01 per order",
        "synthetic_order_lines": True,
        "synthetic_product_attributes": True,
        "phone_values_in_output": "blanked",
        "source_fields_not_in_target_schema": ["state", "discount", "name_partner"],
        "unavailable_target_values_left_blank": ["kenh", "ma_don_goc", "ma_voucher"],
        "foreign_key": "order_items_sample.res_partner -> customers_sample.id",
    }
    manifest_path = output_dir / "sample_data_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return {
        "customers_output": customers_output,
        "order_items_output": order_items_output,
        "manifest_output": manifest_path,
        "manifest": manifest,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Tạo CSV customers và order_items mẫu có khóa res_partner."
    )
    parser.add_argument("--orders-csv", required=True, type=Path)
    parser.add_argument("--customers-csv", required=True, type=Path)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("sample_data"),
    )
    parser.add_argument("--seed", type=int, default=20261126)
    args = parser.parse_args()

    result = generate(
        args.orders_csv,
        args.customers_csv,
        args.output_dir,
        seed=args.seed,
    )
    manifest = result["manifest"]
    print("Sample CSV generation OK")
    print(f"Customers: {manifest['customers_output_rows']:,} rows")
    print(f"  Synthetic placeholders: {manifest['synthetic_customer_placeholders']:,}")
    print(f"Order items: {manifest['order_item_output_rows']:,} rows")
    print(f"Source orders: {manifest['order_source_rows']:,}")
    print(f"Orders without partner: {manifest['orders_without_partner_id']:,}")
    print("res_partner FK orphans: 0")
    print(f"Customers CSV: {result['customers_output'].resolve()}")
    print(f"Order items CSV: {result['order_items_output'].resolve()}")
    print(f"Manifest: {result['manifest_output'].resolve()}")


if __name__ == "__main__":
    main()
