from pathlib import Path
import os

import duckdb


ROOT = Path(__file__).resolve().parents[1]

SOURCE_FILE = (
    ROOT
    / "data_lake"
    / "temporary"
    / "bigquery_test_data"
    / "order_items.csv"
)

OUTPUT_FILE = (
    ROOT
    / "data_lake"
    / "temporary"
    / "bigquery_test_data"
    / "order_items.parquet"
)
PENDING_FILE = OUTPUT_FILE.with_name("order_items.pending.parquet")


def sql_path(path: Path) -> str:
    return path.resolve().as_posix().replace("'", "''")


def main() -> None:
    if not SOURCE_FILE.exists():
        raise FileNotFoundError(f"Không tìm thấy CSV: {SOURCE_FILE}")

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    PENDING_FILE.unlink(missing_ok=True)

    connection = duckdb.connect()
    try:
        connection.execute("SET threads = 4")
        connection.execute("SET memory_limit = '2GB'")

        source = sql_path(SOURCE_FILE)
        output = sql_path(PENDING_FILE)

        print("Converting CSV to Parquet...")
        print(f"Source: {SOURCE_FILE}")
        print(f"Output: {OUTPUT_FILE}")

        connection.execute(
            f"""
            COPY (
                SELECT
                    CAST(id AS BIGINT) AS id,
                    ma_don,
                    order_source,
                    CAST(order_id AS BIGINT) AS order_id,
                    CAST(line_id AS BIGINT) AS line_id,
                    CAST(ngay_gio_don AS TIMESTAMP) AS ngay_gio_don,
                    kenh,
                    cua_hang,
                    loai_don,
                    TRY_CAST(NULLIF(is_ban_si, '') AS BOOLEAN)
                        AS is_ban_si,
                    NULLIF(ma_don_goc, '') AS ma_don_goc,
                    NULLIF(ma_voucher, '') AS ma_voucher,

                    TRY_CAST(NULLIF(ma_bien_the, '') AS BIGINT)
                        AS ma_bien_the,
                    "SKU",
                    NULLIF(size, '') AS size,
                    NULLIF(mau, '') AS mau,

                    TRY_CAST(NULLIF(qty, '') AS DECIMAL(18, 2))
                        AS qty,
                    TRY_CAST(NULLIF(gia_ban, '') AS DECIMAL(18, 2))
                        AS gia_ban,
                    TRY_CAST(NULLIF(thanh_tien, '') AS DECIMAL(18, 2))
                        AS thanh_tien,

                    TRY_CAST(NULLIF(la_qua_tang, '') AS BOOLEAN)
                        AS la_qua_tang,
                    TRY_CAST(NULLIF(la_dich_vu, '') AS BOOLEAN)
                        AS la_dich_vu,

                    NULLIF(brand, '') AS brand,
                    NULLIF(category, '') AS category,
                    NULLIF(parent_category, '') AS parent_category,
                    NULLIF(chat_lieu, '') AS chat_lieu,
                    NULLIF(nha_cung_cap, '') AS nha_cung_cap,

                    TRY_CAST(NULLIF(ngay_tao_sp, '') AS TIMESTAMP)
                        AS ngay_tao_sp,
                    TRY_CAST(NULLIF(ngay_ra_mat, '') AS DATE)
                        AS ngay_ra_mat,

                    CONCAT(
                        'Nhân viên ',
                        LPAD(
                            CAST(
                                MOD(
                                    CAST(order_id AS BIGINT) * 17 + 11,
                                    30
                                ) + 1
                                AS VARCHAR
                            ),
                            2,
                            '0'
                        )
                    ) AS nvbh,

                    CAST(
                        CASE
                            WHEN loai_don != 'Bán' THEN 0
                            WHEN MOD(
                                CAST(order_id AS BIGINT) * 37 + 13,
                                100
                            ) < 35 THEN 0
                            ELSE MOD(
                                CAST(line_id AS BIGINT) * 29 + 7,
                                50
                            ) + 1
                        END
                        AS DECIMAL(18, 2)
                    ) AS point,

                    CAST(synced_at AS TIMESTAMPTZ) AS synced_at
                FROM read_csv_auto(
                    '{source}',
                    header = true,
                    all_varchar = true
                )
            )
            TO '{output}'
            (
                FORMAT PARQUET,
                COMPRESSION ZSTD,
                ROW_GROUP_SIZE 100000
            )
            """
        )

        result = connection.execute(
            f"""
            SELECT
                COUNT(*) AS row_count,
                COUNT(DISTINCT line_id) AS distinct_line_ids,
                MIN(ngay_gio_don) AS min_date,
                MAX(ngay_gio_don) AS max_date,
                COUNT_IF(nvbh IS NULL) AS missing_nvbh,
                COUNT_IF(point IS NULL) AS missing_point,
                COUNT(DISTINCT nvbh) AS employee_count,
                MIN(point) AS min_point,
                MAX(point) AS max_point,
                COUNT_IF(
                    order_source = 'sale'
                    AND kenh = 'Ecom'
                    AND cua_hang IN (
                        'SHOPEE (SÀN)',
                        'SHOPEE ZUCIA (SÀN)',
                        'TIKTOK (SÀN)',
                        'LAZADA (SÀN)',
                        'TIKI (SÀN)'
                    )
                ) AS ecommerce_rows,
                COUNT_IF(parent_category = 'TRE EM') AS children_rows,
                COUNT_IF(category = 'PHIEU QUA TANG (PQT)') AS gift_voucher_rows
            FROM read_parquet('{output}')
            """
        ).fetchone()

        os.replace(PENDING_FILE, OUTPUT_FILE)

        print("Parquet conversion OK")
        print(f"Rows: {result[0]:,}")
        print(f"Distinct line IDs: {result[1]:,}")
        print(f"Range: {result[2]} -> {result[3]}")
        print(f"Missing nvbh: {result[4]:,}")
        print(f"Missing point: {result[5]:,}")
        print(f"Employees: {result[6]:,}")
        print(f"Point range: {result[7]} -> {result[8]}")
        print(f"E-commerce rows: {result[9]:,}")
        print(f"Children rows: {result[10]:,}")
        print(f"Gift voucher rows: {result[11]:,}")
        print(
            f"Size: {OUTPUT_FILE.stat().st_size / (1024 ** 2):,.2f} MiB"
        )
    finally:
        connection.close()
        PENDING_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
