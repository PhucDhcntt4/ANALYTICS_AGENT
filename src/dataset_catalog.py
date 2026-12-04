"""Đọc và kiểm tra Dataset Catalog dành cho Parquet/DuckDB."""

from __future__ import annotations

import copy
import glob
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[1]

CATALOG_PATH = (
    ROOT
    / "semantics"
    / "dataset_catalog.yaml"
)

NAME_PATTERN = re.compile(
    r"^[a-z_][a-z0-9_]*$"
)

REQUIRED_DATASETS = {
    "orders",
    "sales_items",
    "stores",
    "products",
    "customers",
}


class DatasetCatalogError(ValueError):
    """Dataset Catalog không hợp lệ."""


def _resolve_safe_path(
    data_lake_root: Path,
    relative_value: str,
    *,
    field_name: str,
) -> Path:
    if not isinstance(relative_value, str):
        raise DatasetCatalogError(
            f"{field_name} phải là chuỗi"
        )

    relative_path = Path(relative_value)

    if relative_path.is_absolute():
        raise DatasetCatalogError(
            f"{field_name} không được là đường dẫn tuyệt đối"
        )

    if ".." in relative_path.parts:
        raise DatasetCatalogError(
            f"{field_name} không được chứa '..'"
        )

    resolved_path = (
        data_lake_root
        / relative_path
    ).resolve()

    try:
        resolved_path.relative_to(
            data_lake_root
        )
    except ValueError as exc:
        raise DatasetCatalogError(
            f"{field_name} nằm ngoài data_lake"
        ) from exc

    return resolved_path


def _validate_columns(
    dataset_name: str,
    dataset: dict[str, Any],
) -> None:
    columns = dataset.get("columns")

    if not isinstance(columns, dict) or not columns:
        raise DatasetCatalogError(
            f"Dataset {dataset_name} thiếu columns"
        )

    for column_name, column in columns.items():
        if not NAME_PATTERN.fullmatch(column_name):
            raise DatasetCatalogError(
                f"Tên cột không hợp lệ: "
                f"{dataset_name}.{column_name}"
            )

        if not isinstance(column, dict):
            raise DatasetCatalogError(
                f"Định nghĩa cột không hợp lệ: "
                f"{dataset_name}.{column_name}"
            )

        if not isinstance(column.get("type"), str):
            raise DatasetCatalogError(
                f"Cột {dataset_name}.{column_name} "
                "thiếu type"
            )

        if not isinstance(
            column.get("nullable"),
            bool,
        ):
            raise DatasetCatalogError(
                f"Cột {dataset_name}.{column_name} "
                "thiếu nullable"
            )

        source_column = column.get(
            "source",
            column_name,
        )

        if (
            not isinstance(source_column, str)
            or not NAME_PATTERN.fullmatch(
                source_column
            )
        ):
            raise DatasetCatalogError(
                "Tên cột nguồn không hợp lệ:"
                f"{dataset_name}.{column_name}"
                f"-> {source_column}"
            )

    primary_key = dataset.get("primary_key")

    if primary_key not in columns:
        raise DatasetCatalogError(
            f"Primary key của {dataset_name} "
            "không tồn tại trong columns"
        )


def _validate_manifest(
    dataset_name: str,
    manifest_path: Path,
) -> dict[str, Any]:
    if not manifest_path.exists():
        raise DatasetCatalogError(
            f"Không tìm thấy manifest: {manifest_path}"
        )

    try:
        manifest = json.loads(
            manifest_path.read_text(
                encoding="utf-8"
            )
        )
    except (
        OSError,
        json.JSONDecodeError,
    ) as exc:
        raise DatasetCatalogError(
            f"Không đọc được manifest: {manifest_path}"
        ) from exc

    if manifest.get("dataset") != dataset_name:
        raise DatasetCatalogError(
            f"Manifest của {dataset_name} "
            "khai báo sai dataset"
        )

    return manifest


def _validate_dataset(
    dataset_name: str,
    dataset: dict[str, Any],
    data_lake_root: Path,
) -> dict[str, Any]:
    if not NAME_PATTERN.fullmatch(dataset_name):
        raise DatasetCatalogError(
            f"Tên dataset không hợp lệ: {dataset_name}"
        )

    if not isinstance(dataset, dict):
        raise DatasetCatalogError(
            f"Dataset {dataset_name} phải là dictionary"
        )

    expected_logical_name = (
        f"analytics.{dataset_name}"
    )

    if (
        dataset.get("logical_name")
        != expected_logical_name
    ):
        raise DatasetCatalogError(
            f"logical_name của {dataset_name} "
            f"phải là {expected_logical_name}"
        )

    if dataset.get("format") != "parquet":
        raise DatasetCatalogError(
            f"Dataset {dataset_name} "
            "chỉ được sử dụng Parquet"
        )

    if dataset.get("kind") not in {
        "fact",
        "dimension",
    }:
        raise DatasetCatalogError(
            f"kind của {dataset_name} không hợp lệ"
        )

    if not isinstance(
        dataset.get("hive_partitioning"),
        bool,
    ):
        raise DatasetCatalogError(
            f"Dataset {dataset_name} "
            "thiếu hive_partitioning"
        )

    _validate_columns(
        dataset_name,
        dataset,
    )

    location = dataset.get("location")

    if (
        not isinstance(location, str)
        or not location.lower().endswith(
            ".parquet"
        )
    ):
        raise DatasetCatalogError(
            f"location của {dataset_name} "
            "phải trỏ đến Parquet"
        )

    resolved_location = _resolve_safe_path(
        data_lake_root,
        location,
        field_name=f"{dataset_name}.location",
    )

    matched_files = sorted(
        glob.glob(str(resolved_location))
    )

    if not matched_files:
        raise DatasetCatalogError(
            f"Không tìm thấy Parquet cho "
            f"{dataset_name}: {resolved_location}"
        )

    validated = copy.deepcopy(dataset)

    validated["resolved_location"] = str(
        resolved_location
    ).replace("\\", "/")

    validated["matched_files"] = [
        str(Path(file_path).resolve()).replace(
            "\\",
            "/",
        )
        for file_path in matched_files
    ]

    manifest_value = dataset.get("manifest")

    if manifest_value is not None:
        manifest_path = _resolve_safe_path(
            data_lake_root,
            manifest_value,
            field_name=f"{dataset_name}.manifest",
        )

        manifest = _validate_manifest(
            dataset_name,
            manifest_path,
        )

        validated["resolved_manifest"] = str(
            manifest_path
        ).replace("\\", "/")

        validated["manifest_data"] = manifest

    return validated


def _validate_relationships(
    relationships: Any,
    datasets: dict[str, Any],
) -> None:
    if not isinstance(relationships, list):
        raise DatasetCatalogError(
            "relationships phải là danh sách"
        )

    relationship_names: set[str] = set()

    for relationship in relationships:
        if not isinstance(relationship, dict):
            raise DatasetCatalogError(
                "Relationship phải là dictionary"
            )

        name = relationship.get("name")

        if (
            not isinstance(name, str)
            or not NAME_PATTERN.fullmatch(name)
        ):
            raise DatasetCatalogError(
                f"Tên relationship không hợp lệ: {name}"
            )

        if name in relationship_names:
            raise DatasetCatalogError(
                f"Relationship bị trùng: {name}"
            )

        relationship_names.add(name)

        for field_name in ("from", "to"):
            reference = relationship.get(
                field_name
            )

            if (
                not isinstance(reference, str)
                or reference.count(".") != 1
            ):
                raise DatasetCatalogError(
                    f"Reference không hợp lệ: {reference}"
                )

            dataset_name, column_name = (
                reference.split(".", 1)
            )

            if dataset_name not in datasets:
                raise DatasetCatalogError(
                    f"Dataset chưa tồn tại: "
                    f"{dataset_name}"
                )

            if (
                column_name
                not in datasets[dataset_name]["columns"]
            ):
                raise DatasetCatalogError(
                    f"Cột chưa tồn tại: {reference}"
                )

        if relationship.get(
            "relationship"
        ) not in {
            "many_to_one",
            "one_to_many",
            "one_to_one",
        }:
            raise DatasetCatalogError(
                f"Loại relationship không hợp lệ: {name}"
            )


@lru_cache(maxsize=1)
def load_dataset_catalog() -> dict[str, Any]:
    if not CATALOG_PATH.exists():
        raise DatasetCatalogError(
            f"Không tìm thấy Dataset Catalog: "
            f"{CATALOG_PATH}"
        )

    try:
        raw_catalog = yaml.safe_load(
            CATALOG_PATH.read_text(
                encoding="utf-8"
            )
        )
    except (OSError, yaml.YAMLError) as exc:
        raise DatasetCatalogError(
            "Không đọc được Dataset Catalog"
        ) from exc

    if not isinstance(raw_catalog, dict):
        raise DatasetCatalogError(
            "Dataset Catalog phải là dictionary"
        )

    if raw_catalog.get("version") != 1:
        raise DatasetCatalogError(
            "Chỉ hỗ trợ Dataset Catalog version 1"
        )

    if raw_catalog.get("engine") != "duckdb":
        raise DatasetCatalogError(
            "Dataset Catalog phải dùng DuckDB"
        )

    if raw_catalog.get("schema_name") != "analytics":
        raise DatasetCatalogError(
            "schema_name phải là analytics"
        )

    data_lake_value = raw_catalog.get(
        "data_lake_root"
    )

    data_lake_root = _resolve_safe_path(
        ROOT,
        data_lake_value,
        field_name="data_lake_root",
    )

    expected_root = (
        ROOT / "data_lake"
    ).resolve()

    if data_lake_root != expected_root:
        raise DatasetCatalogError(
            "data_lake_root phải là data_lake"
        )

    raw_datasets = raw_catalog.get("datasets")

    if not isinstance(raw_datasets, dict):
        raise DatasetCatalogError(
            "Dataset Catalog thiếu datasets"
        )

    dataset_names = set(raw_datasets)

    missing = REQUIRED_DATASETS - dataset_names
    unexpected = dataset_names - REQUIRED_DATASETS

    if missing:
        raise DatasetCatalogError(
            f"Thiếu datasets: {sorted(missing)}"
        )

    if unexpected:
        raise DatasetCatalogError(
            f"Datasets chưa được phê duyệt: "
            f"{sorted(unexpected)}"
        )

    validated_datasets = {
        name: _validate_dataset(
            name,
            definition,
            data_lake_root,
        )
        for name, definition
        in raw_datasets.items()
    }

    relationships = raw_catalog.get(
        "relationships",
        [],
    )

    _validate_relationships(
        relationships,
        validated_datasets,
    )

    return {
        **raw_catalog,
        "data_lake_root": str(
            data_lake_root
        ).replace("\\", "/"),
        "datasets": validated_datasets,
    }


def dataset_spec(
    dataset_name: str,
) -> dict[str, Any]:
    datasets = load_dataset_catalog()[
        "datasets"
    ]

    try:
        return datasets[dataset_name]
    except KeyError as exc:
        raise DatasetCatalogError(
            f"Dataset chưa được phê duyệt: "
            f"{dataset_name}"
        ) from exc