"""Kiểm tra PostgreSQL nguồn dành riêng cho pipeline export."""

from __future__ import annotations

from sqlalchemy import text

from pipelines.source_database import get_source_engine


def main() -> None:
    engine = get_source_engine()

    with engine.connect() as connection:
        identity = connection.execute(
            text(
                """
                SELECT
                    current_database() AS database_name,
                    current_user AS database_user,
                    current_setting('transaction_read_only') AS read_only
                """
            )
        ).mappings().one()

        views = connection.execute(
            text(
                """
                SELECT table_name
                FROM information_schema.views
                WHERE table_schema = 'analytics'
                ORDER BY table_name
                """
            )
        ).scalars().all()

    print(f"Database: {identity['database_name']}")
    print(f"User: {identity['database_user']}")
    print(f"Read only: {identity['read_only']}")
    print(f"Analytics views: {', '.join(views)}")

    if identity["database_user"] != "ai_analyst":
        raise RuntimeError("SOURCE_DATABASE_URL chưa sử dụng tài khoản ai_analyst")
    if identity["read_only"] != "on":
        raise RuntimeError("Tài khoản ai_analyst chưa ở chế độ read-only")
    if set(views) != {"stores", "orders", "products", "order_items"}:
        raise RuntimeError("Analytics views chưa đầy đủ")

    print("Source database check OK")


if __name__ == "__main__":
    main()

