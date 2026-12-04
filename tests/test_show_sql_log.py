import json

from scripts.show_sql_log import _records


def test_records_filters_request_and_returns_tail(tmp_path) -> None:
    path = tmp_path / "audit.json"
    rows = [
        {"request_id": "a", "event": "sql_generated", "sql": "SELECT 1"},
        {"request_id": "b", "event": "sql_generated", "sql": "SELECT 2"},
        {"request_id": "a", "event": "sql_executed", "sql": "SELECT 1"},
    ]
    path.write_text(json.dumps(rows, indent=2), encoding="utf-8")

    result = _records(
        path,
        tail=10,
        request_id="a",
        event=None,
    )

    assert [row["event"] for row in result] == [
        "sql_generated",
        "sql_executed",
    ]
