"""Hợp đồng chung cho nguồn dữ liệu của Bronze pipeline."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

import pyarrow as pa


Row = dict[str, Any]
RowBatch = list[Row]


@dataclass(frozen=True)
class SourceConnectionInfo:
    provider: str
    source_name: str
    identity: str
    read_only: bool
    is_replica: bool | None


@dataclass(frozen=True)
class FactSummary:
    table_name: str
    row_count: int
    min_date: datetime
    max_date: datetime


@runtime_checkable
class SourceProvider(Protocol):
    """Các khả năng mà một nguồn Bronze phải cung cấp."""

    @property
    def provider_name(self) -> str:
        """Tên provider: postgres hoặc bigquery."""

    def check_connection(
        self,
    ) -> SourceConnectionInfo:
        """Kiểm tra kết nối và chế độ chỉ đọc."""

    def get_arrow_schema(
        self,
        table_name: str,
    ) -> pa.Schema:
        """Trả về schema chuẩn dùng để ghi Parquet."""

    def read_fact_summary(
        self,
        table_name: str,
    ) -> FactSummary:
        """Đọc số dòng và khoảng thời gian của fact table."""

    def iter_reference_batches(
        self,
        table_name: str,
        batch_size: int,
    ) -> Iterator[RowBatch]:
        """Đọc bảng danh mục theo từng batch."""

    def iter_fact_batches(
        self,
        table_name: str,
        start_date: datetime,
        end_date: datetime,
        batch_size: int,
    ) -> Iterator[RowBatch]:
        """Đọc orders hoặc order_items theo khoảng thời gian."""