"""Provider-neutral contracts for the simplified analytics pipeline."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..analysis_plan import AnalysisPlan
from ..sql_plan import SQLPlan, validate_sql_plan_contract


class UnifiedQueryPlan(BaseModel):
    """One model response selects and fully describes the execution route."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["analysis", "clarify"]
    route: Literal["compiler", "sql"]
    method: str = ""
    requirements: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    discovery_fields: list[str] = Field(default_factory=list)
    analysis_plan: AnalysisPlan | None = None
    sql_plan: SQLPlan | None = None
    clarification: str = ""

    @model_validator(mode="after")
    def validate_contract(self) -> "UnifiedQueryPlan":
        if len(self.discovery_fields) > 3 or len(self.discovery_fields) != len(set(self.discovery_fields)):
            raise ValueError("At most three unique discovery fields are allowed")

        if self.status == "clarify":
            if not self.clarification.strip():
                raise ValueError("Clarify requires a concise question")
            if self.analysis_plan is not None or self.sql_plan is not None:
                raise ValueError("Clarify cannot contain an executable plan")
            return self

        if not self.method.strip() or not self.requirements or self.clarification.strip():
            raise ValueError("Analysis requires method and requirements without clarification")
        if self.route == "compiler":
            if self.analysis_plan is None or self.sql_plan is not None:
                raise ValueError("Compiler route requires only analysis_plan")
            if self.analysis_plan.status != "analysis":
                raise ValueError("Compiler route requires an executable AnalysisPlan")
        else:
            if self.sql_plan is None or self.analysis_plan is not None:
                raise ValueError("SQL route requires only sql_plan")
            validate_sql_plan_contract(self.sql_plan)
        return self


class RiskAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: Literal["low", "high"]
    score: int = Field(ge=0)
    reasons: list[str]
    verification_mode: Literal["none", "scalar", "grouped"]
