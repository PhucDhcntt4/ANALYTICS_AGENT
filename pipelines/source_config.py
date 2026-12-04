"""Cấu hình nguồn dữ liệu dành cho pipeline Bronze."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

ProviderName = Literal["postgres", "bigquery"]


@dataclass(frozen=True)
class SourceSettings:
    provider: ProviderName
    database_url: str | None
    bigquery_project_id: str | None
    bigquery_dataset_id: str | None
    bigquery_location: str


def load_source_settings() -> SourceSettings:
    provider = os.getenv(
        "DATA_PROVIDER",
        "postgres",
    ).strip().lower()

    if provider not in {"postgres", "bigquery"}:
        raise ValueError(
            "DATA_PROVIDER chỉ được là postgres hoặc bigquery"
        )

    bigquery_location = os.getenv(
        "BIGQUERY_LOCATION",
        "asia-southeast1",
    ).strip()

    if provider == "postgres":
        database_url = os.getenv(
            "SOURCE_DATABASE_URL",
            os.getenv("DATABASE_URL", ""),
        ).strip()

        if not database_url:
            raise ValueError(
                "Thiếu SOURCE_DATABASE_URL"
            )

        if not database_url.startswith(
            ("postgresql://", "postgresql+psycopg://")
        ):
            raise ValueError(
                "SOURCE_DATABASE_URL phải là PostgreSQL"
            )

        return SourceSettings(
            provider="postgres",
            database_url=database_url,
            bigquery_project_id=None,
            bigquery_dataset_id=None,
            bigquery_location=bigquery_location,
        )

    project_id = os.getenv(
        "BIGQUERY_PROJECT_ID",
        "",
    ).strip()
    dataset_id = os.getenv(
        "BIGQUERY_DATASET_ID",
        "",
    ).strip()

    if not project_id:
        raise ValueError(
            "Thiếu BIGQUERY_PROJECT_ID"
        )

    if not dataset_id:
        raise ValueError(
            "Thiếu BIGQUERY_DATASET_ID"
        )

    return SourceSettings(
        provider="bigquery",
        database_url=None,
        bigquery_project_id=project_id,
        bigquery_dataset_id=dataset_id,
        bigquery_location=bigquery_location,
    )