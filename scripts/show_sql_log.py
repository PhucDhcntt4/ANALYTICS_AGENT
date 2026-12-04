"""Pretty-print the append-only SQL audit log."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from src.sql_audit import (
    migrate_legacy_sql_audit,
    read_sql_audit_records,
    sql_audit_path,
)


def _records(
    path: Path,
    *,
    tail: int,
    request_id: str | None,
    event: str | None,
) -> list[dict[str, Any]]:
    selected = [
        record
        for record in read_sql_audit_records(path)
        if (not request_id or record.get("request_id") == request_id)
        and (not event or record.get("event") == event)
    ]
    return selected[-tail:]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Hiển thị SQL audit log dưới dạng JSON đã căn lề.",
    )
    parser.add_argument(
        "--tail",
        type=int,
        default=10,
        help="Số bản ghi cuối cần hiển thị (mặc định: 10).",
    )
    parser.add_argument(
        "--request-id",
        help="Chỉ hiển thị các sự kiện thuộc request_id này.",
    )
    parser.add_argument(
        "--event",
        choices=[
            "sql_candidate",
            "sql_validation_failed",
            "sql_generated",
            "sql_executed",
            "sql_execution_failed",
            "sql_rejected",
        ],
        help="Chỉ hiển thị một loại sự kiện.",
    )
    args = parser.parse_args()
    if args.tail < 1:
        parser.error("--tail phải lớn hơn hoặc bằng 1")

    path = migrate_legacy_sql_audit() or sql_audit_path()
    if path is None:
        raise SystemExit("SQL audit log đang bị tắt trong cấu hình.")
    if not path.is_file():
        raise SystemExit(f"Chưa tìm thấy SQL audit log: {path}")

    records = _records(
        path,
        tail=args.tail,
        request_id=args.request_id,
        event=args.event,
    )
    print(json.dumps(records, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
