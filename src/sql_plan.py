"""Shared structured SQL plan models and parameter contract helpers."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict


class SQLParameter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    value: str
    data_type: Literal[
        "string",
        "integer",
        "decimal",
        "date",
        "datetime",
        "timestamp",
        "boolean",
    ]


class SQLPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["sql", "clarify"]
    sql: str
    parameters: list[SQLParameter]
    clarification: str
    explanation: str


def sql_parameter_names(sql: str) -> set[str]:
    """Normalize supported placeholder styles and return bind names."""

    normalized = re.sub(r"\$\$([A-Za-z_][A-Za-z0-9_]*)", r"@\1", sql)
    normalized = re.sub(
        r"(?<!\$)\$([A-Za-z_][A-Za-z0-9_]*)",
        r"@\1",
        normalized,
    )
    normalized = re.sub(
        r"(?<![:A-Za-z0-9_]):([A-Za-z_][A-Za-z0-9_]*)",
        r"@\1",
        normalized,
    )
    return set(re.findall(r"@([A-Za-z_][A-Za-z0-9_]*)", normalized))


def validate_sql_plan_contract(plan: SQLPlan) -> None:
    """Validate status and exact SQL/parameter synchronization."""

    if plan.status == "sql":
        if not plan.sql.strip():
            raise ValueError("Plan has status=sql but contains no SQL")
        if plan.clarification.strip():
            raise ValueError("A SQL plan cannot contain clarification")
        names = [parameter.name for parameter in plan.parameters]
        if len(names) != len(set(names)):
            raise ValueError(
                "SQL plan contains duplicate parameter names (tr\u00f9ng)"
            )
        used = sql_parameter_names(plan.sql)
        provided = set(names)
        if used != provided:
            raise ValueError(
                "SQL and parameters are not synchronized: "
                f"missing values={sorted(used - provided)}, "
                f"extra parameters={sorted(provided - used)}"
            )
        return

    if plan.sql.strip():
        raise ValueError("A clarify plan cannot contain SQL")
    if plan.parameters:
        raise ValueError("A clarify plan cannot contain parameters")
    if not plan.clarification.strip():
        raise ValueError("A clarify plan must contain a clarification question")
