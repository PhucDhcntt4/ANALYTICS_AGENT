"""Compiler strategy protocol."""

from __future__ import annotations

from typing import Protocol

from ...analysis_plan import AnalysisPlan
from ...sql_plan import SQLPlan


class CompileStrategy(Protocol):
    name: str

    def supports(self, plan: AnalysisPlan, catalog: dict) -> bool: ...

    def compile(self, plan: AnalysisPlan, catalog: dict, dataset: str) -> SQLPlan | None: ...
