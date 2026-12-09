"""Adapter around the proven structured compiler while strategies are split."""

from __future__ import annotations

from ...analysis_plan import AnalysisPlan
from ...sql_plan import SQLPlan
from ...structured_sql_compiler import compile_plan


class StructuredCompilerStrategy:
    name = "structured"

    def supports(self, plan: AnalysisPlan, catalog: dict) -> bool:
        # compile_plan is the authoritative deterministic capability check.
        return plan.status == "analysis"

    def compile(self, plan: AnalysisPlan, catalog: dict, dataset: str) -> SQLPlan | None:
        return compile_plan(plan, catalog, dataset)
