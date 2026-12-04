"""Regression tests for typed JSON schemas shared by OpenAI and Gemini.

No network, API keys, or customer data required.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from src.adaptive_contract import Intent, Review, Verification
from src.ai_provider import AIClientHandle, generate_structured
from src.analysis_plan import AnalysisPlan, FilterCondition
from src.analysis_validator import AnalysisValidationError, _validate_filter
from src.answerer import AnalysisAnswer
from src.semantic import load_catalog
from src.sql_plan import SQLPlan
from src.structured_sql_compiler import compile_plan

CATALOG = load_catalog(Path(__file__).resolve().parents[1] / 'semantics/data_analytics_catalog.yaml')
MODELS = [AnalysisPlan, Intent, Review, Verification, SQLPlan, AnalysisAnswer]


def assert_typed_schema(node, path='$', *, strict=False):
    """Detect untyped value/array branches, including those nested under $defs.

    This is a focused regression check, not a full OpenAI server validator.
    """
    assert any(k in node for k in ('type', 'anyOf', '$ref', 'allOf')), path
    if node.get('type') == 'object':
        assert node.get('additionalProperties') is False, path
        if strict:
            assert set(node.get('required', [])) == set(node.get('properties', {})), path
    for key in ('properties', '$defs'):
        for name, child in node.get(key, {}).items():
            assert_typed_schema(child, f'{path}.{key}.{name}', strict=strict)
    for key in ('anyOf', 'allOf'):
        for i, child in enumerate(node.get(key, [])):
            assert_typed_schema(child, f'{path}.{key}[{i}]', strict=strict)
    if 'items' in node:
        assert_typed_schema(node['items'], f'{path}.items', strict=strict)


@pytest.mark.parametrize('model', MODELS, ids=lambda m: m.__name__)
def test_provider_schema_has_no_untyped_property(model):
    assert_typed_schema(model.model_json_schema())


@pytest.mark.parametrize('model', MODELS, ids=lambda m: m.__name__)
def test_openai_sdk_strict_schema_when_installed(model):
    sdk = pytest.importorskip('openai.lib._pydantic')
    assert_typed_schema(sdk.to_strict_json_schema(model), strict=True)


def test_filter_value_schema_has_explicit_scalar_array_and_null_types():
    node = AnalysisPlan.model_json_schema()['$defs']['FilterCondition']['properties']['value']
    branches = {b['type']: b for b in node['anyOf']}
    assert set(branches) == {'string', 'boolean', 'integer', 'number', 'array', 'null'}
    assert {b['type'] for b in branches['array']['items']['anyOf']} == {'string', 'boolean', 'integer', 'number'}


@pytest.mark.parametrize('field,operator,value', [
    ('order_items.is_ban_si', 'eq', True),
    ('order_items.is_ban_si', 'ne', False),
    ('order_items.is_ban_si', 'in', [True, False]),
    ('order_items.id', 'eq', 1),
    ('order_items.id', 'in', [1, 2]),
    ('order_items.thanh_tien', 'gte', 1200.25),
    ('customers.phone', 'eq', '001234'),
    ('order_items.loai_don', 'in', ['Bán', 'Trả']),
    ('order_items.ngay_gio_don', 'between', ['2025-01-01', '2025-12-31']),
    ('customers.phone', 'is_null', None),
    ('customers.phone', 'is_not_null', None),
])
def test_filter_json_roundtrip_keeps_native_types(field, operator, value):
    f = FilterCondition.model_validate_json(json.dumps({'field': field, 'operator': operator, 'value': value}))
    assert f.value == value and type(f.value) is type(value)
    if isinstance(value, list):
        assert [type(v) for v in f.value] == [type(v) for v in value]
    _validate_filter(f, CATALOG)
    assert FilterCondition.model_validate_json(f.model_dump_json()) == f


@pytest.mark.parametrize('operator,value', [
    ('eq', {'unexpected': 1}), ('eq', [1]), ('eq', None),
    ('in', []), ('in', 'abc'), ('in', [[1]]), ('in', [None]),
    ('between', [1]), ('between', [1, 2, 3]), ('is_null', False),
    ('eq', float('nan')), ('eq', float('inf')),
])
def test_invalid_value_shape_rejected(operator, value):
    with pytest.raises(ValidationError):
        FilterCondition(field='order_items.id', operator=operator, value=value)


@pytest.mark.parametrize('field,value', [('order_items.is_ban_si', 'true'), ('order_items.is_ban_si', 1), ('order_items.id', True), ('order_items.id', '42'), ('order_items.ngay_gio_don', 'not-a-date')])
def test_catalog_type_validation_stays_strict(field, value):
    with pytest.raises(AnalysisValidationError):
        _validate_filter(FilterCondition(field=field, operator='eq', value=value), CATALOG)


def sample_plan():
    return AnalysisPlan.model_validate({
        'status': 'analysis', 'entity': 'sales',
        'metrics': [{'name': 'sales_amount'}],
        'filters': [{'field': 'order_items.is_ban_si', 'operator': 'eq', 'value': True}],
        'time_range': {'field': 'order_items.ngay_gio_don', 'start': '2025-01-01', 'end': '2026-01-01'},
    })


def test_compiler_preserves_explicit_wholesale_boolean():
    compiled = compile_plan(sample_plan(), CATALOG, 'data_analytics')
    assert compiled is not None and compiled.status == 'sql'
    bool_params = [p for p in compiled.parameters if p.data_type == 'boolean']
    assert len(bool_params) == 1 and bool_params[0].value == 'true'
    assert 'is_ban_si' in compiled.sql


@pytest.mark.parametrize('provider', ['openai', 'gemini'])
def test_provider_roundtrip_uses_typed_analysis_plan(provider):
    plan = sample_plan()
    calls = []
    def parse(**kwargs):
        calls.append(kwargs)
        assert kwargs['text_format'] is AnalysisPlan
        assert_typed_schema(kwargs['text_format'].model_json_schema())
        return SimpleNamespace(output_parsed=plan.model_dump(mode='json'))
    def generate_content(**kwargs):
        calls.append(kwargs)
        assert_typed_schema(kwargs['config']['response_json_schema'])
        return SimpleNamespace(text=plan.model_dump_json())
    client = SimpleNamespace(responses=SimpleNamespace(parse=parse), models=SimpleNamespace(generate_content=generate_content))
    handle = AIClientHandle(provider=provider, client=client, model='mock', owns_client=False)
    output = generate_structured(handle, instructions='Return plan', contents='Test', output_model=AnalysisPlan)
    assert output == plan and output.filters[0].value is True and len(calls) == 1
