"""Cấu hình các tầng Bronze và Silver của data lake."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

DATA_LAKE_ROOT = ROOT / "data_lake"

BRONZE_ROOT = DATA_LAKE_ROOT / "bronze"
BRONZE_RETAIL_ROOT = BRONZE_ROOT / "retail_v1"
BRONZE_MANIFEST_ROOT = DATA_LAKE_ROOT / "manifests" / "bronze"

SILVER_ROOT = DATA_LAKE_ROOT / "silver"
SILVER_DIMENSION_ROOT = SILVER_ROOT / "dimensions"
SILVER_FACT_ROOT = SILVER_ROOT / "facts"
SILVER_MANIFEST_ROOT = DATA_LAKE_ROOT / "manifests" / "silver"

GOLD_ROOT = DATA_LAKE_ROOT / "gold"
GOLD_MANIFEST_ROOT = (
    DATA_LAKE_ROOT / "manifests" / "gold"
)

GOLD_SALES_MONTHLY_ROOT = (
    GOLD_ROOT / "sales_monthly"
)


REFERENCE_TABLES = (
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
)

FACT_TABLES = (
    "orders",
    "order_items",
)


def ensure_lake_directories() -> None:
    directories = (
        BRONZE_RETAIL_ROOT,
        BRONZE_MANIFEST_ROOT,
        SILVER_DIMENSION_ROOT,
        SILVER_FACT_ROOT,
        SILVER_MANIFEST_ROOT,
        GOLD_ROOT,
        GOLD_MANIFEST_ROOT,
        GOLD_SALES_MONTHLY_ROOT,
    )

    for directory in directories:
        directory.mkdir(parents=True, exist_ok=True)