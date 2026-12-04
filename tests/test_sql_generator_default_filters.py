import json
from types import SimpleNamespace

from src.analysis_plan import AnalysisPlan
import src.sql_generator as generator_module
from src.sql_generator import generate_sql


class SequenceModels:
    def __init__(self, outputs):
        self.outputs = outputs
        self.requests = []

    def generate_content(self, **kwargs):
        self.requests.append(kwargs)
        output = self.outputs[len(self.requests) - 1]
        return SimpleNamespace(text=json.dumps(output, ensure_ascii=False))


class FakeClient:
    def __init__(self, outputs):
        self.models = SequenceModels(outputs)


def _plan():
    return AnalysisPlan.model_validate(
        {
            "status": "analysis",
            "entity": "sales",
            "metrics": [{"name": "sales_amount", "alias": "doanh_thu"}],
            "time_range": {
                "field": "order_items.ngay_gio_don",
                "start": "2025-01-01T00:00:00+07:00",
                "end": "2026-01-01T00:00:00+07:00",
            },
            "explanation": "Revenue in 2025.",
        }
    )


def _output(*, include_default):
    default_sql = (
        " AND COALESCE(oi.is_ban_si, FALSE) != @is_ban_si"
        if include_default
        else ""
    )
    parameters = [
        {
            "name": "start_date",
            "value": "2025-01-01T00:00:00+07:00",
            "data_type": "timestamp",
        },
        {
            "name": "end_date",
            "value": "2026-01-01T00:00:00+07:00",
            "data_type": "timestamp",
        },
    ]
    if include_default:
        parameters.append(
            {"name": "is_ban_si", "value": "true", "data_type": "boolean"}
        )
    return {
        "status": "sql",
        "sql": (
            "SELECT SUM(COALESCE(oi.thanh_tien, 0)) AS doanh_thu "
            "FROM data_analytics.order_items AS oi "
            "WHERE oi.ngay_gio_don >= @start_date "
            "AND oi.ngay_gio_don < @end_date"
            + default_sql
        ),
        "parameters": parameters,
        "clarification": "",
        "explanation": "Revenue query.",
    }


def test_llm_fallback_receives_and_repairs_default_filters(monkeypatch):
    monkeypatch.setattr(generator_module, "compile_plan", lambda *args: None)
    audit_events = []
    monkeypatch.setattr(
        generator_module,
        "write_sql_audit",
        lambda **payload: audit_events.append(payload),
    )
    client = FakeClient(
        [_output(include_default=False), _output(include_default=True)]
    )

    result = generate_sql(
        _plan(),
        ai_client=client,
        audit_context={"request_id": "request-1", "question": "Doanh thu?"},
    )

    assert "is_ban_si" in result.sql
    assert len(client.models.requests) == 2
    initial_payload = json.loads(client.models.requests[0]["contents"])
    assert initial_payload["metadata"]["default_filters"]["order_items"][0][
        "field"
    ] == "order_items.is_ban_si"
    repair_prompt = client.models.requests[1]["contents"]
    assert "Mandatory default business-filter checklist" in repair_prompt
    assert "order_items.is_ban_si" in repair_prompt
    assert [event["event"] for event in audit_events] == [
        "sql_candidate",
        "sql_validation_failed",
        "sql_candidate",
    ]
