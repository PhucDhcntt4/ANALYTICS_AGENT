from src.analysis_plan import AnalysisPlan
from src.semantic_pipeline import plan_sql_semantic
from src.sql_plan import SQLPlan


def test_semantic_pipeline_passes_validated_plan_to_sql_generator(
    monkeypatch,
) -> None:
    captured: dict = {}
    analysis_plan = AnalysisPlan(
        status="clarify",
        clarification="Which year?",
    )
    sql_plan = SQLPlan(
        status="clarify",
        sql="",
        parameters=[],
        clarification="Which year?",
        explanation="",
    )

    def fake_analysis(question, *, conversation_history=None):
        captured["question"] = question
        captured["history"] = conversation_history
        return analysis_plan

    def fake_generator(
        plan,
        *,
        execution_feedback=None,
        audit_context=None,
    ):
        captured["plan"] = plan
        captured["feedback"] = execution_feedback
        captured["audit_context"] = audit_context
        return sql_plan

    monkeypatch.setattr(
        "src.semantic_pipeline.plan_analysis",
        fake_analysis,
    )
    monkeypatch.setattr(
        "src.semantic_pipeline.generate_sql",
        fake_generator,
    )

    result = plan_sql_semantic(
        "Revenue?",
        conversation_history=[{"role": "user", "content": "2025"}],
    )

    assert result is sql_plan
    assert captured["question"] == "Revenue?"
    assert captured["history"][0]["content"] == "2025"
    assert captured["plan"] is analysis_plan
    assert captured["feedback"] is None

    retry = plan_sql_semantic(
        "Revenue?",
        analysis_plan=analysis_plan,
        correction_context="BigQuery type mismatch",
    )

    assert retry is sql_plan
    assert captured["feedback"] == "BigQuery type mismatch"
