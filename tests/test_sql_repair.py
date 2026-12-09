from src.pipeline_v2.sql_repair import SQLRepairTracker
from src.sql_plan import SQLPlan


def plan(sql: str = "SELECT * FROM data_analytics.order_items") -> SQLPlan:
    return SQLPlan(
        status="sql",
        sql=sql,
        parameters=[],
        clarification="",
        explanation="test",
    )


def metadata() -> dict:
    return {
        "tables": {
            "order_items": {
                "description": "Fact table",
                "primary_key": "line_id",
                "columns": {
                    "ngay_gio_don": {
                        "data_type": "TIMESTAMP",
                        "semantic": "time",
                        "description": "Order time",
                    }
                },
            }
        }
    }


def test_repair_payload_contains_error_location_schema_and_history():
    tracker = SQLRepairTracker(metadata())
    current = plan()
    tracker.register_candidate(current)
    diagnostic = tracker.capture(
        "dry_run",
        RuntimeError(
            "No matching signature for operator < for argument types: "
            "TIMESTAMP, DATE at [1:1305]"
        ),
        current,
    )
    payload = tracker.repair_payload(
        question="monthly report",
        plan=current,
        diagnostic=diagnostic,
        unified_plan={
            "method": "monthly revenue",
            "requirements": ["Preserve month grain"],
            "assumptions": [],
        },
        request_policy={"read_only": True},
    )

    assert diagnostic.category == "type_mismatch"
    assert diagnostic.source == "bigquery"
    assert diagnostic.location == "at [1:1305]"
    assert payload["latest_sql_plan"]["sql"] == current.sql
    assert payload["relevant_schema"]["order_items"]["columns"]["ngay_gio_don"]["data_type"] == "TIMESTAMP"
    assert payload["failed_repairs"][-1]["signature"] == diagnostic.signature
    assert payload["immutable_business_contract"]["requirements"] == [
        "Preserve month grain"
    ]


def test_duplicate_failed_sql_is_detected_without_another_api_cycle():
    tracker = SQLRepairTracker(metadata())
    current = plan()
    first_hash, duplicate, count = tracker.register_candidate(current)
    assert not duplicate and count == 1
    tracker.capture("dry_run", RuntimeError("Syntax error at [1:8]"), current)
    second_hash, duplicate, count = tracker.register_candidate(current)
    assert first_hash == second_hash
    assert duplicate and count == 2
    repeated = tracker.capture(
        "dry_run",
        RuntimeError("SQL repair repeated a previously failed candidate"),
        current,
    )
    assert tracker.should_switch_model(repeated)
    assert tracker.should_stop(repeated)


def test_business_verification_is_not_sent_to_sql_repair():
    tracker = SQLRepairTracker(metadata())
    diagnostic = tracker.capture(
        "grouped_reference",
        RuntimeError("Grouped key set mismatch"),
        plan(),
    )
    assert diagnostic.category == "business_verification"
    assert not diagnostic.repairable


def test_sqlglot_parse_error_is_classified_separately():
    tracker = SQLRepairTracker(metadata())
    diagnostic = tracker.capture(
        "unified_planning",
        RuntimeError(
            "Không phân tích được GoogleSQL (sqlglot; BigQuery dialect): "
            "line 1, col 247; Expecting ); token=']'"
        ),
        plan("SELECT * FROM UNNEST([DATE('2026-01-01']"),
    )
    assert diagnostic.category == "sql_parse"
    assert diagnostic.source == "sqlglot"
    assert diagnostic.location == "line 1, col 247"
    assert diagnostic.repairable


def test_sql_guard_safety_rejection_is_never_auto_repaired():
    tracker = SQLRepairTracker(metadata())
    diagnostic = tracker.capture(
        "dry_run",
        RuntimeError("Không cho phép DML trong truy vấn read-only"),
        plan("DELETE FROM data_analytics.order_items WHERE TRUE"),
    )
    assert diagnostic.category == "safety_policy"
    assert diagnostic.source == "sql_guard"
    assert not diagnostic.repairable
