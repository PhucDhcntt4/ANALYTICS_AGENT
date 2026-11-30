"""Gọi Gemini tạo SQL plan rồi kiểm tra SQL; chưa thực thi truy vấn."""

import sys
from pprint import pprint

from src.planner import plan_sql
from src.tools import validate_sql


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    plan = plan_sql(
        "Tổng doanh thu của Cửa hàng A trong tháng 10/2026 là bao nhiêu?"
    )
    pprint(plan.model_dump())

    if plan.status == "clarify":
        print(f"Gemini cần làm rõ: {plan.clarification}")
        return

    validation = validate_sql(plan.sql)
    pprint(validation)
    if not validation["valid"]:
        raise RuntimeError(f"Gemini sinh SQL không hợp lệ: {validation['error']}")
    print("Gemini SQL Planner OK")


if __name__ == "__main__":
    main()



