"""Run Question -> AnalysisPlan -> SQLPlan without querying BigQuery."""

from __future__ import annotations

import argparse

from src.analysis_planner import plan_analysis
from src.sql_generator import generate_sql


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a validated analysis plan and guarded SQL plan."
    )
    parser.add_argument("question", help="Analytics question in natural language")
    args = parser.parse_args()

    analysis_plan = plan_analysis(args.question)
    sql_plan = generate_sql(analysis_plan)
    print("AnalysisPlan:")
    print(analysis_plan.model_dump_json(indent=2))
    print("\nSQLPlan:")
    print(sql_plan.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
