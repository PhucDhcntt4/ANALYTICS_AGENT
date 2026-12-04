"""Typed intermediate plan between a user question and generated SQL.

This module intentionally has no dependency on BigQuery or an AI provider.
It describes *what* must be analysed; SQL generation is a later stage.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr,
    field_validator, model_validator,
)


_FIELD_REFERENCE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$"
)
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SORT_REFERENCE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?$"
)


def _validate_field_reference(value: str) -> str:
    value = value.strip()
    if not _FIELD_REFERENCE.fullmatch(value):
        raise ValueError("field phải có định dạng table.column")
    return value


def _validate_identifier(value: str) -> str:
    value = value.strip()
    if not _IDENTIFIER.fullmatch(value):
        raise ValueError("tên phải là SQL identifier an toàn")
    return value


class MetricRequest(BaseModel):
    """A metric registered in the Semantic Catalog."""

    model_config = ConfigDict(extra="forbid")

    name: str
    alias: str | None = None
    scope: str | None = None

    _name = field_validator("name")(_validate_identifier)

    @field_validator("alias")
    @classmethod
    def validate_alias(cls, value: str | None) -> str | None:
        return None if value is None else _validate_identifier(value)


class DimensionRequest(BaseModel):
    """A grouping dimension, optionally bucketed by calendar grain."""

    model_config = ConfigDict(extra="forbid")

    field: str
    time_grain: Literal["day", "week", "month", "quarter", "year"] | None = None
    alias: str | None = None

    _field = field_validator("field")(_validate_field_reference)

    @field_validator("alias")
    @classmethod
    def validate_alias(cls, value: str | None) -> str | None:
        return None if value is None else _validate_identifier(value)


# The LLM exchanges JSON, not arbitrary Python objects. A concrete union also
# produces a typed anyOf schema accepted by Structured Outputs. Strict scalar
# types preserve e.g. True vs 1 and "001" vs 1 when building SQL parameters.
FilterScalar = StrictStr | StrictBool | StrictInt | Annotated[StrictFloat, Field(allow_inf_nan=False)]
FilterValue = FilterScalar | list[FilterScalar] | None


class FilterCondition(BaseModel):
    """A typed filter requested by the user or required by a metric."""

    model_config = ConfigDict(extra="forbid")

    field: str
    operator: Literal[
        "eq",
        "ne",
        "gt",
        "gte",
        "lt",
        "lte",
        "in",
        "not_in",
        "contains",
        "is_null",
        "is_not_null",
        "between",
    ]
    value: FilterValue = Field(
        default=None,
        description=(
            "JSON scalar for comparisons; nonempty scalar array for in/not_in; "
            "two scalar values for between; null for is_null/is_not_null. "
            "Use ISO 8601 strings for dates/timestamps and preserve native JSON "
            "boolean and numeric types."
        ),
    )
    source: Literal["user", "metric", "business_rule"] = "user"

    _field = field_validator("field")(_validate_field_reference)

    @model_validator(mode="after")
    def validate_value_shape(self) -> "FilterCondition":
        if self.operator in {"is_null", "is_not_null"}:
            if self.value is not None:
                raise ValueError(f"operator {self.operator} không nhận value")
            return self

        if self.operator in {"in", "not_in"}:
            if not isinstance(self.value, list) or not self.value:
                raise ValueError(f"operator {self.operator} cần list không rỗng")
            return self

        if self.operator == "between":
            if not isinstance(self.value, list) or len(self.value) != 2:
                raise ValueError("operator between cần list gồm đúng hai giá trị")
            return self

        if self.value is None:
            raise ValueError(f"operator {self.operator} bắt buộc có value")
        if isinstance(self.value, list):
            raise ValueError(f"operator {self.operator} cần một giá trị scalar")
        return self


def _parse_temporal(value: str) -> date | datetime:
    normalized = value.strip()
    if not normalized:
        raise ValueError("mốc thời gian không được rỗng")
    try:
        if "T" in normalized or " " in normalized:
            return datetime.fromisoformat(normalized.replace("Z", "+00:00"))
        return date.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError("mốc thời gian phải theo chuẩn ISO 8601") from exc


class TimeRange(BaseModel):
    """Half-open time interval: start inclusive, end exclusive."""

    model_config = ConfigDict(extra="forbid")

    field: str
    start: str
    end: str

    _field = field_validator("field")(_validate_field_reference)

    @model_validator(mode="after")
    def validate_range(self) -> "TimeRange":
        start = _parse_temporal(self.start)
        end = _parse_temporal(self.end)
        if type(start) is not type(end):
            raise ValueError("start và end phải cùng kiểu date hoặc datetime")
        if isinstance(start, datetime) and isinstance(end, datetime):
            start_aware = start.utcoffset() is not None
            end_aware = end.utcoffset() is not None
            if start_aware != end_aware:
                raise ValueError("start và end phải cùng quy tắc timezone")
        if end <= start:
            raise ValueError("end phải lớn hơn start")
        return self


class SortSpec(BaseModel):
    """Sort by a selected alias or an approved table column."""

    model_config = ConfigDict(extra="forbid")

    field: str
    direction: Literal["asc", "desc"] = "asc"

    @field_validator("field")
    @classmethod
    def validate_field(cls, value: str) -> str:
        value = value.strip()
        if not _SORT_REFERENCE.fullmatch(value):
            raise ValueError("sort field phải là alias hoặc table.column hợp lệ")
        return value


class ComparisonSpec(BaseModel):
    """Requested comparison without embedding a SQL implementation."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["previous_period", "year_over_year", "custom"]
    metric: str
    include_absolute_change: bool = True
    include_percentage_change: bool = True

    _metric = field_validator("metric")(_validate_identifier)


class FactScope(BaseModel):
    """Reusable independent fact population; no implicit global date filter."""
    model_config = ConfigDict(extra="forbid")
    name: str
    source: str = "order_items"
    event_type: Literal["purchase", "transaction", "return", "exchange"]
    filters: list[FilterCondition] = Field(default_factory=list)
    time_range: TimeRange | None = None
    _name = field_validator("name")(_validate_identifier)
    _source = field_validator("source")(_validate_identifier)


class CalculationRequest(BaseModel):
    """A deterministic aggregate requested in the final output."""

    model_config = ConfigDict(extra="forbid")

    alias: str
    operation: Literal[
        "sum",
        "count",
        "count_distinct",
        "min",
        "max",
        "avg",
    ]
    field: str
    filters: list[FilterCondition] = Field(default_factory=list)
    scope: str | None = None
    event_type: Literal["purchase", "transaction", "return", "exchange"] | None = None
    output_type: Literal["native", "date"] = "native"

    _alias = field_validator("alias")(_validate_identifier)
    _field = field_validator("field")(_validate_field_reference)


class EventCondition(BaseModel):
    """Entity inclusion/exclusion based on related event rows."""

    model_config = ConfigDict(extra="forbid")

    name: str
    source: str
    quantifier: Literal["exists", "not_exists"]
    filters: list[FilterCondition] = Field(default_factory=list)
    scope: str | None = None
    event_type: Literal["purchase", "transaction", "return", "exchange"] | None = None

    _name = field_validator("name")(_validate_identifier)
    _source = field_validator("source")(_validate_identifier)



class AnalysisPlan(BaseModel):
    """Validated semantic intent produced before SQL generation."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["analysis", "clarify"]
    entity: str | None = None
    metrics: list[MetricRequest] = Field(default_factory=list)
    dimensions: list[DimensionRequest] = Field(default_factory=list)
    filters: list[FilterCondition] = Field(default_factory=list)
    calculations: list[CalculationRequest] = Field(default_factory=list)
    event_conditions: list[EventCondition] = Field(default_factory=list)
    concepts: list[str] = Field(default_factory=list)
    scopes: list[FactScope] = Field(default_factory=list)
    event_any_groups: list[list[str]] = Field(default_factory=list)
    time_range: TimeRange | None = None
    sort: list[SortSpec] = Field(default_factory=list)
    comparison: ComparisonSpec | None = None
    limit: int | None = Field(default=None, ge=1, le=10_000)
    clarification: str = ""
    explanation: str = ""

    @field_validator("entity")
    @classmethod
    def validate_entity(cls, value: str | None) -> str | None:
        return None if value is None else _validate_identifier(value)

    @field_validator("concepts")
    @classmethod
    def validate_concepts(cls, values: list[str]) -> list[str]:
        return [_validate_identifier(value) for value in values]

    @model_validator(mode="after")
    def validate_status_contract(self) -> "AnalysisPlan":
        if self.status == "clarify":
            if not self.clarification.strip():
                raise ValueError("plan clarify phải có clarification")
            if (
                self.metrics
                or self.dimensions
                or self.filters
                or self.calculations
                or self.event_conditions
                or self.concepts
                or self.time_range
                or self.scopes
                or self.event_any_groups
                or self.sort
                or self.comparison
                or self.limit is not None
            ):
                raise ValueError("plan clarify không được chứa nội dung phân tích")
            return self

        if not self.entity:
            raise ValueError("plan analysis bắt buộc có entity")
        if not (self.metrics or self.dimensions or self.calculations):
            raise ValueError("plan analysis requires at least one output field")
        if self.clarification.strip():
            raise ValueError("plan analysis không được có clarification")
        return self
