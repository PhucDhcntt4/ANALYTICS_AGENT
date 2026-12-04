from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from src.agent import ask_analytics
from src.duckdb_executor import execute_duckdb_sql
from decimal import Decimal, InvalidOperation

GOLDEN_FILE = Path("evaluation/golden_cases.yaml")
RESULTS_DIR = Path("evaluation/results")


def to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None

    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def values_equal(
    expected: Any,
    actual: Any,
    tolerance: Decimal,
) -> bool:
    expected_number = to_decimal(expected)
    actual_number = to_decimal(actual)

    if (
        expected_number is not None
        and actual_number is not None
    ):
        return (
            abs(expected_number - actual_number)
            <= tolerance
        )

    return expected == actual


def compare_rows(
    reference_rows: list[dict[str, Any]],
    agent_rows: list[dict[str, Any]],
    tolerance: float,
) -> bool:
    """So sánh không phụ thuộc thứ tự và bỏ qua cột Agent trả thêm."""

    if len(reference_rows) != len(agent_rows):
        return False

    if not reference_rows:
        return not agent_rows

    expected_columns = list(reference_rows[0])
    remaining_rows = list(agent_rows)
    decimal_tolerance = Decimal(str(tolerance))

    for reference_row in reference_rows:
        matched_index = None

        for index, agent_row in enumerate(
            remaining_rows
        ):
            if not all(
                column in agent_row
                and values_equal(
                    reference_row[column],
                    agent_row[column],
                    decimal_tolerance,
                )
                for column in expected_columns
            ):
                continue

            matched_index = index
            break

        if matched_index is None:
            return False

        remaining_rows.pop(matched_index)

    return True


def evaluate_case(case: dict[str, Any]) -> dict[str, Any]:
    print(f"\n[{case['id']}] {case['question']}")

    reference_result = None

    if case.get("reference_sql"):
        reference_result = execute_duckdb_sql(
            case["reference_sql"],
            max_rows=50,
        )

    agent_result = ask_analytics(case["question"])

    expected_status = case["expected_status"]
    actual_status = agent_result.get("status")

    expected_views = set(case.get("expected_views", []))
    actual_views = set(
        agent_result.get("data", {}).get(
            "referenced_views",
            [],
        )
    )

    status_match = actual_status == expected_status
    views_match = expected_views.issubset(actual_views)

    result_match = None

    if reference_result is not None:
        agent_rows = agent_result.get("data", {}).get(
            "rows",
            [],
        )

    result_match = compare_rows(
        reference_result["rows"],
        agent_rows,
        tolerance=case.get("tolerance", 0),
    )

    passed = (
        status_match
        and views_match
        and result_match is not False
    )

    print(f"  Expected status: {expected_status}")
    print(f"  Actual status:   {actual_status}")
    print(f"  Expected views:  {sorted(expected_views)}")
    print(f"  Actual views:    {sorted(actual_views)}")
    print(f"  Status match:    {status_match}")
    print(f"  Views match:     {views_match}")
    print(f"  Result match:    {result_match}")
    print(f"  Passed:          {passed}")

    return {
        "id": case["id"],
        "question": case["question"],
        "passed": passed,
        "status_match": status_match,
        "views_match": views_match,
        "result_match": result_match,
        "expected_status": expected_status,
        "actual_status": actual_status,
        "expected_views": sorted(expected_views),
        "actual_views": sorted(actual_views),
        "business_rules": case.get("business_rules", []),
        "reference": reference_result,
        "agent": agent_result,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--case",
        help="Chỉ chạy một golden case theo id",
    )
    args = parser.parse_args()

    with GOLDEN_FILE.open(
        "r",
        encoding="utf-8",
    ) as file:
        document = yaml.safe_load(file)

    cases = document["cases"]

    if args.case:
        cases = [
            case
            for case in cases
            if case["id"] == args.case
        ]

        if not cases:
            raise SystemExit(
                f"Không tìm thấy golden case: {args.case}"
            )

    results = []

    for case in cases:
        try:
            results.append(evaluate_case(case))
        except Exception as exc:
            print(
                f"\n[{case['id']}] ERROR: "
                f"{type(exc).__name__}: {exc}"
            )

            results.append(
                {
                    "id": case["id"],
                    "question": case["question"],
                    "passed": False,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
            )

    passed_count = sum(
        1 for result in results
        if result["passed"]
    )

    report = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "total": len(results),
        "passed": passed_count,
        "failed": len(results) - passed_count,
        "results": results,
    }

    RESULTS_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    output = RESULTS_DIR / (
        "golden_eval_"
        + datetime.now().strftime("%Y%m%d_%H%M%S")
        + ".json"
    )

    output.write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )

    print("\nGolden evaluation:")
    print(f"  Total:  {report['total']}")
    print(f"  Passed: {report['passed']}")
    print(f"  Failed: {report['failed']}")
    print(f"  Report: {output}")


if __name__ == "__main__":
    main()