"""Small registry so compiler capabilities can be split without orchestration edits."""

from __future__ import annotations

from dataclasses import dataclass, field

from ...analysis_plan import AnalysisPlan
from ...sql_plan import SQLPlan
from .base import CompileStrategy
from .structured import StructuredCompilerStrategy


@dataclass
class CompilerRegistry:
    strategies: list[CompileStrategy] = field(default_factory=list)

    def compile(self, plan: AnalysisPlan, catalog: dict, dataset: str) -> tuple[SQLPlan | None, str | None]:
        for strategy in self.strategies:
            if strategy.supports(plan, catalog):
                candidate = strategy.compile(plan, catalog, dataset)
                if candidate is not None:
                    return candidate, strategy.name
        return None, None


def default_registry() -> CompilerRegistry:
    return CompilerRegistry(strategies=[StructuredCompilerStrategy()])
