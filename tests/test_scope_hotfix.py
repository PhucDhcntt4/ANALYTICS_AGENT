"""Regression for orphan scope definitions from live model output."""
from types import SimpleNamespace

import pytest

from evaluation.semantic_cases import cases, scope, event, f, d
from src.analysis_plan import AnalysisPlan, FilterCondition
from src.analysis_planner import plan_analysis
from src.analysis_validator import AnalysisValidationError, validate_analysis_plan
from src.semantic import catalog
from src.semantic_resolver import (
    normalize_customer_scope_filters,
    normalize_named_scope_references,
    normalize_redundant_scopes,
)
from src.structured_sql_compiler import compile_plan


def approved(case_id):
    return next(x['plan'] for x in cases() if x['id'] == case_id)


def fake_provider(plans):
    responses = iter(plans)
    calls = []
    def generate_content(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(text=next(responses).model_dump_json())
    return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)), calls


def assert_same_sql(actual, expected):
    meta = catalog()
    assert compile_plan(actual, meta, 'data_analytics') == compile_plan(expected, meta, 'data_analytics')


@pytest.mark.parametrize('case_id', ['TC05', 'TC06', 'TC07'])
def test_duplicate_unused_scope_is_removed(case_id):
    p = approved(case_id)
    duplicate = p.scopes[0].model_copy(update={'name': 'redundant_definition'})
    bad = p.model_copy(update={'scopes': p.scopes + [duplicate]})
    fixed, removed = normalize_redundant_scopes(bad, catalog())
    assert removed == ['redundant_definition']
    assert fixed == p
    assert_same_sql(fixed, p)


def test_inline_events_with_redundant_scope_and_equivalent_timestamp():
    p = approved('TC06')
    kids = p.event_conditions[0].model_copy(update={
        'scope': None, 'event_type': 'purchase',
        'filters': [
            p.scopes[0].filters[0],
            # Same instant in UTC, not merely same local date.
            *[FilterCondition.model_validate(f('order_items.ngay_gio_don', op, value))
              for op, value in [('gte','2024-10-31T17:00:00Z'),('lt','2026-09-30T17:00:00Z')]],
        ],
    })
    bad = p.model_copy(update={'event_conditions': [kids, *p.event_conditions[1:]]})
    fixed, removed = normalize_redundant_scopes(bad, catalog())
    assert removed == ['kids']
    validate_analysis_plan(fixed, catalog())
    assert fixed.event_conditions[0] == kids


def test_redundant_aggregate_scope_does_not_add_metric_scope():
    p = approved('TC01')
    extra = AnalysisPlan.model_validate({**p.model_dump(), 'scopes':[scope('sales_period','2025-01-01','2026-01-01')]})
    fixed, removed = normalize_redundant_scopes(extra, catalog())
    assert removed == ['sales_period']
    assert_same_sql(fixed, p)


def test_unique_orphan_not_silently_dropped():
    p = approved('TC07')
    extra = AnalysisPlan.model_validate({**p.model_dump(), 'scopes':[*p.model_dump()['scopes'],scope('unapplied','2024-01-01','2026-10-01',category='OTHER')]})
    fixed, removed = normalize_redundant_scopes(extra, catalog())
    assert fixed == extra and removed == []
    with pytest.raises(AnalysisValidationError,match=r"unused=\['unapplied'\]"):
        validate_analysis_plan(fixed, catalog())


def test_unknown_reference_not_repaired_by_guessing():
    p = approved('TC07')
    bad = p.model_copy(update={'event_conditions':[p.event_conditions[0].model_copy(update={'scope':'missing_scope'}), *p.event_conditions[1:]]})
    fixed, removed = normalize_redundant_scopes(bad, catalog())
    assert removed == [] and fixed == bad
    with pytest.raises(AnalysisValidationError, match=r"undefined=\['missing_scope'\]"):
        validate_analysis_plan(fixed, catalog())


def test_exact_event_name_attaches_matching_scope():
    p = approved('TC07')
    detached = p.event_conditions[0].model_copy(
        update={'name': p.scopes[0].name, 'scope': None}
    )
    bad = p.model_copy(update={'event_conditions': [detached, *p.event_conditions[1:]]})

    fixed = normalize_named_scope_references(bad)

    assert fixed.event_conditions[0].scope == detached.name
    validate_analysis_plan(fixed, catalog())


def test_customer_filter_is_lifted_out_of_fact_scope():
    p = approved('TC07')
    customer_filter = FilterCondition(
        field='customers.loai_khach',
        operator='ne',
        value='employee',
        source='user',
    )
    first = p.scopes[0].model_copy(
        update={'filters': [*p.scopes[0].filters, customer_filter]}
    )
    bad = p.model_copy(update={'scopes': [first, *p.scopes[1:]]})

    fixed = normalize_customer_scope_filters(bad)

    assert customer_filter in fixed.filters
    assert customer_filter not in fixed.scopes[0].filters
    validate_analysis_plan(fixed, catalog())


def test_duplicate_scope_names_not_silently_repaired():
    p = approved('TC07')
    bad = p.model_copy(update={'scopes':p.scopes+[p.scopes[0]]})
    assert normalize_redundant_scopes(bad, catalog()) == (bad, [])
    with pytest.raises(AnalysisValidationError,match='Duplicate scope names'):
        validate_analysis_plan(bad,catalog())


def test_planner_removes_redundant_scope_without_retry():
    p = approved('TC07')
    extra = p.scopes[0].model_copy(update={'name':'unused_duplicate'})
    bad = p.model_copy(update={'scopes':p.scopes+[extra]})
    fake,calls = fake_provider([bad])
    result = plan_analysis('Lọc khách từng mua PQT và tính doanh thu.', ai_client=fake, semantic_catalog=catalog())
    assert result == p and len(calls) == 1
    assert_same_sql(result,p)


def test_planner_retries_with_previous_json_and_precise_scope_error():
    p = approved('TC07')
    # The excluded time window is defined but its intended reference is lost.
    broken_event = p.event_conditions[1].model_copy(update={'scope':None, 'event_type':'purchase'})
    bad = p.model_copy(update={'event_conditions':[p.event_conditions[0], broken_event]})
    fake,calls = fake_provider([bad,p])
    result = plan_analysis('Lọc khách từng mua PQT và không phát sinh đơn Bán trong tháng 10–11/2026.', ai_client=fake, semantic_catalog=catalog())
    assert result == p and len(calls) == 2
    assert "unused=['excluded']" in calls[1]['contents']
    assert 'JSON AnalysisPlan trước:' in calls[1]['contents']
    assert '"name":"excluded"' in calls[1]['contents']
    assert_same_sql(result,p)


def test_planner_stops_if_unique_scope_remains_unreferenced():
    p = approved('TC07')
    bad = p.model_copy(update={'event_conditions':[p.event_conditions[0]]})
    fake,calls = fake_provider([bad,bad,bad])
    with pytest.raises(AnalysisValidationError,match=r"unused=\['excluded'\]"):
        plan_analysis('Lọc khách từng mua PQT.',ai_client=fake,semantic_catalog=catalog())
    assert len(calls) == 3
