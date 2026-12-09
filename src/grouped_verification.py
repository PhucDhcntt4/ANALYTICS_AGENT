"""Independent keyed reconciliation of bounded, flat analytical reports.

No assumptions about alias naming or particular report types. Exact key sets
and all projected values must agree, not merely a sum of each column.
"""
from __future__ import annotations

from decimal import Decimal
from .adaptive_contract import ContractError, Review, _finite_decimal, _key


class ReferenceMismatch(ContractError):
    """Two executed queries disagree; repair the primary semantic candidate."""


def needs_grouped_reference(review: Review, result: dict, limit: int) -> bool:
    rows = result.get('rows', [])
    # Only bounded complete reports with a declared grain and numeric measures.
    # Include 0/1 row: a faulty join may have removed all other requested keys.
    # Direct customer/detail lists and large/truncated reports retain the scalar
    # verification path; do not claim a full row-level comparison for them.
    return bool(limit and 0 <= len(rows) <= limit and not result.get('truncated')
                and review.grain and any(c.semantic_type in {'currency','count','number','percentage'}
                                        and (not c.source_field or c.aggregation != 'none')
                                        for c in review.columns))


def compare_grouped(review: Review, primary: dict, reference: dict) -> None:
    names = {c.name for c in review.columns}
    if not review.grain or not set(review.grain) <= names:
        raise ContractError('Grouped reference needs approved output grain')
    if primary.get('truncated') or reference.get('truncated'):
        raise ContractError('Grouped reference cannot compare truncated data')
    cols = reference.get('columns', [])
    if len(cols) != len(names) or set(cols) != names:
        raise ContractError('Grouped reference must return every approved output alias exactly once')
    def index(rows, label):
        result = {}
        for row in rows:
            if set(row) != names:
                raise ContractError(f'{label} row schema mismatch')
            key = _key(row, review.grain)
            if key in result:
                raise ContractError(f'Duplicate {label} grain')
            result[key] = row
        return result
    if reference.get('row_count', len(reference.get('rows', []))) != len(reference.get('rows', [])):
        raise ContractError('Grouped reference row count inconsistent')
    left = index(primary.get('rows', []), 'primary')
    right = index(reference.get('rows', []), 'reference')
    if left.keys() != right.keys():
        raise ReferenceMismatch(f'Grouped key set mismatch: primary={len(left)} reference={len(right)}, missing={len(right.keys()-left.keys())}, extra={len(left.keys()-right.keys())}')
    for key in left:
        for c in review.columns:
            a,b = left[key][c.name],right[key][c.name]
            if a is None or b is None:
                equal = a is None and b is None
            elif c.semantic_type in {'currency','count','number','percentage'}:
                tolerance = {'currency':Decimal('0.01'),'count':Decimal(0)}.get(c.semantic_type, Decimal('0.0001'))
                equal = abs(_finite_decimal(a)-_finite_decimal(b)) <= tolerance
            else:
                equal = _key(left[key],[c.name]) == _key(right[key],[c.name])
            if not equal:
                # Never put identifiers, row values or expected values into model feedback.
                raise ReferenceMismatch(f'Grouped reference disagrees on output column {c.name}')
