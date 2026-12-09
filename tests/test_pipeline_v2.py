from __future__ import annotations

from src.adaptive_contract import (
    Column,
    Review,
    SemanticReview,
    build_deterministic_review,
    normalize_review_metadata,
    validate_review,
)
from src.analysis_plan import AnalysisPlan
from src.pipeline_v2.contracts import UnifiedQueryPlan
from src.pipeline_v2.response_formatter import format_simple_scalar
from src.pipeline_v2.risk_engine import assess_risk
from src.pipeline_v2.runtime import run_v2
from src.sql_plan import SQLPlan


def _sql_plan(sql: str = "SELECT 1250000 AS total_revenue") -> SQLPlan:
    return SQLPlan(
        status="sql",
        sql=sql,
        parameters=[],
        clarification="",
        explanation="Tính tổng doanh thu.",
    )


def _review(*, grain=None) -> Review:
    return Review.model_validate(
        {
            "decision": "approve",
            "reasons": [],
            "clarification": "",
            "method_summary": "Tổng hợp trực tiếp từ dữ liệu BigQuery.",
            "applied_defaults": [],
            "assumptions": [],
            "columns": [
                {
                    "name": "total_revenue",
                    "semantic_type": "currency",
                    "unit": "VND",
                    "source_field": None,
                    "filterable": False,
                    "aggregation": "none",
                }
            ],
            "grain": grain or [],
            "checks": [],
            "verification": None,
        }
    )


def _metadata() -> dict:
    return {
        "business": {
            "timezone": "Asia/Ho_Chi_Minh",
            "default_filters": {},
            "default_filter_terms": {},
        },
        "tables": {},
        "metrics": {},
    }


def test_unified_plan_enforces_one_execution_route() -> None:
    plan = UnifiedQueryPlan(
        status="analysis",
        route="sql",
        method="sum revenue",
        requirements=["Return one scalar"],
        sql_plan=_sql_plan(),
    )
    assert plan.sql_plan is not None
    assert plan.analysis_plan is None


def test_risk_engine_keeps_simple_aggregation_low_risk() -> None:
    plan = UnifiedQueryPlan(
        status="analysis",
        route="sql",
        method="sum revenue",
        requirements=["Return one scalar"],
        sql_plan=_sql_plan(),
    )
    risk = assess_risk(
        plan,
        _review(),
        plan.sql_plan.sql,
        {"rows": [{"total_revenue": 1}], "truncated": False},
        grouped_limit=100,
    )
    assert risk.level == "low"
    assert risk.verification_mode == "none"


def test_simple_scalar_uses_deterministic_formatting() -> None:
    answer = format_simple_scalar(
        "Tổng doanh thu là bao nhiêu?",
        _review(),
        {"rows": [{"total_revenue": "1250000"}], "truncated": False},
    )
    assert answer == "**Kết quả:** **1.250.000 VND**."


def test_v2_runtime_executes_low_risk_scalar_without_answerer() -> None:
    unified = UnifiedQueryPlan(
        status="analysis",
        route="sql",
        method="sum revenue",
        requirements=["Return one scalar"],
        sql_plan=_sql_plan(),
    )
    calls = []

    def ask_model(stage, cls, payload):
        calls.append(stage)
        return unified if stage == "planner" else _review()

    def guard(sql):
        return " ".join(sql.split()), ["order_items"], "hash"

    def executor(sql, *, parameters, max_rows):
        return {
            "sql": sql,
            "columns": ["total_revenue"],
            "rows": [{"total_revenue": "1250000"}],
            "row_count": 1,
            "truncated": False,
            "sql_hash": "hash",
            "bigquery_job_id": "job-1",
            "column_schema": [{"name": "total_revenue", "data_type": "NUMERIC"}],
        }

    def fail_answerer(*args, **kwargs):
        raise AssertionError("Simple scalar must not spend an Answerer call")

    response = run_v2(
        "Tổng doanh thu là bao nhiêu?",
        history=[],
        metadata=_metadata(),
        dataset="data_analytics",
        request_id="request-1",
        ask_model=ask_model,
        compiler=lambda plan: (None, None),
        guard=guard,
        parse_parameters=lambda parameters: {},
        executor=executor,
        answerer=fail_answerer,
        audit=lambda **kwargs: None,
        max_rows=100,
    )

    assert response["status"] == "ok", response
    assert "1.250.000 VND" in response["answer"]
    assert calls == ["planner", "reviewer"]
    assert response["data"]["adaptive_verification"]["pipeline_version"] == "v2"


def test_v2_clarifies_material_scope_ambiguity_before_calling_model() -> None:
    calls: list[str] = []

    response = run_v2(
        "Tìm khách mua từ ba danh mục trở lên trong năm 2025, "
        "có doanh thu trên 20 triệu, lần mua gần nhất thuộc Online "
        "nhưng chưa từng mua E-commerce trong năm 2026.",
        history=[],
        metadata=_metadata(),
        dataset="data_analytics",
        request_id="request-clarify-scope",
        ask_model=lambda *args, **kwargs: calls.append("model"),
        compiler=lambda plan: (None, None),
        guard=lambda sql: (sql, [], "hash"),
        parse_parameters=lambda parameters: {},
        executor=lambda *args, **kwargs: calls.append("executor"),
        answerer=lambda *args, **kwargs: calls.append("answerer"),
        audit=lambda **kwargs: None,
        max_rows=100,
    )

    assert response["status"] == "clarify"
    assert "doanh thu theo kỳ nào" in response["answer"]
    assert calls == []


def test_v2_dry_run_happens_before_review_and_execution() -> None:
    unified = UnifiedQueryPlan(
        status="analysis",
        route="sql",
        method="sum revenue",
        requirements=["Return one scalar"],
        sql_plan=_sql_plan(),
    )
    order: list[str] = []

    def ask_model(stage, cls, payload):
        order.append(stage)
        return unified if stage == "planner" else _review()

    def dry_run(sql, *, parameters):
        order.append("dry_run")
        return {
            "sql_hash": "hash",
            "bigquery_job_id": "dry-job",
            "bytes_processed": 123,
        }

    def executor(sql, *, parameters, max_rows):
        order.append("execute")
        return {
            "sql": sql,
            "columns": ["total_revenue"],
            "rows": [{"total_revenue": "1250000"}],
            "row_count": 1,
            "truncated": False,
            "sql_hash": "hash",
            "bigquery_job_id": "job-1",
            "column_schema": [
                {"name": "total_revenue", "data_type": "NUMERIC"}
            ],
        }

    response = run_v2(
        "Tổng doanh thu là bao nhiêu?",
        history=[],
        metadata=_metadata(),
        dataset="data_analytics",
        request_id="request-dry-run",
        ask_model=ask_model,
        compiler=lambda plan: (None, None),
        guard=lambda sql: (" ".join(sql.split()), ["order_items"], "hash"),
        parse_parameters=lambda parameters: {},
        executor=executor,
        dry_run=dry_run,
        answerer=lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("Simple scalar must not call Answerer")
        ),
        audit=lambda **kwargs: None,
        max_rows=100,
    )

    assert response["status"] == "ok"
    assert order == ["planner", "dry_run", "reviewer", "execute"]


def test_v2_dry_run_type_error_is_returned_to_sql_repair() -> None:
    unified = UnifiedQueryPlan(
        status="analysis",
        route="sql",
        method="monthly report",
        requirements=["Use compatible temporal boundary types"],
        sql_plan=_sql_plan(),
    )
    planner_payloads: list[dict] = []
    repair_payloads: list[dict] = []
    dry_run_calls = 0

    def ask_model(stage, cls, payload):
        if stage == "planner":
            planner_payloads.append(payload)
            return unified
        if stage == "sql_repair":
            repair_payloads.append(payload)
            return _sql_plan("SELECT CAST(1250000 AS NUMERIC) AS total_revenue")
        return _review()

    def dry_run(sql, *, parameters):
        nonlocal dry_run_calls
        dry_run_calls += 1
        if dry_run_calls == 1:
            raise RuntimeError(
                "No matching signature for operator < for argument types: "
                "TIMESTAMP, DATE"
            )
        return {"sql_hash": "hash", "bigquery_job_id": "dry-job"}

    def executor(sql, *, parameters, max_rows):
        return {
            "sql": sql,
            "columns": ["total_revenue"],
            "rows": [{"total_revenue": "1250000"}],
            "row_count": 1,
            "truncated": False,
            "sql_hash": "hash",
            "bigquery_job_id": "job-1",
            "column_schema": [
                {"name": "total_revenue", "data_type": "NUMERIC"}
            ],
        }

    response = run_v2(
        "Doanh thu theo tháng",
        history=[],
        metadata=_metadata(),
        dataset="data_analytics",
        request_id="request-dry-run-repair",
        ask_model=ask_model,
        compiler=lambda plan: (None, None),
        guard=lambda sql: (" ".join(sql.split()), ["order_items"], "hash"),
        parse_parameters=lambda parameters: {},
        executor=executor,
        dry_run=dry_run,
        answerer=lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("Simple scalar must not call Answerer")
        ),
        audit=lambda **kwargs: None,
        max_rows=100,
        attempts=2,
        execution_errors=(RuntimeError,),
    )

    assert response["status"] == "ok"
    assert dry_run_calls == 2
    assert len(planner_payloads) == 1
    assert len(repair_payloads) == 1
    assert repair_payloads[0]["diagnostic"]["category"] == "type_mismatch"
    assert "TIMESTAMP, DATE" in repair_payloads[0]["diagnostic"]["message"]
    assert repair_payloads[0]["immutable_business_contract"]["requirements"] == [
        "Use compatible temporal boundary types"
    ]


def test_v2_parser_bracket_error_gets_reserved_repair_attempt() -> None:
    unified = UnifiedQueryPlan(
        status="analysis",
        route="sql",
        method="monthly report",
        requirements=["Return every requested month"],
        sql_plan=_sql_plan(),
    )
    planner_payloads: list[dict] = []
    repair_payloads: list[dict] = []
    guard_calls = 0

    def ask_model(stage, cls, payload):
        if stage == "planner":
            planner_payloads.append(payload)
            return unified
        if stage == "sql_repair":
            repair_payloads.append(payload)
            return _sql_plan("SELECT CAST(1250000 AS NUMERIC) AS total_revenue")
        return _review()

    def guard(sql):
        nonlocal guard_calls
        guard_calls += 1
        if guard_calls == 1:
            raise RuntimeError(
                "Không phân tích được GoogleSQL: Expecting ); "
                "token=']'; near=DATE('2026-10-01']"
            )
        return " ".join(sql.split()), ["order_items"], "hash"

    def executor(sql, *, parameters, max_rows):
        return {
            "sql": sql,
            "columns": ["total_revenue"],
            "rows": [{"total_revenue": "1250000"}],
            "row_count": 1,
            "truncated": False,
            "sql_hash": "hash",
            "bigquery_job_id": "job-1",
            "column_schema": [
                {"name": "total_revenue", "data_type": "NUMERIC"}
            ],
        }

    response = run_v2(
        "Báo cáo theo tháng",
        history=[],
        metadata=_metadata(),
        dataset="data_analytics",
        request_id="request-parser-repair",
        ask_model=ask_model,
        compiler=lambda plan: (None, None),
        guard=guard,
        parse_parameters=lambda parameters: {},
        executor=executor,
        answerer=lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("Simple scalar must not call Answerer")
        ),
        audit=lambda **kwargs: None,
        max_rows=100,
        attempts=1,
        execution_errors=(RuntimeError,),
    )

    assert response["status"] == "ok"
    # One rejected parse plus the normal Guard and request-policy validation
    # for the repaired candidate.
    assert guard_calls == 3
    assert len(planner_payloads) == 1
    assert len(repair_payloads) == 1
    assert repair_payloads[0]["diagnostic"]["category"] == "sql_parse"
    assert "token=']'" in repair_payloads[0]["diagnostic"]["message"]


def test_v2_repairs_reference_sql_locally_then_rechecks_it() -> None:
    primary = _sql_plan(
        "SELECT '2025-01' AS period, 100 AS total_revenue "
        "UNION ALL SELECT '2025-02', 120"
    )
    bad_reference = _sql_plan("SELECT DATE('2025-01-01'] AS period")
    good_reference = _sql_plan(
        "SELECT '2025-01' AS period, 100 AS total_revenue "
        "UNION ALL SELECT '2025-02', 120 ORDER BY period"
    )
    unified = UnifiedQueryPlan(
        status="analysis",
        route="sql",
        method="growth report",
        requirements=["Return every period and revenue"],
        sql_plan=primary,
    )
    stages: list[str] = []
    dry_runs: list[str] = []
    repair_payloads: list[dict] = []

    def ask_model(stage, cls, payload):
        stages.append(stage)
        if stage == "planner":
            return unified
        if stage == "reviewer":
            return SemanticReview(
                decision="approve",
                reasons=[],
                clarification="",
                method_summary="Growth by period.",
                applied_defaults=[],
                assumptions=[],
            )
        if stage == "reference":
            return bad_reference
        if stage == "sql_repair":
            repair_payloads.append(payload)
            return good_reference
        raise AssertionError(stage)

    def dry_run(sql, *, parameters):
        dry_runs.append(sql)
        if sql == bad_reference.sql:
            raise RuntimeError(
                "Syntax error: Expecting ); token=']' at [1:25]"
            )
        return {"sql_hash": "hash", "bigquery_job_id": "dry"}

    rows = [
        {"period": "2025-01", "total_revenue": 100},
        {"period": "2025-02", "total_revenue": 120},
    ]

    def executor(sql, *, parameters, max_rows):
        return {
            "sql": sql,
            "columns": ["period", "total_revenue"],
            "rows": rows,
            "row_count": 2,
            "truncated": False,
            "sql_hash": "hash",
            "bigquery_job_id": "job",
            "column_schema": [
                {"name": "period", "data_type": "STRING"},
                {"name": "total_revenue", "data_type": "NUMERIC"},
            ],
        }

    response = run_v2(
        "Growth by period",
        history=[],
        metadata=_metadata(),
        dataset="data_analytics",
        request_id="reference-repair",
        ask_model=ask_model,
        compiler=lambda plan: (None, None),
        guard=lambda sql: (" ".join(sql.split()), ["order_items"], "hash"),
        parse_parameters=lambda parameters: {},
        executor=executor,
        dry_run=dry_run,
        answerer=lambda *args, **kwargs: type(
            "Answer", (), {"answer": "ok", "limitations": []}
        )(),
        audit=lambda **kwargs: None,
        max_rows=100,
        execution_errors=(RuntimeError,),
    )

    assert response["status"] == "ok"
    assert stages == ["planner", "reviewer", "reference", "sql_repair"]
    assert dry_runs == [primary.sql, bad_reference.sql, good_reference.sql]
    assert repair_payloads[0]["repair_target"] == "grouped_reference"
    assert repair_payloads[0]["diagnostic"]["location"] == "at [1:25]"
    assert response["data"]["adaptive_verification"]["verification_coverage"] == (
        "all_output_rows_by_grain"
    )


def test_v2_stops_when_repair_returns_identical_failed_sql() -> None:
    failed = _sql_plan("SELECT broken FROM data_analytics.order_items")
    unified = UnifiedQueryPlan(
        status="analysis",
        route="sql",
        method="report",
        requirements=["Keep the requested report"],
        sql_plan=failed,
    )
    stages: list[str] = []
    guard_calls = 0

    def ask_model(stage, cls, payload):
        stages.append(stage)
        if stage == "planner":
            return unified
        if stage == "sql_repair":
            return failed
        raise AssertionError(stage)

    def guard(sql):
        nonlocal guard_calls
        guard_calls += 1
        raise RuntimeError("Syntax error: unexpected token at [1:8]")

    response = run_v2(
        "report",
        history=[],
        metadata=_metadata(),
        dataset="data_analytics",
        request_id="duplicate-repair",
        ask_model=ask_model,
        compiler=lambda plan: (None, None),
        guard=guard,
        parse_parameters=lambda parameters: {},
        executor=lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("Invalid SQL must not execute")
        ),
        answerer=lambda *args, **kwargs: None,
        audit=lambda **kwargs: None,
        max_rows=100,
        attempts=1,
        execution_errors=(RuntimeError,),
    )

    assert response["status"] == "error"
    assert response["error_type"] == "technical_sql"
    assert response["repair_diagnostic"]["duplicate_sql"] is True
    assert stages == ["planner", "sql_repair"]
    assert guard_calls == 1


def test_v2_retries_grouped_reference_business_formula_locally() -> None:
    primary = _sql_plan(
        "SELECT '2026-01' AS period, 4 AS new_customers "
        "UNION ALL SELECT '2026-02', 5"
    )
    wrong_reference = _sql_plan(
        "SELECT '2026-01' AS period, 3 AS new_customers "
        "UNION ALL SELECT '2026-02', 5 ORDER BY period"
    )
    corrected_reference = _sql_plan(
        "SELECT '2026-01' AS period, 4 AS new_customers "
        "UNION ALL SELECT '2026-02', 5 ORDER BY period"
    )
    unified = UnifiedQueryPlan(
        status="analysis",
        route="sql",
        method="new customer cohort report",
        requirements=["Use the catalog first-purchase definition"],
        sql_plan=primary,
    )
    references = iter([wrong_reference, corrected_reference])
    reference_payloads: list[dict] = []

    def ask_model(stage, cls, payload):
        if stage == "planner":
            return unified
        if stage == "reviewer":
            return SemanticReview(
                decision="approve",
                reasons=[],
                clarification="",
                method_summary="New customers by month.",
                applied_defaults=[],
                assumptions=[],
            )
        if stage == "reference":
            reference_payloads.append(payload)
            return next(references)
        raise AssertionError(stage)

    rows_by_sql = {
        primary.sql: [
            {"period": "2026-01", "new_customers": 4},
            {"period": "2026-02", "new_customers": 5},
        ],
        wrong_reference.sql: [
            {"period": "2026-01", "new_customers": 3},
            {"period": "2026-02", "new_customers": 5},
        ],
        corrected_reference.sql: [
            {"period": "2026-01", "new_customers": 4},
            {"period": "2026-02", "new_customers": 5},
        ],
    }

    def executor(sql, *, parameters, max_rows):
        rows = rows_by_sql[sql]
        return {
            "sql": sql,
            "columns": ["period", "new_customers"],
            "rows": rows,
            "row_count": len(rows),
            "truncated": False,
            "sql_hash": "hash",
            "bigquery_job_id": "job",
            "column_schema": [
                {"name": "period", "data_type": "STRING"},
                {"name": "new_customers", "data_type": "INT64"},
            ],
        }

    response = run_v2(
        "New customers by month",
        history=[],
        metadata=_metadata(),
        dataset="data_analytics",
        request_id="reference-business-retry",
        ask_model=ask_model,
        compiler=lambda plan: (None, None),
        guard=lambda sql: (" ".join(sql.split()), ["order_items"], "hash"),
        parse_parameters=lambda parameters: {},
        executor=executor,
        dry_run=lambda sql, *, parameters: {"sql_hash": "hash"},
        answerer=lambda *args, **kwargs: type(
            "Answer", (), {"answer": "ok", "limitations": []}
        )(),
        audit=lambda **kwargs: None,
        max_rows=100,
    )

    assert response["status"] == "ok"
    assert len(reference_payloads) == 2
    assert reference_payloads[0]["reference_feedback"] == []
    assert "new_customers" in reference_payloads[1]["reference_feedback"][0]
    assert reference_payloads[1]["requirements"] == [
        "Use the catalog first-purchase definition"
    ]


def test_v2_keeps_targeted_repair_budget_after_last_planning_attempt() -> None:
    original = _sql_plan("SELECT 1250000 AS total_revenue")
    repaired = _sql_plan("SELECT CAST(1250000 AS NUMERIC) AS total_revenue")
    unified = UnifiedQueryPlan(
        status="analysis",
        route="sql",
        method="report",
        requirements=["Preserve the requested KPI"],
        sql_plan=original,
    )
    reviewer_calls = 0
    dry_run_calls = 0
    repair_calls = 0

    def ask_model(stage, cls, payload):
        nonlocal reviewer_calls, repair_calls
        if stage == "planner":
            return unified
        if stage == "reviewer":
            reviewer_calls += 1
            decision = "revise_sql" if reviewer_calls <= 4 else "approve"
            return SemanticReview(
                decision=decision,
                reasons=[] if decision == "approve" else ["retry business plan"],
                clarification="",
                method_summary="Requested KPI.",
                applied_defaults=[],
                assumptions=[],
            )
        if stage == "sql_repair":
            repair_calls += 1
            return repaired
        raise AssertionError(stage)

    def dry_run(sql, *, parameters):
        nonlocal dry_run_calls
        dry_run_calls += 1
        if dry_run_calls == 5:
            raise RuntimeError(
                "No matching signature for operator >= for argument types: "
                "DATETIME, TIMESTAMP at [1:1154]"
            )
        return {"sql_hash": "hash"}

    def executor(sql, *, parameters, max_rows):
        return {
            "sql": sql,
            "columns": ["total_revenue"],
            "rows": [{"total_revenue": "1250000"}],
            "row_count": 1,
            "truncated": False,
            "sql_hash": "hash",
            "bigquery_job_id": "job",
            "column_schema": [
                {"name": "total_revenue", "data_type": "NUMERIC"}
            ],
        }

    response = run_v2(
        "report",
        history=[],
        metadata=_metadata(),
        dataset="data_analytics",
        request_id="late-technical-repair",
        ask_model=ask_model,
        compiler=lambda plan: (None, None),
        guard=lambda sql: (" ".join(sql.split()), ["order_items"], "hash"),
        parse_parameters=lambda parameters: {},
        executor=executor,
        dry_run=dry_run,
        answerer=lambda *args, **kwargs: None,
        audit=lambda **kwargs: None,
        max_rows=100,
        attempts=5,
        execution_errors=(RuntimeError,),
    )

    assert response["status"] == "ok", response
    assert dry_run_calls == 6
    assert repair_calls == 1


def test_v2_runtime_falls_back_to_sql_when_compiler_rejects_plan() -> None:
    compiler_plan = UnifiedQueryPlan(
        status="analysis",
        route="compiler",
        method="grouped report",
        requirements=["Return revenue by channel"],
        analysis_plan=AnalysisPlan.model_validate(
            {
                "status": "analysis",
                "entity": "sales",
                "metrics": [
                    {
                        "name": "sales_amount",
                        "alias": "total_revenue",
                        # Reproduce the model mistake that previously escaped
                        # to users as undefined=['valid_sale'].
                        "scope": "valid_sale",
                    }
                ],
                "explanation": "Revenue grouped by channel.",
            }
        ),
    )
    sql_plan = UnifiedQueryPlan(
        status="analysis",
        route="sql",
        method="read-only GoogleSQL fallback",
        requirements=["Return revenue by channel"],
        sql_plan=_sql_plan(),
    )
    calls: list[str] = []
    events: list[str] = []

    def ask_model(stage, cls, payload):
        calls.append(stage)
        if stage == "planner":
            if payload.get("forced_route") == "sql":
                return sql_plan
            return compiler_plan
        return _review()

    def compiler(plan):
        raise ValueError(
            "Scope reference mismatch: undefined=['valid_sale'], unused=[]"
        )

    def executor(sql, *, parameters, max_rows):
        return {
            "sql": sql,
            "columns": ["total_revenue"],
            "rows": [{"total_revenue": "1250000"}],
            "row_count": 1,
            "truncated": False,
            "sql_hash": "hash",
            "bigquery_job_id": "job-1",
            "column_schema": [
                {"name": "total_revenue", "data_type": "NUMERIC"}
            ],
        }

    response = run_v2(
        "Revenue by channel",
        history=[],
        metadata=_metadata(),
        dataset="data_analytics",
        request_id="request-compiler-fallback",
        ask_model=ask_model,
        compiler=compiler,
        guard=lambda sql: (" ".join(sql.split()), ["order_items"], "hash"),
        parse_parameters=lambda parameters: {},
        executor=executor,
        answerer=lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("Simple scalar must not call Answerer")
        ),
        audit=lambda **kwargs: events.append(kwargs["event"]),
        max_rows=100,
    )

    assert response["status"] == "ok"
    assert calls == ["planner", "planner", "reviewer"]
    assert "v2_compiler_rejected_plan" in events
    assert "v2_route_fallback" in events
    assert response["data"]["adaptive_verification"]["route"] == "sql"


def test_reviewer_metadata_normalizes_cte_sources_and_dotted_grain() -> None:
    review = Review.model_validate(
        {
            "decision": "approve",
            "reasons": [],
            "clarification": "",
            "method_summary": "Revenue by channel.",
            "applied_defaults": [],
            "assumptions": [],
            "columns": [
                {
                    "name": "kenh",
                    "semantic_type": "dimension",
                    "unit": None,
                    "source_field": "base_filtered.kenh",
                    "filterable": True,
                    "aggregation": "none",
                },
                {
                    "name": "revenue",
                    "semantic_type": "currency",
                    "unit": "VND",
                    "source_field": "aggregated.revenue",
                    "filterable": False,
                    "aggregation": "none",
                },
            ],
            "grain": ["order_items.kenh", "kenh"],
            "checks": [],
            "verification": None,
        }
    )
    metadata = {
        "tables": {
            "order_items": {
                "columns": {"kenh": {"data_type": "STRING"}},
                "distinct_allowed": ["kenh"],
            }
        }
    }

    normalized, changes = normalize_review_metadata(review, metadata)

    assert normalized.grain == ["kenh"]
    assert normalized.columns[0].source_field == "order_items.kenh"
    assert normalized.columns[1].source_field is None
    assert changes
    validate_review(normalized, _sql_plan(), metadata)


def test_bigquery_schema_builds_grouped_output_contract_without_ai_metadata() -> None:
    semantic = SemanticReview(
        decision="approve",
        reasons=[],
        clarification="",
        method_summary="Revenue and KPIs by channel.",
        applied_defaults=["Exclude wholesale rows"],
        assumptions=[],
    )
    metadata = {
        "tables": {
            "order_items": {
                "columns": {
                    "kenh": {"data_type": "STRING"},
                    "thanh_tien": {"data_type": "NUMERIC"},
                },
                "distinct_allowed": ["kenh"],
            }
        }
    }
    result = {
        "columns": [
            "kenh",
            "doanh_thu",
            "so_don_phan_biet",
            "so_khach_duy_nhat",
            "tong_so_luong",
            "aov",
            "revenue_contribution_pct",
        ],
        "column_schema": [
            {"name": "kenh", "data_type": "STRING"},
            {"name": "doanh_thu", "data_type": "NUMERIC"},
            {"name": "so_don_phan_biet", "data_type": "INT64"},
            {"name": "so_khach_duy_nhat", "data_type": "INT64"},
            {"name": "tong_so_luong", "data_type": "NUMERIC"},
            {"name": "aov", "data_type": "NUMERIC"},
            {"name": "revenue_contribution_pct", "data_type": "FLOAT64"},
        ],
    }

    review = build_deterministic_review(semantic, result, metadata)

    assert review.grain == ["kenh"]
    assert review.columns[0].source_field == "order_items.kenh"
    assert review.columns[0].filterable is True
    assert [column.semantic_type for column in review.columns[1:]] == [
        "currency",
        "count",
        "count",
        "count",
        "currency",
        "percentage",
    ]


def test_monthly_customer_counts_are_measures_not_phone_grain() -> None:
    semantic = SemanticReview(
        decision="approve",
        reasons=[],
        clarification="",
        method_summary="Monthly E-commerce customer report.",
        applied_defaults=[],
        assumptions=[],
    )
    result = {
        "columns": [
            "period_month",
            "total_customers",
            "customers_with_phone",
            "customers_without_phone",
            "new_customers",
            "returning_customers",
        ],
        "column_schema": [
            {"name": "period_month", "data_type": "STRING"},
            {"name": "total_customers", "data_type": "INT64"},
            {"name": "customers_with_phone", "data_type": "INT64"},
            {"name": "customers_without_phone", "data_type": "INT64"},
            {"name": "new_customers", "data_type": "INT64"},
            {"name": "returning_customers", "data_type": "INT64"},
        ],
    }

    review = build_deterministic_review(semantic, result, _metadata())

    assert review.grain == ["period_month"]
    assert [column.semantic_type for column in review.columns[1:]] == [
        "count",
        "count",
        "count",
        "count",
        "count",
    ]
