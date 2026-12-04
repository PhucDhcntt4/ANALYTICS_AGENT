"""Generic, data-independent contracts for adaptive analytical queries.

The model selects which checks are relevant; no analytical method is routed
or scored by keyword. Checks operate on actual SQL output, not AI estimates.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation
import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator

from .sql_plan import SQLPlan, validate_sql_plan_contract


class ContractError(ValueError):
    pass


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Intent(StrictModel):
    status: Literal["analysis", "clarify"]
    route: Literal["compiler", "sql"]
    method: str
    requirements: list[str]
    assumptions: list[str]
    discovery_fields: list[str]
    clarification: str

    @model_validator(mode="after")
    def validate_intent(self):
        if len(self.discovery_fields) > 3 or len(self.discovery_fields) != len(set(self.discovery_fields)):
            raise ValueError("At most three distinct discovery fields")
        if self.status == "analysis":
            if not self.method.strip() or not self.requirements or self.clarification.strip():
                raise ValueError("Analysis requires method and requirements, without clarification")
        elif not self.clarification.strip():
            raise ValueError("Clarify requires a genuine question")
        return self


class Column(StrictModel):
    name: str
    semantic_type: Literal["identifier", "phone", "dimension", "date", "time", "currency", "count", "number", "percentage", "boolean", "text", "unknown"]
    unit: str | None
    source_field: str | None
    filterable: bool
    # Explicit aggregation contract for Answerer, never infer from alias alone.
    aggregation: Literal["sum", "constant", "none"]


class Check(StrictModel):
    kind: Literal["non_null", "range", "monotonic", "row_sum", "constant"]
    fields: list[str]
    partition_by: list[str]
    lower: float | None
    upper: float | None
    direction: Literal["nondecreasing", "nonincreasing", "none"]
    ties_equal: bool
    tolerance: float


class Comparison(StrictModel):
    main_column: str
    reduction: Literal["constant", "sum", "row_count", "min", "max"]
    verification_column: str
    tolerance: float


class Verification(StrictModel):
    query: SQLPlan
    comparisons: list[Comparison]


class Review(StrictModel):
    decision: Literal["approve", "revise_sql", "replan", "clarify"]
    reasons: list[str]
    clarification: str
    method_summary: str
    # Only applied *defaults*, not an unverified account of planned filters.
    applied_defaults: list[str]
    assumptions: list[str]
    columns: list[Column]
    grain: list[str]
    checks: list[Check]
    verification: Verification | None


def _unique_names(names, label):
    if len(names) != len(set(names)) or any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n) for n in names):
        raise ContractError(f"Invalid or duplicate {label}")


def _finite_decimal(v: Any) -> Decimal:
    try:
        if v is None or isinstance(v, bool):
            raise ValueError()
        d = Decimal(str(v))
        if not d.is_finite():
            raise ValueError()
        return d
    except (InvalidOperation, ValueError, TypeError):
        raise ContractError("A numeric check received NULL or non-numeric data") from None


def _key(row, fields):
    return tuple(json.dumps(row[f], sort_keys=True, default=str, ensure_ascii=False) for f in fields)


def normalize_review_filterability(review: Review, catalog: dict) -> tuple[Review, list[str]]:
    """Disable unsupported UI filters, without changing SQL or granting access.

    Filterability describes an optional output affordance, not SQL validity.
    Unknown source fields and incompatible semantic types are still rejected
    by validate_review. Never turn a false flag into true.
    """
    if review.decision != "approve":
        return review, []
    columns, disabled = [], []
    for col in review.columns:
        allowed = False
        if col.filterable and col.semantic_type == "dimension" and col.source_field:
            parts = col.source_field.split(".")
            if len(parts) == 2:
                table, field = parts
                spec = catalog.get("tables", {}).get(table, {})
                allowed = field in spec.get("columns", {}) and field in spec.get("distinct_allowed", [])
        if col.filterable and not allowed:
            disabled.append(col.name)
            col = col.model_copy(update={"filterable": False})
        columns.append(col)
    return review.model_copy(update={"columns": columns}), disabled


def validate_review(review: Review, candidate: SQLPlan | None, catalog: dict):
    if review.decision != "approve":
        if not review.reasons:
            raise ContractError("A rejected candidate requires reasons")
        if review.decision == "clarify" and not review.clarification.strip():
            raise ContractError("Clarify requires a question")
        return
    if candidate is None or candidate.status != "sql" or review.clarification.strip():
        raise ContractError("Cannot approve without executable SQL")
    validate_sql_plan_contract(candidate)
    if not review.method_summary.strip() or not review.columns:
        raise ContractError("Approved review requires method and output contract")
    names = [c.name for c in review.columns]
    _unique_names(names, "output aliases")
    _unique_names(review.grain, "grain keys")
    known = set(names)
    if not set(review.grain) <= known:
        raise ContractError("Unknown grain column")
    if len(review.checks) > 30:
        raise ContractError("Too many result assertions")
    for col in review.columns:
        if col.source_field:
            try:
                t, f = col.source_field.split('.')
                spec = catalog['tables'][t]['columns'][f]
            except (KeyError, ValueError):
                raise ContractError("Unknown source field in result metadata") from None
            if f == 'phone' and col.semantic_type != 'phone':
                raise ContractError("Direct phone output must be tagged phone")
            if f in {'id', 'ma_don', 'order_id', 'line_id'} and col.semantic_type not in {'identifier', 'count', 'number'}:
                raise ContractError("Identifier source has incompatible semantic type")
            if col.filterable and f not in catalog['tables'][t].get('distinct_allowed', []):
                raise ContractError(f"Filterable field is not catalog approved: {col.name} ({col.source_field})")
        elif col.filterable:
            raise ContractError("Filterable output requires a catalog dimension")
        if col.filterable and col.semantic_type != 'dimension':
            raise ContractError("Only categorical dimensions may expose filters")
        if col.aggregation == 'sum' and col.semantic_type not in {'currency','count','number'}:
            raise ContractError("Only additive numeric outputs may be summed")
    for check in review.checks:
        _unique_names(check.fields, "assertion fields")
        _unique_names(check.partition_by, "assertion partitions")
        if not check.fields or not set(check.fields + check.partition_by) <= known:
            raise ContractError("Unknown/empty check fields")
        if check.kind == 'monotonic' and (len(check.fields) != 2 or check.direction == 'none'):
            raise ContractError("Monotonic check needs x, y and direction")
        if check.kind == 'row_sum' and len(check.fields) < 3:
            raise ContractError("row_sum needs total and at least two summands")
        if check.kind == 'range' and (check.lower is None and check.upper is None):
            raise ContractError("Range requires a bound")
        if check.lower is not None: _finite_decimal(check.lower)
        if check.upper is not None: _finite_decimal(check.upper)
        if check.lower is not None and check.upper is not None and check.lower > check.upper:
            raise ContractError("Invalid range")
        if _finite_decimal(check.tolerance) < 0:
            raise ContractError("Negative tolerance")
    if review.verification is not None:
        validate_verification(review, review.verification)


def validate_comparison_specs(review: Review, comparisons: list[Comparison]) -> None:
    """Validate the comparison contract independently of reference SQL.

    An unusable optional proposal must be repaired locally, never treated as
    a successful empty set of checks or as evidence that the main SQL is bad.
    """
    if not 1 <= len(comparisons) <= 32:
        raise ContractError(f"Verification comparisons must contain 1..32 entries; got {len(comparisons)}")
    by_name = {c.name: c for c in review.columns}
    seen = set()
    for c in comparisons:
        if c.reduction == 'row_count':
            if c.main_column:
                raise ContractError("Verification row_count requires an empty main_column")
        else:
            if c.main_column not in by_name:
                raise ContractError(f"Unknown main comparison column: {c.main_column}")
            col = by_name[c.main_column]
            if col.semantic_type not in {'count', 'currency', 'number', 'percentage', 'unknown'}:
                raise ContractError(f"Verification requires a numeric measure: {c.main_column}")
            if c.reduction == 'sum' and col.aggregation != 'sum':
                raise ContractError("Verification sum requires an additive column")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", c.verification_column):
            raise ContractError(f"Invalid verification alias: {c.verification_column}")
        key = (c.main_column, c.reduction)
        if key in seen:
            raise ContractError(f"Duplicate verification target: {key}")
        seen.add(key)
        limit = (Decimal('0') if c.reduction == 'row_count' else
                 {'count': Decimal('0'), 'currency': Decimal('0.01')}.get(
                     by_name[c.main_column].semantic_type, Decimal('0.0001')))
        tolerance = _finite_decimal(c.tolerance)
        if not 0 <= tolerance <= limit:
            raise ContractError(f"Verification tolerance out of bounds for {c.main_column or c.reduction}: {tolerance} (max {limit})")


def validate_verification(review: Review, verification: Verification) -> None:
    if verification.query.status != 'sql':
        raise ContractError(f"Verification query.status must be 'sql'; got {verification.query.status!r}")
    validate_sql_plan_contract(verification.query)
    validate_comparison_specs(review, verification.comparisons)


def validate_comparison_population(comparisons: list[Comparison], main: dict) -> None:
    """Check whether the loaded result supports the requested reduction.

    The check is local; no primary rows or values are sent to the reference
    model. Inapplicable checks need a new comparison, not a changed main SQL.
    """
    rows = main.get('rows', [])
    for c in comparisons:
        if c.reduction != 'constant' and main.get('truncated'):
            raise ContractError("Cannot reconcile a partial result as a full population")
        if c.reduction == 'row_count':
            continue
        values = [r[c.main_column] for r in rows]
        if not values:
            raise ContractError(f"Cannot verify {c.main_column} on an empty result")
        if c.reduction == 'constant' and all(v is None for v in values):
            continue
        numbers = [_finite_decimal(v) for v in values]
        if c.reduction == 'constant' and len(set(numbers)) != 1:
            raise ContractError(f"Verification constant unavailable or inconsistent: {c.main_column}")


def validate_preserved_targets(verification: Verification, original: list[Comparison]) -> None:
    """A technical retry may not drop a usable comparison or widen tolerance."""
    actual = {(c.main_column, c.reduction): c for c in verification.comparisons}
    for c in original:
        key = (c.main_column, c.reduction)
        if key not in actual or actual[key].tolerance > c.tolerance:
            raise ContractError(f"Reference repair must preserve comparison target and tolerance: {key}")


def validate_result(review: Review, result: dict) -> None:
    """Check materialized rows, including ties, NULLs and numeric precision."""
    expected = {c.name for c in review.columns}
    actual = result.get('columns', [])
    rows = result.get('rows', [])
    if len(actual) != len(expected) or set(actual) != expected:
        raise ContractError(f"Result schema mismatch: expected {sorted(expected)}, got {actual}")
    if any(set(r) != expected for r in rows):
        raise ContractError("Result row schema mismatch")
    if any(isinstance(v, (dict, list, tuple)) for r in rows for v in r.values()):
        raise ContractError("Final result must be flat; nested columns are not supported")
    for col in review.columns:
        if col.semantic_type in {'currency','count','number','percentage'}:
            for row in rows:
                if row[col.name] is not None:
                    _finite_decimal(row[col.name])
    if result.get('row_count', len(rows)) != len(rows):
        raise ContractError("Incorrect result row count")
    if review.grain:
        keys = [_key(r, review.grain) for r in rows]
        if len(set(keys)) != len(keys):
            raise ContractError(f"Duplicate output grain: {review.grain}")
    for col in review.columns:
        if col.aggregation == 'constant' and len({_key(r, [col.name]) for r in rows}) > 1:
            raise ContractError(f"Repeated summary is not constant: {col.name}")
    for check in review.checks:
        groups = defaultdict(list)
        for row in rows:
            groups[_key(row, check.partition_by)].append(row)
        tol = _finite_decimal(check.tolerance)
        for group in groups.values():
            fields = check.fields
            if check.kind == 'non_null':
                if any(r[f] is None for r in group for f in fields):
                    raise ContractError(f"NULL violates check on {fields}")
            elif check.kind == 'range':
                lo = _finite_decimal(check.lower) if check.lower is not None else None
                hi = _finite_decimal(check.upper) if check.upper is not None else None
                for row in group:
                    for f in fields:
                        if row[f] is None: continue  # explicit non_null if required
                        value = _finite_decimal(row[f])
                        if (lo is not None and value < lo - tol) or (hi is not None and value > hi + tol):
                            raise ContractError(f"Range check failed: {f}")
            elif check.kind == 'row_sum':
                for row in group:
                    if abs(_finite_decimal(row[fields[0]]) - sum((_finite_decimal(row[f]) for f in fields[1:]), Decimal(0))) > tol:
                        raise ContractError(f"Row reconciliation failed: {fields}")
            elif check.kind == 'constant':
                if any(len({_key(r, [f]) for r in group}) > 1 for f in fields):
                    raise ContractError(f"Constant check failed: {fields}")
            elif check.kind == 'monotonic':
                x, y = fields
                by_x = defaultdict(list)
                for r in group:
                    if r[x] is None or r[y] is None: continue
                    by_x[_finite_decimal(r[x])].append(_finite_decimal(r[y]))
                previous = None
                for _, ys in sorted(by_x.items()):
                    low, high = min(ys), max(ys)
                    if check.ties_equal and high - low > tol:
                        raise ContractError(f"Equal inputs received different outputs: {fields}")
                    if previous is not None:
                        if check.direction == 'nondecreasing' and low < previous - tol:
                            raise ContractError(f"Monotonic direction reversed: {fields}")
                        if check.direction == 'nonincreasing' and high > previous + tol:
                            raise ContractError(f"Monotonic direction reversed: {fields}")
                    previous = high if check.direction == 'nondecreasing' else low


def required_reference_fields(review: Review, result: dict, *, explicit_optout: bool) -> list[str]:
    """Require a separately generated reference for scalar multi-KPI summaries.

    Inspect materialized result shape, not a report name or example. On top-N
    outputs, repeated constant KPIs are eligible, not sums of detail rows.
    A single scalar KPI with an explicit policy override is also checked.
    Grouped/detail outputs without such summaries keep optional verification.
    """
    rows = result.get('rows', [])
    if not rows:
        return []
    schema = {c['name']: str(c.get('data_type', '')).upper()
              for c in result.get('column_schema', [])}
    numeric_sql = {'INTEGER', 'INT64', 'NUMERIC', 'BIGNUMERIC', 'DECIMAL', 'BIGDECIMAL', 'FLOAT', 'FLOAT64'}
    scalar_types = {'count', 'currency', 'number', 'percentage'}
    def numeric_measure(col):
        if col.semantic_type in {'identifier', 'phone', 'dimension', 'date', 'time', 'boolean'}:
            return False
        return col.semantic_type in scalar_types or schema.get(col.name) in numeric_sql
    fields = [c.name for c in review.columns if numeric_measure(c)
              and (len(rows) == 1 and not result.get('truncated') or c.aggregation == 'constant')]
    return fields if len(fields) >= 2 or (explicit_optout and fields) else []


def validate_reference_coverage(review: Review, verification: Verification, required: list[str]) -> None:
    """All required scalars must be compared directly, with bounded tolerances."""
    by_name = {c.name: c for c in review.columns}
    for name in required:
        comparisons = [c for c in verification.comparisons if c.main_column == name]
        if len(comparisons) != 1 or comparisons[0].reduction != 'constant':
            raise ContractError(f'Independent reference must compare scalar {name} exactly once')
        limit = {'count': Decimal('0'), 'currency': Decimal('0.01')}.get(
            by_name[name].semantic_type, Decimal('0.0001'))
        if _finite_decimal(comparisons[0].tolerance) > limit:
            raise ContractError(f'Independent reference tolerance too large for {name}')


def verify_comparisons(verification: Verification, main: dict, reference: dict) -> None:
    """Compare SQL-derived independent scalar values, not prose."""
    if not 1 <= len(verification.comparisons) <= 32:
        raise ContractError(f"Verification comparisons must contain 1..32 entries; got {len(verification.comparisons)}")
    rows = main.get('rows', [])
    ref = reference.get('rows', [])
    if reference.get('truncated') or len(ref) != 1:
        raise ContractError("Independent verification must return exactly one row")
    for c in verification.comparisons:
        if c.verification_column not in ref[0]:
            raise ContractError("Verification result missing alias")
        if c.reduction != 'constant' and main.get('truncated'):
            raise ContractError("Cannot reconcile a partial result as a full population")
        if c.reduction == 'row_count':
            actual = Decimal(len(rows))
        else:
            raw_vals = [r[c.main_column] for r in rows]
            # A scalar NULL is meaningful (for example an undefined ratio).
            # Accept only NULL against NULL, never confuse NULL with zero.
            if c.reduction == 'constant' and raw_vals and all(v is None for v in raw_vals):
                if ref[0][c.verification_column] is None:
                    continue
                raise ContractError(f'Independent verification failed: {c.main_column} (NULL mismatch)')
            vals = [_finite_decimal(v) for v in raw_vals]
            if c.reduction == 'constant':
                if not vals or len(set(vals)) != 1:
                    raise ContractError("Verification constant unavailable or inconsistent")
                actual = vals[0]
            elif c.reduction == 'sum': actual = sum(vals, Decimal(0))
            elif not vals: raise ContractError("Cannot reduce empty population")
            elif c.reduction == 'min': actual = min(vals)
            else: actual = max(vals)
        expected = _finite_decimal(ref[0][c.verification_column])
        if abs(actual - expected) > _finite_decimal(c.tolerance):
            raise ContractError(f"Independent verification failed: {c.main_column or c.reduction}")
