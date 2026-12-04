"""Kiểm tra DuckDB và PyArrow trong môi trường hiện tại."""

from __future__ import annotations

import duckdb
import pyarrow


def main() -> None:
    connection = duckdb.connect(":memory:")

    try:
        version, answer = connection.execute(
            """
            SELECT
                version() AS duckdb_version,
                42 AS answer
            """
        ).fetchone()
    finally:
        connection.close()

    print(f"DuckDB: {version}")
    print(f"PyArrow: {pyarrow.__version__}")
    print(f"Answer: {answer}")

    if answer != 42:
        raise RuntimeError("DuckDB trả kết quả không đúng")

    print("DuckDB check OK")


if __name__ == "__main__":
    main()