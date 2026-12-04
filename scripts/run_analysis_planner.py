"""Chạy thử tầng Analysis Planner mà không truy vấn BigQuery."""

from __future__ import annotations

import argparse

from src.analysis_planner import plan_analysis


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("question", help="Câu hỏi phân tích")
    args = parser.parse_args()
    plan = plan_analysis(args.question)
    print(plan.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
