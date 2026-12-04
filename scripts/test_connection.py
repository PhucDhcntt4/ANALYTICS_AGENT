"""Kiểm tra kết nối PostgreSQL nguồn dành cho pipeline export."""

from pipelines.source_database import check_source_connection


def main() -> None:
    result = check_source_connection()

    print(f"Database: {result['database_name']}")
    print(f"User: {result['database_user']}")
    print(f"Read only: {result['read_only']}")
    print(f"PostgreSQL: {result['server_version']}")

    if result["read_only"] != "on":
        raise RuntimeError("Nguồn export chưa ở chế độ read-only")

    print("Source connection check OK")


if __name__ == "__main__":
    main()
