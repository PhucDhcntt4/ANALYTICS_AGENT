import json

from src.sql_audit import sql_audit_path, write_sql_audit


def test_sql_audit_writes_formatted_json_array(tmp_path, monkeypatch) -> None:
    path = tmp_path / "sql_queries.json"
    monkeypatch.setenv("SQL_AUDIT_LOG_PATH", str(path))

    write_sql_audit(
        event="sql_generated",
        request_id="request-1",
        question="Tổng doanh thu năm 2025?",
        sql="SELECT SUM(thanh_tien) FROM data_analytics.order_items",
        parameters={"year": "2025"},
        attempt=1,
        explanation="Tính tổng doanh thu.",
    )

    content = path.read_text(encoding="utf-8")
    assert content.startswith("[\n  {")
    record = json.loads(content)[0]
    assert record["event"] == "sql_generated"
    assert record["request_id"] == "request-1"
    assert record["question"] == "Tổng doanh thu năm 2025?"
    assert "SUM(thanh_tien)" in record["sql"]
    assert record["parameters"] == {"year": "2025"}

    write_sql_audit(
        event="sql_executed",
        request_id="request-1",
        question="Tổng doanh thu năm 2025?",
        sql="SELECT SUM(thanh_tien) FROM data_analytics.order_items",
        parameters={"year": "2025"},
        attempt=1,
    )
    assert len(json.loads(path.read_text(encoding="utf-8"))) == 2


def test_empty_audit_path_disables_file(monkeypatch) -> None:
    monkeypatch.setenv("SQL_AUDIT_LOG_PATH", "")
    assert sql_audit_path() is None
