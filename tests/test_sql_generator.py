import json
from types import SimpleNamespace

import pytest

from src.analysis_plan import AnalysisPlan, DimensionRequest
from src.semantic import catalog
from src.sql_generator import (
    SQLGenerationError,
    build_sql_metadata,
    generate_sql,
    validate_generated_sql,
)
from src.sql_plan import SQLPlan


class SequenceModels:
    def __init__(self, outputs: list[dict]) -> None:
        self.outputs = outputs
        self.requests: list[dict] = []

    def generate_content(self, **kwargs):
        self.requests.append(kwargs)
        output = self.outputs[len(self.requests) - 1]
        return SimpleNamespace(text=json.dumps(output, ensure_ascii=False))


class FakeGeminiClient:
    def __init__(self, outputs: list[dict]) -> None:
        self.models = SequenceModels(outputs)


def analysis_plan() -> AnalysisPlan:
    return AnalysisPlan.model_validate(
        {
            "status": "analysis",
            "entity": "sales",
            "metrics": [{"name": "sales_amount", "alias": "doanh_thu"}],
            "dimensions": [
                {
                    "field": "order_items.ngay_gio_don",
                    "time_grain": "month",
                    "alias": "thang",
                },
                {"field": "order_items.kenh", "alias": "nhom_kenh"},
            ],
            "filters": [],
            "concepts": ["valid_sale"],
            "time_range": {
                "field": "order_items.ngay_gio_don",
                "start": "2025-01-01T00:00:00+07:00",
                "end": "2026-01-01T00:00:00+07:00",
            },
            "sort": [{"field": "thang", "direction": "asc"}],
            "clarification": "",
            "explanation": "Revenue by month and channel group.",
        }
    )


def valid_sql() -> str:
    return """
    SELECT
      DATE_TRUNC(DATE(oi.ngay_gio_don, 'Asia/Ho_Chi_Minh'), MONTH) AS thang,
      oi.kenh AS nhom_kenh,
      SUM(IF(oi.loai_don = '__BAN__', oi.thanh_tien, 0)) AS doanh_thu
    FROM data_analytics.order_items AS oi
    WHERE oi.ngay_gio_don >= @start_date
      AND oi.ngay_gio_don < @end_date
    GROUP BY thang, nhom_kenh
    ORDER BY thang ASC
    """.replace("__BAN__", "B\u00e1n")


def sql_output(sql: str | None = None) -> dict:
    return {
        "status": "sql",
        "sql": sql or valid_sql(),
        "parameters": [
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
        ],
        "clarification": "",
        "explanation": "Compile metrics and dimensions from the plan.",
    }


def test_generate_sql_from_validated_analysis_plan() -> None:
    client = FakeGeminiClient([sql_output()])
    result = generate_sql(analysis_plan(), ai_client=client)
    assert result.status == "sql"
    assert "AS doanh_thu" in result.sql
    assert {item.name for item in result.parameters} == {"start_date", "end_date"}
    request = client.models.requests[0]
    payload = json.loads(request["contents"])
    assert "current_question" not in payload
    assert set(payload) == {"analysis_plan", "metadata"}
    assert set(payload["metadata"]["metrics"]) == {"sales_amount"}
    assert request["config"]["response_json_schema"]["title"] == "SQLPlan"


def test_sql_metadata_only_contains_selected_business_components() -> None:
    metadata = build_sql_metadata(analysis_plan(), catalog())
    assert set(metadata["metrics"]) == {"sales_amount"}
    assert set(metadata["concepts"]) == {"valid_sale"}
    assert set(metadata["tables"]) == {"order_items"}
    assert "expression" in metadata["metrics"]["sales_amount"]
    wholesale_filter = metadata["default_filters"]["order_items"][0]
    assert wholesale_filter["field"] == "order_items.is_ban_si"
    assert wholesale_filter["operator"] == "ne"
    assert wholesale_filter["value"] is True


def test_sql_metadata_infers_unregistered_catalog_dimension() -> None:
    plan = analysis_plan().model_copy(
        update={
            "dimensions": [
                DimensionRequest(
                    field="customers.id",
                    alias="customer_id",
                )
            ],
            "sort": [],
        }
    )
    metadata = build_sql_metadata(plan, catalog())

    inferred = metadata["dimensions"]["customers.id"]
    assert inferred["type"] == "categorical"
    assert inferred["inferred_from_schema"] is True
    assert set(metadata["tables"]) == {"customers", "order_items"}


def test_missing_output_alias_is_rejected() -> None:
    broken = valid_sql().replace("AS doanh_thu", "AS wrong_alias")
    with pytest.raises(SQLGenerationError, match="missing output aliases"):
        validate_generated_sql(analysis_plan(), SQLPlan.model_validate(sql_output(broken)))


def test_missing_time_parameter_is_rejected() -> None:
    broken = valid_sql().replace("AND oi.ngay_gio_don < @end_date", "")
    output = sql_output(broken)
    output["parameters"] = output["parameters"][:1]
    with pytest.raises(SQLGenerationError, match="missing parameter @end_date"):
        validate_generated_sql(analysis_plan(), SQLPlan.model_validate(output))


def test_equivalent_timestamp_timezone_is_accepted() -> None:
    output = sql_output()
    output["parameters"][0]["value"] = "2024-12-31T17:00:00Z"
    output["parameters"][1]["value"] = "2025-12-31T17:00:00Z"

    validate_generated_sql(
        analysis_plan(),
        SQLPlan.model_validate(output),
    )


def test_wrong_time_parameter_reports_expected_and_actual() -> None:
    output = sql_output()
    output["parameters"][0]["value"] = "2024-01-01T00:00:00+07:00"

    with pytest.raises(
        SQLGenerationError,
        match="expected=.*2025-01-01.*actual=.*2024-01-01",
    ):
        validate_generated_sql(
            analysis_plan(),
            SQLPlan.model_validate(output),
        )


def test_extra_parameter_is_rejected() -> None:
    output = sql_output()
    output["parameters"].append(
        {"name": "unused", "value": "x", "data_type": "string"}
    )
    with pytest.raises(ValueError, match="extra parameters"):
        validate_generated_sql(analysis_plan(), SQLPlan.model_validate(output))


def test_unrequested_table_is_rejected() -> None:
    broken = valid_sql().replace(
        "WHERE oi.ngay_gio_don",
        "JOIN data_analytics.customers AS c ON c.id = oi.id\n"
        "    WHERE oi.ngay_gio_don",
    )
    with pytest.raises(SQLGenerationError, match="added tables outside"):
        validate_generated_sql(analysis_plan(), SQLPlan.model_validate(sql_output(broken)))


def test_missing_required_concept_filter_is_rejected() -> None:
    broken = valid_sql().replace(
        "SUM(IF(oi.loai_don = 'B\u00e1n', oi.thanh_tien, 0))",
        "SUM(oi.thanh_tien)",
    )
    with pytest.raises(SQLGenerationError, match="required filter"):
        validate_generated_sql(analysis_plan(), SQLPlan.model_validate(sql_output(broken)))


def test_sql_guard_rejects_mutation() -> None:
    output = sql_output(
        "DELETE FROM data_analytics.order_items WHERE ngay_gio_don < @end_date"
    )
    output["parameters"] = output["parameters"][1:]
    with pytest.raises(SQLGenerationError, match="SQL Guard rejected"):
        validate_generated_sql(analysis_plan(), SQLPlan.model_validate(output))


def test_generator_retries_and_repairs_invalid_sql() -> None:
    broken = valid_sql().replace("AS doanh_thu", "AS wrong_alias")
    client = FakeGeminiClient([sql_output(broken), sql_output()])
    result = generate_sql(analysis_plan(), ai_client=client)
    assert "AS doanh_thu" in result.sql
    assert len(client.models.requests) == 2
    assert "missing output aliases" in client.models.requests[1]["contents"]
    assert "Mandatory user-filter checklist" in client.models.requests[1]["contents"]
    assert "Mandatory time-range checklist" in client.models.requests[1]["contents"]
    assert "2025-01-01T00:00:00+07:00" in client.models.requests[1]["contents"]
    assert "order_items.loai_don" in client.models.requests[1]["contents"]


def test_generator_retries_correlated_subquery_with_cte_guidance() -> None:
    plan = AnalysisPlan.model_validate(
        {
            "status": "analysis",
            "entity": "customer",
            "metrics": [
                {"name": "sales_order_count", "alias": "sales_order_count"}
            ],
            "dimensions": [
                {"field": "customers.id", "alias": "customer_id"}
            ],
            "filters": [],
            "concepts": [],
            "sort": [],
            "clarification": "",
            "explanation": "Customer order counts.",
        }
    )
    invalid_sql = """
        SELECT
          c.id AS customer_id,
          (SELECT COUNT(DISTINCT oi.ma_don)
           FROM data_analytics.order_items AS oi
           WHERE oi.id = c.id AND oi.loai_don = 'Bán') AS sales_order_count
        FROM data_analytics.customers AS c
    """
    valid_sql = """
        WITH customer_facts AS (
          SELECT
            oi.id AS customer_id,
            COUNT(DISTINCT IF(oi.loai_don = 'Bán', oi.ma_don, NULL))
              AS sales_order_count
          FROM data_analytics.order_items AS oi
          GROUP BY oi.id
        )
        SELECT c.id AS customer_id, f.sales_order_count AS sales_order_count
        FROM data_analytics.customers AS c
        JOIN customer_facts AS f ON f.customer_id = c.id
    """
    invalid = sql_output(invalid_sql)
    invalid["parameters"] = []
    valid = sql_output(valid_sql)
    valid["parameters"] = []
    client = FakeGeminiClient([invalid, invalid, valid])

    result = generate_sql(plan, ai_client=client)

    assert "WITH customer_facts" in result.sql
    assert len(client.models.requests) == 3
    assert "CORRELATED SUBQUERY REPAIR" in client.models.requests[1]["contents"]
    assert "GROUP BY oi.id" in client.models.requests[1]["contents"]
    assert "flags.customer_id = c.id" in client.models.requests[2]["contents"]


def test_clarification_plan_skips_ai_generation() -> None:
    plan = AnalysisPlan(
        status="clarify",
        clarification="Which year do you want to analyze?",
    )
    result = generate_sql(plan)
    assert result.status == "clarify"
    assert result.sql == ""
