import copy
import pytest
from pydantic import ValidationError
from evaluation.semantic_cases import cases, f, d, m, scope, event, calc
from scripts.export_semantic_eval import export_cases
from scripts.run_semantic_eval import compare_results
from src.analysis_plan import AnalysisPlan
from src.analysis_validator import AnalysisValidationError, validate_analysis_plan
from src.semantic import catalog
from src.semantic_resolver import scoped_filters
from src.sql_plan import validate_sql_plan_contract
from src.structured_sql_compiler import compile_plan
from src.result_validator import validate_result, output_metadata


@pytest.fixture
def data(): return catalog()


def build(**kwargs):
    return AnalysisPlan(status='analysis',entity='customer',**kwargs)


@pytest.mark.parametrize('case_id',[f'TC{i:02}' for i in range(1,8)])
def test_approved_plan_compiles(case_id,data):
    item=next(x for x in cases() if x['id']==case_id)
    result=compile_plan(item['plan'],data,'data_analytics')
    assert result is not None
    validate_sql_plan_contract(result)
    assert result.sql.count('FROM data_analytics.order_items AS oi')==1


def test_list_without_metric(data):
    plan=build(dimensions=[d('customers.id'),d('customers.phone')])
    compiled=compile_plan(plan,data,'data_analytics')
    assert 'order_items' not in compiled.sql
    assert not plan.metrics


def test_reject_no_output():
    with pytest.raises(ValidationError): build()


def test_purchase_and_negation_require_sale(data):
    for quantifier in ['exists','not_exists']:
        plan=build(dimensions=[d('customers.id')],event_conditions=[event('p',quantifier,filters=[f('order_items.parent_category','eq','TRE EM')],event_type='purchase')])
        sql=compile_plan(plan,data,'data_analytics')
        assert any(p.value=='Bán' for p in sql.parameters)
        assert 'oi.loai_don' in sql.sql
        assert ('IS TRUE' if quantifier=='exists' else 'IS FALSE') in sql.sql


def test_transaction_and_return_not_forced_to_sale(data):
    for kind,expected in [('transaction',None),('return','Trả'),('exchange','Đổi')]:
        plan=build(dimensions=[d('customers.id')],event_conditions=[event('e','exists',event_type=kind,filters=[f('order_items.category','eq','X')])])
        sql=compile_plan(plan,data,'data_analytics')
        assert 'Bán' not in [p.value for p in sql.parameters]
        if expected: assert expected in [p.value for p in sql.parameters]
        else: assert 'oi.loai_don' not in sql.sql


def test_ambiguous_event_rejected(data):
    plan=build(dimensions=[d('customers.id')],event_conditions=[event('e','exists',filters=[f('order_items.category','eq','X')])])
    with pytest.raises(AnalysisValidationError,match='event_type'): validate_analysis_plan(plan,data)


def test_conflicting_event_rejected(data):
    plan=build(dimensions=[d('customers.id')],event_conditions=[event('e','exists',filters=[f('order_items.loai_don','eq','Trả')],event_type='purchase')])
    with pytest.raises(AnalysisValidationError,match='Conflicting'): validate_analysis_plan(plan,data)


def test_never_purchased_keeps_customers_without_facts(data):
    plan=build(dimensions=[d('customers.id')],event_conditions=[event('p','not_exists',event_type='purchase')])
    sql=compile_plan(plan,data,'data_analytics').sql
    assert 'LEFT JOIN fact_by_customer' in sql
    assert 'COALESCE(f.p, FALSE) IS FALSE' in sql


def test_event_or_group(data):
    plan=build(dimensions=[d('customers.id')],event_conditions=[event('a','exists',event_type='purchase',filters=[f('order_items.category','eq','A')]),event('b','exists',event_type='purchase',filters=[f('order_items.category','eq','B')]),event('excluded','not_exists',filters=[f('order_items.is_ban_si','eq',True)])],event_any_groups=[['a','b']])
    sql=compile_plan(plan,data,'data_analytics').sql
    assert 'COALESCE(f.a, FALSE) IS TRUE OR COALESCE(f.b, FALSE) IS TRUE' in sql
    assert 'AND (COALESCE(f.excluded, FALSE) IS FALSE)' in sql


def test_invalid_group_rejected(data):
    plan=build(dimensions=[d('customers.id')],event_conditions=[event('p','exists',event_type='purchase')],event_any_groups=[['p','unknown']])
    with pytest.raises(AnalysisValidationError): validate_analysis_plan(plan,data)


def test_invalid_scope_rejected(data):
    plan=build(dimensions=[d('customers.id')],event_conditions=[event('p','exists','unknown')])
    with pytest.raises(AnalysisValidationError): validate_analysis_plan(plan,data)


def test_unused_scope_rejected(data):
    plan=build(dimensions=[d('customers.id')],scopes=[scope('unused')])
    with pytest.raises(AnalysisValidationError): validate_analysis_plan(plan,data)


def test_phone_presence_and_absence(data):
    for name in ['customer_with_phone','customer_without_phone']:
        p=build(dimensions=[d('customers.id'),d('customers.phone')],concepts=[name])
        sql=compile_plan(p,data,'data_analytics').sql
        assert 'NULLIF(TRIM(CAST(c.phone AS STRING))' in sql
        assert ('NOT (NULLIF' in sql)==(name=='customer_without_phone')


def test_phone_selected_is_not_implicit_filter(data):
    p=build(dimensions=[d('customers.id'),d('customers.phone')])
    assert 'TRIM' not in compile_plan(p,data,'data_analytics').sql


def test_unimplemented_first_event_not_silently_ignored(data):
    p=build(dimensions=[d('customers.id')],concepts=['new_customer'])
    assert compile_plan(p,data,'data_analytics') is None


def test_scope_shared_by_three_calculations(data):
    p=next(c['plan'] for c in cases() if c['id']=='TC07')
    sql=compile_plan(p,data,'data_analytics')
    category_parameter = next(
        parameter.name
        for parameter in sql.parameters
        if parameter.value == 'PHIEU QUA TANG (PQT)'
    )
    assert sql.sql.count(f'oi.category = @{category_parameter}')==3
    assert 'DATE(MAX(IF(' in sql.sql
    assert 'AS tong_doanh_thu_toan_lich_su' in sql.sql
    assert any(p.name.startswith('is_ban_si') for p in sql.parameters)


def test_bool_param_and_date_normalization(data):
    p=next(c['plan'] for c in cases() if c['id']=='TC05')
    params=compile_plan(p,data,'data_analytics').parameters
    assert any(x.data_type=='boolean' and x.value=='false' for x in params)
    assert all(x.value.endswith('+07:00') for x in params if x.data_type=='timestamp')
    raw=p.model_dump()
    raw['filters']=[*raw['filters'][:-1],f('customers.khong_phan_tich','eq','false')]
    bad=AnalysisPlan.model_validate(raw)
    with pytest.raises(AnalysisValidationError): validate_analysis_plan(bad,data)


def test_collision_rejected(data):
    p=build(dimensions=[d('customers.id','X'),d('customers.phone','x')])
    with pytest.raises(AnalysisValidationError): validate_analysis_plan(p,data)


def test_output_schema_validation(data):
    p=build(dimensions=[d('customers.id','ma_khach'),d('customers.phone')],concepts=['customer_with_phone'])
    valid={'columns':['ma_khach','phone'],'rows':[{'ma_khach':1,'phone':'0001'}]}
    validate_result(p,valid,data)
    for invalid in [{'columns':['ma_khach'],'rows':[]},{**valid,'rows':[{'ma_khach':1,'phone':None}]},{**valid,'rows':valid['rows']*2}]:
        with pytest.raises(ValueError): validate_result(p,invalid,data)


def test_compare_results_strict():
    x={'columns':['phone'],'rows':[{'phone':'001'}]}
    assert compare_results(x,x)[0]
    assert not compare_results(x,{'columns':['phone'],'rows':[{'phone':'1'}]})[0]
    assert not compare_results(x,{'columns':['phone','extra'],'rows':[]})[0]
    assert not compare_results({**x,'truncated':True},x)[0]


def test_duplicate_values_multiset():
    x={'columns':['id'],'rows':[{'id':1},{'id':2}]}
    y={'columns':['id'],'rows':[{'id':1},{'id':1}]}
    assert not compare_results(x,y)[0]


def test_bad_dataset_rejected(data):
    p=build(dimensions=[d('customers.id')])
    with pytest.raises(ValueError): compile_plan(p,data,'data_analytics;DROP')


def test_planner_metadata_and_injected_provider(data):
    from types import SimpleNamespace
    from src.analysis_planner import build_analysis_metadata, plan_analysis
    meta=build_analysis_metadata(data)
    assert meta['business_notes'] and meta['query_policy']
    case=next(x for x in cases() if x['id']=='TC06')
    p=case['plan'].model_copy(update={'concepts':[]})
    captured=[]
    def generate_content(**kwargs):
        captured.append(kwargs)
        return SimpleNamespace(text=p.model_dump_json())
    fake=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    parsed=plan_analysis('Tìm khách nữ từng mua TRE EM từ 01/11/2024 đến hết tháng 09/2026, không có đơn Bán từ 01/10/2026 đến hết 30/11/2026. Chỉ lấy khách có phone.',ai_client=fake,semantic_catalog=data)
    assert 'customer_with_phone' in parsed.concepts
    assert 'business_notes' in captured[0]['contents']
    assert compile_plan(parsed,data,'data_analytics') is not None
