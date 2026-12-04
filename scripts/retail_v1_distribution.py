"""Quy tắc phân phối dữ liệu mô phỏng Retail V1."""

from __future__ import annotations

import re


RETAIL_STORE_COUNT = 14
STORE_BUCKET_COUNT = 10_000
STORE_HASH_MULTIPLIER = 7_919
STORE_HASH_OFFSET = 104_729

# Trọng số trên 10.000 bucket. Cửa hàng có quy mô khác
# nhau, nhưng tất cả đều có dữ liệu đủ lớn để phân tích.
STORE_WEIGHTS = (
    1_000,  # Store 01: 10%
    900,    # Store 02: 9%
    800,    # Store 03: 8%
    700,    # Store 04: 7%
    600,    # Store 05: 6%
    500,    # Store 06: 5%
    400,    # Store 07: 4%
    1_100,  # Store 08: 11%
    900,    # Store 09: 9%
    800,    # Store 10: 8%
    700,    # Store 11: 7%
    600,    # Store 12: 6%
    500,    # Store 13: 5%
    500,    # Store 14: 5%
)


if len(STORE_WEIGHTS) != RETAIL_STORE_COUNT:
    raise RuntimeError(
        "STORE_WEIGHTS không đủ 14 cửa hàng"
    )

if sum(STORE_WEIGHTS) != STORE_BUCKET_COUNT:
    raise RuntimeError(
        "Tổng STORE_WEIGHTS phải bằng 10.000"
    )


def store_bucket(order_id: int) -> int:
    """Băm ID đơn vào bucket giả ngẫu nhiên, có thể lặp lại."""

    return (
        order_id * STORE_HASH_MULTIPLIER
        + STORE_HASH_OFFSET
    ) % STORE_BUCKET_COUNT


def simulated_store_id(order_id: int) -> int:
    """Chọn cửa hàng theo phân phối giả ngẫu nhiên có trọng số."""

    bucket = store_bucket(order_id)
    threshold = 0

    for store_id, weight in enumerate(
        STORE_WEIGHTS,
        start=1,
    ):
        threshold += weight
        if bucket < threshold:
            return store_id

    raise RuntimeError(
        f"Bucket cửa hàng không hợp lệ: {bucket}"
    )


def simulated_employee_id(order_id: int) -> int:
    """Chọn một trong hai nhân viên chính của cửa hàng."""

    store_id = simulated_store_id(order_id)
    return (
        (store_id - 1) * 2
        + 1
        + order_id % 2
    )


def store_id_case_sql(
    id_expression: str,
) -> str:
    """Tạo CASE SQL tương đương simulated_store_id()."""

    if not re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_.]*",
        id_expression,
    ):
        raise ValueError(
            "Biểu thức ID SQL không an toàn"
        )

    bucket_sql = (
        "MOD(("
        f"{id_expression} * "
        f"{STORE_HASH_MULTIPLIER}::bigint"
        f" + {STORE_HASH_OFFSET}::bigint), "
        f"{STORE_BUCKET_COUNT}::bigint)"
    )

    lines = ["CASE"]
    threshold = 0

    for store_id, weight in enumerate(
        STORE_WEIGHTS[:-1],
        start=1,
    ):
        threshold += weight
        lines.append(
            f"WHEN {bucket_sql} < {threshold} "
            f"THEN {store_id}"
        )

    lines.append(
        f"ELSE {RETAIL_STORE_COUNT}"
    )
    lines.append("END")

    return "\n".join(lines)
