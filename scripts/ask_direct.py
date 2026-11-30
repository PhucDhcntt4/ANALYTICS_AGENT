"""Chạy toàn bộ Analytics Agent trực tiếp từ command line."""

from __future__ import annotations

import json
import logging
import sys

from src.agent import ask_analytics


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    question = " ".join(sys.argv[1:]).strip()
    if not question:
        print('Cách dùng: python -m scripts.ask_direct "Câu hỏi phân tích"')
        raise SystemExit(2)

    print(
        "Đang phân tích câu hỏi và truy vấn dữ liệu...",
        file=sys.stderr,
        flush=True,
    )
    result = ask_analytics(question)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))

    if result["status"] == "error":
        raise SystemExit(1)


if __name__ == "__main__":
    main()

