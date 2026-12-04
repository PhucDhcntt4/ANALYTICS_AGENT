"""Two-stage semantic planner used by the Analytics Agent."""

from __future__ import annotations

from typing import Any

from .analysis_planner import plan_analysis
from .analysis_plan import AnalysisPlan
from .sql_generator import generate_sql
from .sql_plan import SQLPlan


def plan_sql_semantic(
    question: str,
    *,
    conversation_history: list[dict[str, Any]] | None = None,
    correction_context: str | None = None,
    analysis_plan: AnalysisPlan | None = None,
    request_id: str | None = None,
) -> SQLPlan:
    """Plan business intent first, then compile it to guarded SQL."""

    if analysis_plan is None:
        if correction_context:
            raise ValueError("Retry requires the original AnalysisPlan")
        analysis_plan = plan_analysis(question, conversation_history=conversation_history)
    return generate_sql(
        analysis_plan,
        execution_feedback=correction_context,
        audit_context=(
            {"request_id": request_id, "question": question}
            if request_id
            else None
        ),
    )
