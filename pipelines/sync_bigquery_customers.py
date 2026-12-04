"""Đồng bộ customers đã loại bỏ PII từ PostgreSQL Replica lên BigQuery."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq
from google.cloud import bigquery
from sqlalchemy import text

from pipelines.bigquery_snapshot_loader import (
    SnapshotTarget,
    snapshot_target,
)
from pipelines.postgres_source_provider import (
    PostgresSourceProvider,
)
from pipelines.source_database import (
    get_source_engine,
)


ROOT = Path(__file__).resolve().parents[1]

TEMPORARY_ROOT = (
    ROOT
    / "data_lake"
    / "temporary"
    / "bigquery"
    / "retail_analytics"
)

BATCH_SIZE = 50_000

FORBIDDEN_PII_COLUMNS = {
    "full_name",
    "phone",
    "email",
    "address",
    "birth_date",
}

ALLOWED_GENDERS = {
    "male",
    "female",
    "other",
    "unknown",
}

ALLOWED_AGE_GROUPS = {
    "under_18",
    "18_24",
    "25_34",
    "35_44",
    "45_54",
    "55_64",
    "65_plus",
    "unknown",
}


SOURCE_SQL = text(
    """
    WITH customer_base AS (
        SELECT
            c.id,
            c.customer_code,

            CASE LOWER(
                TRIM(
                    COALESCE(
                        c.gender,
                        ''
                    )
                )
            )
                WHEN 'male' THEN 'male'
                WHEN 'female' THEN 'female'
                WHEN 'other' THEN 'other'
                ELSE 'unknown'
            END AS gender,

            CASE
                WHEN c.birth_date IS NULL
                    THEN NULL
                ELSE EXTRACT(
                    YEAR FROM c.birth_date
                )::INTEGER
            END AS birth_year,

            CASE
                WHEN c.birth_date IS NULL
                    THEN NULL
                ELSE EXTRACT(
                    YEAR FROM AGE(
                        CURRENT_DATE,
                        c.birth_date
                    )
                )::INTEGER
            END AS customer_age,

            c.province_id,
            c.customer_source_id,
            c.registered_store_id,
            c.status,
            c.created_at,
            c.updated_at

        FROM retail_v1.customers AS c
    )

    SELECT
        c.id,
        c.customer_code,

        'Khách hàng '
            || RIGHT(
                c.customer_code,
                9
            )
            AS customer_label,

        c.gender,
        c.birth_year,

        CASE
            WHEN c.customer_age IS NULL
                THEN 'unknown'
            WHEN c.customer_age < 18
                THEN 'under_18'
            WHEN c.customer_age <= 24
                THEN '18_24'
            WHEN c.customer_age <= 34
                THEN '25_34'
            WHEN c.customer_age <= 44
                THEN '35_44'
            WHEN c.customer_age <= 54
                THEN '45_54'
            WHEN c.customer_age <= 64
                THEN '55_64'
            ELSE '65_plus'
        END AS age_group,

        c.province_id,
        p.province_code,
        p.province_name,

        c.customer_source_id,
        cs.source_code
            AS customer_source_code,
        cs.source_name
            AS customer_source_name,

        c.registered_store_id,
        s.store_code
            AS registered_store_code,
        s.store_name
            AS registered_store_name,

        c.created_at::DATE
            AS registration_date,

        EXTRACT(
            YEAR FROM c.created_at
        )::INTEGER
            AS registration_year,

        EXTRACT(
            MONTH FROM c.created_at
        )::INTEGER
            AS registration_month,

        c.status,
        c.created_at,
        c.updated_at

    FROM customer_base AS c

    LEFT JOIN retail_v1.provinces AS p
        ON p.id = c.province_id

    LEFT JOIN retail_v1.customer_sources AS cs
        ON cs.id = c.customer_source_id

    LEFT JOIN retail_v1.stores AS s
        ON s.id = c.registered_store_id

    ORDER BY c.id
    """
)


CUSTOMER_ARROW_SCHEMA = pa.schema(
    [
        pa.field(
            "id",
            pa.int64(),
            nullable=False,
        ),
        pa.field(
            "customer_code",
            pa.string(),
            nullable=False,
        ),
        pa.field(
            "customer_label",
            pa.string(),
            nullable=False,
        ),
        pa.field(
            "gender",
            pa.string(),
            nullable=False,
        ),
        pa.field(
            "birth_year",
            pa.int64(),
            nullable=True,
        ),
        pa.field(
            "age_group",
            pa.string(),
            nullable=False,
        ),
        pa.field(
            "province_id",
            pa.int64(),
            nullable=True,
        ),
        pa.field(
            "province_code",
            pa.string(),
            nullable=True,
        ),
        pa.field(
            "province_name",
            pa.string(),
            nullable=True,
        ),
        pa.field(
            "customer_source_id",
            pa.int64(),
            nullable=True,
        ),
        pa.field(
            "customer_source_code",
            pa.string(),
            nullable=True,
        ),
        pa.field(
            "customer_source_name",
            pa.string(),
            nullable=True,
        ),
        pa.field(
            "registered_store_id",
            pa.int64(),
            nullable=True,
        ),
        pa.field(
            "registered_store_code",
            pa.string(),
            nullable=True,
        ),
        pa.field(
            "registered_store_name",
            pa.string(),
            nullable=True,
        ),
        pa.field(
            "registration_date",
            pa.date32(),
            nullable=False,
        ),
        pa.field(
            "registration_year",
            pa.int64(),
            nullable=False,
        ),
        pa.field(
            "registration_month",
            pa.int64(),
            nullable=False,
        ),
        pa.field(
            "status",
            pa.string(),
            nullable=False,
        ),
        pa.field(
            "created_at",
            pa.timestamp(
                "us",
                tz="UTC",
            ),
            nullable=True,
        ),
        pa.field(
            "updated_at",
            pa.timestamp(
                "us",
                tz="UTC",
            ),
            nullable=True,
        ),
        pa.field(
            "etl_loaded_at",
            pa.timestamp(
                "us",
                tz="UTC",
            ),
            nullable=False,
        ),
        pa.field(
            "etl_run_id",
            pa.string(),
            nullable=False,
        ),
    ]
)


def validate_target_schema(
    target: SnapshotTarget,
) -> None:
    arrow_columns = (
        CUSTOMER_ARROW_SCHEMA.names
    )

    bigquery_columns = [
        field.name
        for field in target.schema
    ]

    if arrow_columns != bigquery_columns:
        raise RuntimeError(
            "Schema customers không khớp "
            "giữa Parquet và BigQuery:\n"
            f"Parquet={arrow_columns}\n"
            f"BigQuery={bigquery_columns}"
        )

    leaked_columns = (
        FORBIDDEN_PII_COLUMNS
        .intersection(arrow_columns)
    )

    if leaked_columns:
        raise RuntimeError(
            "Schema customers chứa PII: "
            f"{sorted(leaked_columns)}"
        )


def validate_customer(
    row: dict[str, object],
) -> None:
    required_columns = (
        "id",
        "customer_code",
        "customer_label",
        "gender",
        "age_group",
        "registration_date",
        "registration_year",
        "registration_month",
        "status",
    )

    invalid_columns = [
        column
        for column in required_columns
        if row.get(column) is None
        or (
            isinstance(
                row.get(column),
                str,
            )
            and not str(
                row[column]
            ).strip()
        )
    ]

    if invalid_columns:
        raise RuntimeError(
            "Customer không hợp lệ: "
            f"id={row.get('id')}, "
            f"columns={invalid_columns}"
        )

    if row["gender"] not in ALLOWED_GENDERS:
        raise RuntimeError(
            "Gender không hợp lệ: "
            f"id={row['id']}, "
            f"value={row['gender']}"
        )

    if (
        row["age_group"]
        not in ALLOWED_AGE_GROUPS
    ):
        raise RuntimeError(
            "Age group không hợp lệ: "
            f"id={row['id']}, "
            f"value={row['age_group']}"
        )

    registration_month = int(
        row["registration_month"]
    )

    if not 1 <= registration_month <= 12:
        raise RuntimeError(
            "Registration month không hợp lệ: "
            f"id={row['id']}, "
            f"value={registration_month}"
        )


def build_customers_parquet(
    *,
    run_id: str,
    batch_size: int = BATCH_SIZE,
) -> dict[str, object]:
    if batch_size < 1_000:
        raise ValueError(
            "batch_size phải >= 1000"
        )

    TEMPORARY_ROOT.mkdir(
        parents=True,
        exist_ok=True,
    )

    output_path = (
        TEMPORARY_ROOT
        / f"customers_{run_id}.parquet"
    )

    if output_path.exists():
        output_path.unlink()

    source_info = (
        PostgresSourceProvider()
        .check_connection()
    )

    print(
        "Source provider:",
        source_info.provider,
    )
    print(
        "Source database:",
        source_info.source_name,
    )
    print(
        "Source identity:",
        source_info.identity,
    )
    print(
        "Replica:",
        (
            "yes"
            if source_info.is_replica
            else "no"
        ),
    )
    print(
        "Read only:",
        (
            "on"
            if source_info.read_only
            else "off"
        ),
    )

    loaded_at = datetime.now(
        timezone.utc
    )

    writer: (
        pq.ParquetWriter
        | None
    ) = None

    row_count = 0
    previous_id: int | None = None
    min_id: int | None = None
    max_id: int | None = None

    try:
        writer = pq.ParquetWriter(
            output_path,
            CUSTOMER_ARROW_SCHEMA,
            compression="zstd",
            use_dictionary=True,
            write_statistics=True,
        )

        engine = get_source_engine()

        with engine.connect() as connection:
            streaming_connection = (
                connection
                .execution_options(
                    stream_results=True
                )
            )

            result = (
                streaming_connection
                .execute(SOURCE_SQL)
                .mappings()
            )

            while True:
                records = result.fetchmany(
                    batch_size
                )

                if not records:
                    break

                rows: list[
                    dict[str, object]
                ] = []

                for record in records:
                    row = dict(record)

                    customer_id = int(
                        row["id"]
                    )

                    if (
                        previous_id
                        is not None
                        and customer_id
                        <= previous_id
                    ):
                        raise RuntimeError(
                            "Customer ID không tăng "
                            "nghiêm ngặt hoặc bị trùng: "
                            f"previous={previous_id}, "
                            f"current={customer_id}"
                        )

                    previous_id = customer_id

                    if min_id is None:
                        min_id = customer_id

                    max_id = customer_id

                    row[
                        "etl_loaded_at"
                    ] = loaded_at

                    row[
                        "etl_run_id"
                    ] = run_id

                    validate_customer(row)
                    rows.append(row)

                table = pa.Table.from_pylist(
                    rows,
                    schema=(
                        CUSTOMER_ARROW_SCHEMA
                    ),
                )

                writer.write_table(
                    table,
                    row_group_size=batch_size,
                )

                row_count += (
                    table.num_rows
                )

                print(
                    "[BATCH] "
                    f"{row_count:,} rows"
                )

        writer.close()
        writer = None

        if row_count == 0:
            raise RuntimeError(
                "PostgreSQL không trả về "
                "khách hàng nào"
            )

        parquet_file = pq.ParquetFile(
            output_path
        )

        try:
            parquet_rows = (
                parquet_file
                .metadata
                .num_rows
            )

            parquet_schema = (
                parquet_file
                .schema_arrow
            )
        finally:
            parquet_file.close()

        if parquet_rows != row_count:
            raise RuntimeError(
                "Parquet row count "
                "không khớp: "
                f"source={row_count}, "
                f"parquet={parquet_rows}"
            )

        if parquet_schema.names != (
            CUSTOMER_ARROW_SCHEMA.names
        ):
            raise RuntimeError(
                "Parquet customers "
                "không đúng schema"
            )

        leaked_columns = (
            FORBIDDEN_PII_COLUMNS
            .intersection(
                parquet_schema.names
            )
        )

        if leaked_columns:
            raise RuntimeError(
                "Parquet chứa PII: "
                f"{sorted(leaked_columns)}"
            )

        print(
            f"[OK] Parquet: "
            f"{row_count:,} rows"
        )
        print(
            "[OK] PII columns: 0"
        )

        return {
            "path": output_path,
            "row_count": row_count,
            "min_id": min_id,
            "max_id": max_id,
            "size_bytes": (
                output_path
                .stat()
                .st_size
            ),
        }

    except Exception:
        if output_path.exists():
            output_path.unlink()
        raise

    finally:
        if writer is not None:
            writer.close()


def load_customers_bigquery(
    *,
    target: SnapshotTarget,
    parquet_path: Path,
    expected_rows: int,
) -> bigquery.Table:
    client = bigquery.Client(
        project=target.project_id,
        location=target.location,
    )

    # Bảng phải được tạo trước bởi init_db.py.
    client.get_table(
        target.table_id
    )

    job_config = (
        bigquery.LoadJobConfig(
            source_format=(
                bigquery
                .SourceFormat
                .PARQUET
            ),
            write_disposition=(
                bigquery
                .WriteDisposition
                .WRITE_TRUNCATE
            ),
        )
    )

    with parquet_path.open(
        "rb"
    ) as source_file:
        job = (
            client
            .load_table_from_file(
                source_file,
                target.table_id,
                location=(
                    target.location
                ),
                job_config=job_config,
                rewind=True,
            )
        )

        job.result()

    table = client.get_table(
        target.table_id
    )

    if int(
        table.num_rows
    ) != expected_rows:
        raise RuntimeError(
            "BigQuery customers "
            "row count không khớp: "
            f"expected={expected_rows}, "
            f"actual={table.num_rows}"
        )

    actual_clusters = tuple(
        table.clustering_fields
        or ()
    )

    if (
        actual_clusters
        != target.clustering_fields
    ):
        raise RuntimeError(
            "Clustering customers "
            "bị thay đổi: "
            f"expected="
            f"{list(target.clustering_fields)}, "
            f"actual="
            f"{list(actual_clusters)}"
        )

    return table


def validate_bigquery(
    *,
    target: SnapshotTarget,
    expected_rows: int,
    expected_min_id: int,
    expected_max_id: int,
) -> None:
    client = bigquery.Client(
        project=target.project_id,
        location=target.location,
    )

    sql = f"""
    SELECT
        COUNT(*) AS row_count,
        COUNT(DISTINCT id)
            AS distinct_ids,
        MIN(id) AS min_id,
        MAX(id) AS max_id,

        COUNTIF(
            id IS NULL
            OR customer_code IS NULL
            OR customer_label IS NULL
            OR gender IS NULL
            OR age_group IS NULL
            OR registration_date IS NULL
            OR registration_year IS NULL
            OR registration_month IS NULL
            OR status IS NULL
        ) AS invalid_rows,

        COUNTIF(
            gender NOT IN (
                'male',
                'female',
                'other',
                'unknown'
            )
        ) AS invalid_gender,

        COUNTIF(
            age_group NOT IN (
                'under_18',
                '18_24',
                '25_34',
                '35_44',
                '45_54',
                '55_64',
                '65_plus',
                'unknown'
            )
        ) AS invalid_age_group

    FROM `{target.table_id}`
    """

    result = next(
        iter(
            client.query(
                sql,
                location=(
                    target.location
                ),
            ).result()
        )
    )

    expected = {
        "row_count": expected_rows,
        "distinct_ids": (
            expected_rows
        ),
        "min_id": expected_min_id,
        "max_id": expected_max_id,
        "invalid_rows": 0,
        "invalid_gender": 0,
        "invalid_age_group": 0,
    }

    actual = {
        key: int(result[key])
        for key in expected
    }

    if actual != expected:
        raise RuntimeError(
            "BigQuery customers "
            "validation thất bại:\n"
            f"expected={expected}\n"
            f"actual={actual}"
        )

    print(
        f"[OK] BigQuery: "
        f"{actual['row_count']:,} rows"
    )
    print(
        "[OK] Duplicate IDs: 0"
    )
    print(
        "[OK] Invalid rows: 0"
    )


def main() -> None:
    run_id = uuid4().hex
    target = snapshot_target(
        "customers"
    )

    validate_target_schema(
        target
    )

    print(
        "BigQuery customers "
        "synchronization"
    )
    print(
        "Run ID:",
        run_id,
    )
    print(
        "Target:",
        target.table_id,
    )

    result = (
        build_customers_parquet(
            run_id=run_id,
        )
    )

    parquet_path = result[
        "path"
    ]

    if not isinstance(
        parquet_path,
        Path,
    ):
        raise RuntimeError(
            "Parquet path không hợp lệ"
        )

    try:
        print(
            "Parquet size:",
            f"{result['size_bytes']:,}",
            "bytes",
        )

        table = (
            load_customers_bigquery(
                target=target,
                parquet_path=(
                    parquet_path
                ),
                expected_rows=int(
                    result[
                        "row_count"
                    ]
                ),
            )
        )

        print(
            "[OK] Snapshot load:",
            f"{table.num_rows:,}",
            "rows",
        )

        validate_bigquery(
            target=target,
            expected_rows=int(
                result["row_count"]
            ),
            expected_min_id=int(
                result["min_id"]
            ),
            expected_max_id=int(
                result["max_id"]
            ),
        )

    finally:
        if parquet_path.exists():
            parquet_path.unlink()

            print(
                "[OK] Removed "
                "temporary Parquet:",
                parquet_path,
            )

    print(
        "Customers synchronization OK"
    )


if __name__ == "__main__":
    main()