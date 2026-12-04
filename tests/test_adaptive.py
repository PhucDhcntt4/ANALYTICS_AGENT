"""Offline tests for the adaptive path. No provider key or BigQuery required.

The orchestration tests deliberately inject a fake guard/provider/executor;
they do not claim to exercise the actual SQL AST guard or SDK.
"""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.adaptive_contract import (
    Check, Column, ContractError, Intent, Review, Verification, Comparison,
    validate_review, validate_result, verify_comparisons,
)
from src.adaptive_pipeline import run_adaptive
from src.analysis_plan import AnalysisPlan, FilterCondition
from src.answerer import _build_result_profile
from src.semantic import load_catalog
from src.semantic_resolver import default_business_filters, has_scope_specific_defaults
from src.sql_plan import SQLPlan
from src.structured_sql_compiler import compile_plan

ROOT = Path(__file__).resolve().parents[1]
CATALOG = load_catalog(ROOT / 'semantics/data_analytics_catalog.yaml')


def sql(text='SELECT total FROM data_analytics.order_items'):
    return SQLPlan(status='sql', sql=text, parameters=[], clarification='', explanation='method')


def intent(route='sql', status='analysis'):
    return Intent(status=status, route=route, method='Compute from data',
                  requirements=['Return requested total'], assumptions=[], discovery_fields=[],
                  clarification='Bạn cần kỳ nào?' if status == 'clarify' else '')


def col(name, kind='count', aggregation='none', source=None, filterable=False):
    return Column(name=name, semantic_type=kind, aggregation=aggregation,
                  unit='VND' if kind == 'currency' else None, source_field=source, filterable=filterable)


def check(kind, fields, *, direction='none', ties_equal=False, lower=None, upper=None, partitions=None):
    return Check(kind=kind, fields=fields, partition_by=partitions or [], lower=lower,
                 upper=upper, direction=direction, ties_equal=ties_equal, tolerance=0)


def review(decision='approve', *, columns=None, grain=None, checks=None, verification=None):
    return Review(decision=decision, reasons=['Check scope and value'],
                  clarification='Bạn cần kỳ nào?' if decision == 'clarify' else '',
                  method_summary='Count the requested cohort', applied_defaults=['đã loại đơn sỉ'],
                  assumptions=[], columns=columns if columns is not None else [col('total', aggregation='constant')],
                  grain=grain or [], checks=checks or [], verification=verification)


def data(rows, *, columns=None, truncated=False):
    return {'columns': columns if columns is not None else list(rows[0]) if rows else ['total'],
            'rows':rows, 'row_count':len(rows), 'truncated':truncated, 'sql_hash':'fake', 'bigquery_job_id':'fake-job'}


def harness(responses, results, *, compiled=None, guard=None, attempts=3, allow=True, discover=None, question="Count in 2025", history=None, reference_attempts=2, stage_ms=None):
    calls, audits, executed, answered = [], [], [], []
    queue = iter(responses)
    result_queue = iter(results)
    def model(stage, cls, payload):
        calls.append((stage, payload))
        expected_stage, value = next(queue)
        assert stage == expected_stage
        assert isinstance(value, cls)
        return value
    def executor(query, *, parameters, max_rows):
        executed.append(query)
        value = next(result_queue)
        if isinstance(value, Exception):
            raise value
        return deepcopy(value)
    def answerer(question, plan, result):
        answered.append(result)
        return SimpleNamespace(answer='SQL verified', limitations=[])
    def compile_candidate(*_):
        calls.append(('compiler', {}))
        return compiled, {'some':'metadata'}
    result = run_adaptive(question, history=history or [], metadata=CATALOG, dataset='data_analytics',
                          request_id='test', ask_model=model, compiler=compile_candidate,
                          guard=guard or (lambda q:(q, ['order_items'], 'hash')), parse_parameters=lambda p:{},
                          executor=executor, answerer=answerer, audit=lambda **kwargs:audits.append(kwargs),
                          max_rows=5000, attempts=attempts, allow_flexible_sql=allow, execution_errors=(RuntimeError,), discover_values=discover,
                          reference_attempts=reference_attempts, stage_ms=stage_ms)
    return result, calls, audits, executed, answered


def test_success_and_disclosure():
    r, calls, audits, executed, answered = harness(
        [('intent',intent()),('sql',sql()),('review',review())], [data([{'total':16}])])
    assert r['status'] == 'ok' and len(executed) == len(answered) == 1
    assert 'đã loại đơn sỉ' in r['answer']
    assert r['data']['adaptive_verification']['review_approved']
    assert calls[2][1]['candidate']['sql'] == executed[0]
    assert any(a['event']=='adaptive_validated' for a in audits)


def test_compiler_also_reviewed_before_execution():
    compiled = sql('SELECT 1 AS total FROM data_analytics.order_items')
    repaired = sql('SELECT COUNT(*) AS total FROM data_analytics.order_items')
    r, calls, _, executed, _ = harness([
        ('intent',intent('compiler')),('review',review('revise_sql')),
        ('sql',repaired),('review',review())], [data([{'total':16}])], compiled=compiled)
    assert r['status']=='ok' and executed == [repaired.sql]
    assert calls[2][1]['compiler_metadata'] is not None
    assert r['data']['adaptive_verification']['route']=='sql'


def test_compiler_success_keeps_route():
    r, _, _, executed, _ = harness([('intent',intent('compiler')),('review',review())],
        [data([{'total':16}])], compiled=sql())
    assert r['status']=='ok' and len(executed)==1
    assert r['data']['adaptive_verification']['route']=='compiler'


def test_unsupported_compiler_falls_back():
    r, _, _, executed, _ = harness([('intent',intent('compiler')),('sql',sql()),('review',review())],
        [data([{'total':16}])])
    assert r['status']=='ok' and len(executed)==1


def test_fallback_switch_respected():
    r, _, _, executed, _ = harness([('intent',intent('compiler'))], [], allow=False)
    assert r['status']=='error' and not executed


def test_unnecessary_clarification_replanned():
    r, calls, _, executed, _ = harness([('intent',intent(status='clarify')),('review',review('replan')),
        ('intent',intent()),('sql',sql()),('review',review())],[data([{'total':16}])])
    assert r['status']=='ok' and len(executed)==1
    assert calls[1][1]['candidate'] is None


def test_real_clarification_does_not_execute():
    r, _, _, executed, _ = harness([('intent',intent(status='clarify')),('review',review('clarify'))],[])
    assert r['status']=='clarify' and not executed


def test_guard_rejection_repairs_without_execution():
    def guard(q):
        if 'DROP' in q: raise ValueError('fake guard rejected unsafe statement')
        return q, ['order_items'], 'hash'
    r, _, _, executed, _ = harness([('intent',intent()),('sql',sql('DROP TABLE t')),
        ('sql',sql()),('review',review())], [data([{'total':1}])], guard=guard)
    assert r['status']=='ok' and executed == [sql().sql]


def test_reviewer_rejects_until_budget_exhausted():
    r, _, _, executed, answered = harness([('intent',intent()),('sql',sql()),('review',review('revise_sql')),
        ('sql',sql()),('review',review('revise_sql'))],[],attempts=2)
    assert r['status']=='error' and not executed and not answered and 'data' not in r


def test_execution_failure_repairs():
    r, _, _, executed, answered = harness([('intent',intent()),('sql',sql()),('review',review()),
        ('sql',sql()),('review',review())],[RuntimeError('query error'),data([{'total':1}])])
    assert r['status']=='ok' and len(executed)==2 and len(answered)==1


def test_schema_mismatch_repairs():
    r, _, _, executed, answered = harness([('intent',intent()),('sql',sql()),('review',review()),
        ('sql',sql()),('review',review())],[data([{'wrong':1}]),data([{'total':1}])])
    assert r['status']=='ok' and len(executed)==2 and len(answered)==1


def test_failed_result_never_reaches_answerer():
    rv = review(columns=[col('frequency'),col('score')], checks=[check('monotonic',['frequency','score'], direction='nondecreasing')])
    r, _, _, executed, answered = harness([('intent',intent()),('sql',sql()),('review',rv)],
        [data([{'frequency':2,'score':5},{'frequency':10,'score':1}])], attempts=1)
    assert r['status']=='error' and len(executed)==1 and not answered and 'data' not in r


def test_optional_independent_query():
    ref = sql('SELECT COUNT(DISTINCT id) AS n FROM data_analytics.order_items')
    v = Verification(query=ref, comparisons=[Comparison(main_column='total',reduction='constant',verification_column='n',tolerance=0)])
    r, _, _, executed, answered = harness([('intent',intent()),('sql',sql()),('review',review(verification=v))],
        [data([{'total':16}]),data([{'n':16}])])
    assert r['status']=='ok' and len(executed)==2 and len(answered)==1
    assert r['data']['adaptive_verification']['independent_query_job_id']=='fake-job'


def test_independent_mismatch_fails_closed():
    v = Verification(query=sql('SELECT 1 AS n FROM data_analytics.order_items'),
        comparisons=[Comparison(main_column='total',reduction='constant',verification_column='n',tolerance=0)])
    r, _, _, executed, answered = harness([('intent',intent()),('sql',sql()),('review',review(verification=v))],
        [data([{'total':16}]),data([{'n':17}])],attempts=1)
    assert r['status']=='error' and len(executed)==2 and not answered


def test_same_verification_rejected_before_reference_query():
    v = Verification(query=sql(),comparisons=[Comparison(main_column='total',reduction='constant',verification_column='total',tolerance=0)])
    r, _, _, executed, answered = harness([('intent',intent()),('sql',sql()),('review',review(verification=v))],
        [data([{'total':16}])],attempts=1,reference_attempts=1)
    assert r['status']=='error' and executed==[sql().sql] and not answered


def test_runtime_sql_must_match_approved_sql():
    wrong=data([{'total':16}]); wrong['sql']='SELECT other FROM data_analytics.order_items'
    r, _, _, _, answered = harness([('intent',intent()),('sql',sql()),('review',review())],[wrong],attempts=1)
    assert r['status']=='error' and not answered


def test_truncated_result_disclosed():
    r, _, _, _, _ = harness([('intent',intent()),('sql',sql()),('review',review())],
        [data([{'total':16}],truncated=True)])
    assert r['status']=='ok' and r['data']['adaptive_verification']['verified_loaded_rows_only']
    assert any('dòng đã tải' in s for s in r['limitations'])


def test_contract_duplicate_grain():
    rv=review(columns=[col('customer_id','identifier'),col('money','currency')],grain=['customer_id'])
    with pytest.raises(ContractError,match='Duplicate'):
        validate_result(rv,data([{'customer_id':1,'money':5},{'customer_id':1,'money':6}]))


def test_contract_row_reconciliation():
    rv=review(columns=[col('total'),col('new'),col('old')],checks=[check('row_sum',['total','new','old'])])
    validate_result(rv,data([{'total':16,'new':6,'old':10}]))
    with pytest.raises(ContractError,match='reconciliation'):
        validate_result(rv,data([{'total':17,'new':6,'old':10}]))


@pytest.mark.parametrize('direction,rows',[
    ('nondecreasing',[{'x':1,'y':5},{'x':2,'y':1}]),
    ('nonincreasing',[{'x':1,'y':1},{'x':2,'y':5}]),
])
def test_monotonic_reversed(direction,rows):
    rv=review(columns=[col('x'),col('y')],checks=[check('monotonic',['x','y'],direction=direction)])
    with pytest.raises(ContractError,match='reversed'):
        validate_result(rv,data(rows))


def test_ties_preserved_when_declared():
    rv=review(columns=[col('x'),col('y')],checks=[check('monotonic',['x','y'],direction='nondecreasing',ties_equal=True)])
    validate_result(rv,data([{'x':1,'y':1},{'x':1,'y':1},{'x':2,'y':5}]))
    with pytest.raises(ContractError,match='Equal inputs'):
        validate_result(rv,data([{'x':1,'y':1},{'x':1,'y':2}]))


def test_monotonic_partition():
    rv=review(columns=[col('group','dimension'),col('x'),col('y')],checks=[check('monotonic',['x','y'],direction='nondecreasing',partitions=['group'])])
    validate_result(rv,data([{'group':'a','x':1,'y':4},{'group':'a','x':2,'y':5},{'group':'b','x':3,'y':1}]))


def test_range_and_null_handling():
    rv=review(columns=[col('score')],checks=[check('range',['score'],lower=1,upper=5),check('non_null',['score'])])
    validate_result(rv,data([{'score':'5'}]))
    with pytest.raises(ContractError): validate_result(rv,data([{'score':6}]))
    with pytest.raises(ContractError): validate_result(rv,data([{'score':None}]))


def test_verification_rejects_truncated_sum():
    v=Verification(query=sql(),comparisons=[Comparison(main_column='money',reduction='sum',verification_column='n',tolerance=0)])
    with pytest.raises(ContractError,match='partial'):
        verify_comparisons(v,data([{'money':100}],truncated=True),data([{'n':100}]))


def test_non_additive_cannot_be_verified_by_sum():
    v=Verification(query=sql(),comparisons=[Comparison(main_column='ratio',reduction='sum',verification_column='n',tolerance=0)])
    rv=review(columns=[col('ratio','percentage')],verification=v)
    with pytest.raises(ContractError,match='additive'):
        validate_review(rv,sql(),CATALOG)


def test_review_requires_phone_tag_for_direct_phone():
    rv=review(columns=[col('alias','text',source='customers.phone')])
    with pytest.raises(ContractError,match='phone'):
        validate_review(rv,sql(),CATALOG)


def test_flat_output_required():
    rv=review(columns=[col('total','unknown')])
    with pytest.raises(ContractError,match='flat'):
        validate_result(rv,data([{'total':[1,2]}]))


def test_profile_constant_summary_not_multiplied():
    rows=[{'cohort':435,'avg_monetary':'4619089517.24','monetary':100,'share':10},
          {'cohort':435,'avg_monetary':'4619089517.24','monetary':200,'share':20}]
    metadata=[col('cohort',aggregation='constant'),col('avg_monetary','currency','constant'),
              col('monetary','currency','sum'),col('share','percentage')]
    profile=_build_result_profile(rows,list(rows[0]),truncated=False,column_metadata=[c.model_dump() for c in metadata])
    assert profile['constant_summary_values']=={'cohort':435,'avg_monetary':'4619089517.24'}
    assert next(s for s in profile['measure_summaries'] if s['column']=='monetary')['sum']==300
    assert 'sum' not in next(s for s in profile['measure_summaries'] if s['column']=='share')


def test_default_wholesale_is_scope_local():
    plan=AnalysisPlan.model_validate({'status':'analysis','entity':'customer','dimensions':[{'field':'customers.id'}],
        'event_conditions':[{'name':'wholesale_history','source':'order_items','quantifier':'not_exists','event_type':'transaction',
          'filters':[{'field':'order_items.is_ban_si','operator':'eq','value':True}]}]})
    local=plan.event_conditions[0].filters
    assert [f.field for f in default_business_filters(plan,'order_items',CATALOG)]==['order_items.is_ban_si']
    assert default_business_filters(plan,'order_items',CATALOG,local_filters=local)==[]
    assert has_scope_specific_defaults(plan,CATALOG)


def test_explicit_customer_override():
    plan=AnalysisPlan.model_validate({'status':'analysis','entity':'customer','dimensions':[{'field':'customers.id'}],
        'filters':[{'field':'customers.khong_phan_tich','operator':'eq','value':True}]})
    assert default_business_filters(plan,'customers',CATALOG)==[]


def test_compiler_preserves_customer_wholesale_exclusion_and_retail_metric():
    plan=AnalysisPlan.model_validate({'status':'analysis','entity':'customer','dimensions':[{'field':'customers.id'}],
        'calculations':[{'alias':'revenue','operation':'sum','field':'order_items.thanh_tien','event_type':'transaction'}],
        'event_conditions':[{'name':'wholesale_history','source':'order_items','quantifier':'not_exists','event_type':'transaction',
          'filters':[{'field':'order_items.is_ban_si','operator':'eq','value':True}]}]})
    compiled=compile_plan(plan,CATALOG,'data_analytics')
    assert compiled is not None
    wholesale=[p for p in compiled.parameters if p.name.startswith('is_ban_si_')]
    assert {p.value for p in wholesale}=={'true'}
    assert 'COALESCE(oi.is_ban_si, FALSE) != @' in compiled.sql
    assert 'COALESCE(oi.is_ban_si, FALSE) = @' in compiled.sql
    assert 'wholesale_history, FALSE) IS FALSE' in compiled.sql


def test_existing_rfm_compiler_still_generates_sql():
    plan=AnalysisPlan.model_validate({'status':'analysis','entity':'customer','metrics':[{'name':'rfm_scored_report'}],
        'filters':[{'field':'customers.gioi_tinh','operator':'eq','value':'nam'}],
        'time_range':{'field':'order_items.ngay_gio_don','start':'2025-01-01T00:00:00+07:00','end':'2026-01-01T00:00:00+07:00'},'limit':5})
    compiled=compile_plan(plan,CATALOG,'data_analytics')
    assert compiled is not None and 'CUME_DIST()' in compiled.sql
    assert 'ORDER BY recency_days DESC' in compiled.sql and 'ORDER BY monetary ASC' in compiled.sql
    assert 'LIMIT 5' in compiled.sql


def test_models_have_valid_json_schema():
    assert 'properties' in Intent.model_json_schema()
    assert 'properties' in Review.model_json_schema()


def test_live_discovery_is_bounded_and_replanned():
    calls_seen = []
    def discover(table, column):
        calls_seen.append((table, column))
        return {'values':['Offline','Online'], 'truncated':False}
    first = intent().model_copy(update={'discovery_fields':['order_items.kenh']})
    r,calls,_,executed,_ = harness([('intent',first),('intent',intent()),('sql',sql()),('review',review())],
        [data([{'total':16}])],discover=discover)
    assert r['status']=='ok' and calls_seen==[('order_items','kenh')]
    assert 'order_items.kenh' in calls[2][1]['live_dimension_values']
    assert len(executed)==1


def test_discovery_rejects_sensitive_fields():
    first=intent().model_copy(update={'discovery_fields':['customers.phone']})
    r,_,_,executed,_=harness([('intent',first)],[],attempts=1,discover=lambda *_:pytest.fail('must not discover'))
    assert r['status']=='error' and not executed


def test_compatible_flag_filter_does_not_disable_default():
    plan=AnalysisPlan.model_validate({'status':'analysis','entity':'customer','dimensions':[{'field':'customers.id'}],
        'filters':[{'field':'customers.khong_phan_tich','operator':'is_not_null'}]})
    assert len(default_business_filters(plan,'customers',CATALOG))==1


# Request-level business defaults, separate reference and scope regression.
from src.request_policy import resolve_request_policy, validate_policy_sql
from src.adaptive_contract import required_reference_fields, validate_reference_coverage


@pytest.mark.parametrize('question', [
    'Không tự bổ sung điều kiện loại trừ.',
    'Khong tu them dieu kien loai tru.',
    'Không áp dụng bất kỳ bộ lọc mặc định nào.',
    'Vô hiệu hóa tất cả các bộ lọc mặc định.',
    'Chỉ áp dụng các điều kiện đã nêu.',
    'Do not add any extra exclusion filters.',
])
def test_explicit_blanket_optout(question):
    policy = resolve_request_policy(question, CATALOG)
    assert policy.blanket_optout
    assert set(policy.guarded_fields) == {'order_items.is_ban_si', 'customers.khong_phan_tich'}


@pytest.mark.parametrize('question', [
    'Khách không có đơn Bán trong tháng 10 và 11/2026.',
    'Tổng doanh thu toàn bộ lịch sử.',
    'Loại khách không phân tích.',
    'Doanh thu bán sỉ năm 2025.',
    'Khách có phone, không phải nhân viên.',
])
def test_ordinary_requests_do_not_disable_defaults(question):
    policy = resolve_request_policy(question, CATALOG)
    assert not policy.blanket_optout and not policy.guarded_fields


def test_named_field_is_not_automatically_forbidden():
    policy = resolve_request_policy('Không tự bổ sung điều kiện loại trừ. Phân nhóm theo bán sỉ và bán lẻ.', CATALOG)
    assert policy.blanket_optout
    assert policy.guarded_fields == ('customers.khong_phan_tich',)
    validate_policy_sql(policy, 'SELECT is_ban_si, SUM(thanh_tien) FROM data_analytics.order_items GROUP BY is_ban_si')
    with pytest.raises(ContractError, match='khong_phan_tich'):
        validate_policy_sql(policy, 'SELECT COUNT(*) FROM data_analytics.customers WHERE NOT COALESCE(khong_phan_tich,FALSE)')


@pytest.mark.parametrize('bad_query', [
    'SELECT SUM(thanh_tien) FROM data_analytics.order_items WHERE NOT COALESCE(is_ban_si,FALSE)',
    'SELECT SUM(IF(oi.`is_ban_si`,0,thanh_tien)) FROM data_analytics.order_items oi',
    'SELECT COUNT(*) FROM data_analytics.customers WHERE `customers.khong_phan_tich` IS FALSE',
    'WITH a AS (SELECT id FROM data_analytics.customers WHERE khong_phan_tich != TRUE) SELECT COUNT(*) FROM a',
])
def test_optout_checks_all_sql_expressions(bad_query):
    policy = resolve_request_policy('Không tự bổ sung điều kiện loại trừ.', CATALOG)
    with pytest.raises(ContractError, match='opt-out violated'):
        validate_policy_sql(policy, bad_query)


def test_optout_does_not_match_strings_comments_or_parameters():
    policy = resolve_request_policy('Không tự bổ sung điều kiện loại trừ.', CATALOG)
    validate_policy_sql(policy, '''SELECT 'is_ban_si', @khong_phan_tich, r"is_ban_si",
        """khong_phan_tich""", COUNT(*) FROM data_analytics.order_items
        -- is_ban_si
        /* khong_phan_tich */ WHERE loai_don='Bán' ''')


def clean_review(**kwargs):
    return review(**kwargs).model_copy(update={'applied_defaults': []})


def scalar_reference(query, names):
    return Verification(query=sql(query), comparisons=[
        Comparison(main_column=name, reduction='constant', verification_column=name, tolerance=0)
        for name in names
    ])


def test_optout_rejects_before_reviewer_and_repairs():
    question = 'Đếm khách từng mua trong năm 2025. Không tự bổ sung điều kiện loại trừ.'
    bad = sql('SELECT COUNT(DISTINCT id) AS total FROM data_analytics.order_items WHERE NOT COALESCE(is_ban_si,FALSE)')
    good = sql("SELECT COUNT(DISTINCT id) AS total FROM data_analytics.order_items WHERE loai_don='Bán'")
    reference = scalar_reference("SELECT COUNT(*) AS total FROM (SELECT DISTINCT id FROM data_analytics.order_items WHERE id IS NOT NULL AND loai_don='Bán')", ['total'])
    r, calls, audits, executed, answered = harness([
        ('intent',intent()),('sql',bad),('sql',good),('review',clean_review()),('reference',reference)
    ], [data([{'total':16}]),data([{'total':16}])], question=question)
    assert r['status']=='ok' and executed==[good.sql,reference.query.sql] and len(answered)==1
    assert any(a['event']=='adaptive_repair' and a['details']['phase']=='request_policy' for a in audits)
    assert 'Không áp dụng các bộ lọc loại trừ mặc định' in r['answer']
    assert calls[0][1]['request_policy']['blanket_default_filter_optout']
    assert r['data']['adaptive_verification']['reference_origin']=='separate_model_call'


def test_optout_routes_around_compiler_that_cannot_disable_defaults():
    good = sql('SELECT COUNT(DISTINCT id) AS total FROM data_analytics.order_items')
    reference = scalar_reference('SELECT COUNT(*) AS total FROM (SELECT DISTINCT id FROM data_analytics.order_items WHERE id IS NOT NULL)', ['total'])
    r,calls,audits,executed,_ = harness([
        ('intent',intent('compiler')),('sql',good),('review',clean_review()),('reference',reference)
    ],[data([{'total':16}]),data([{'total':16}])], question='Đếm khách toàn lịch sử. Không thêm bộ lọc mặc định.')
    assert r['status']=='ok' and not any(stage=='compiler' for stage,_ in calls)
    assert any(a['event']=='adaptive_route_override' for a in audits)


def test_false_optout_disclosure_normalized_without_changing_sql():
    ref=scalar_reference('SELECT COUNT(*) AS total FROM data_analytics.customers',['total'])
    r,_,audits,executed,answered = harness([('intent',intent()),('sql',sql()),('review',review()),('reference',ref)],
        [data([{'total':16}]),data([{'total':16}])],attempts=1,
        question='Đếm khách. Không tự thêm điều kiện loại trừ.')
    assert r['status']=='ok' and executed==[sql().sql,ref.query.sql] and len(answered)==1
    assert r['data']['adaptive_verification']['applied_defaults']==[]
    assert 'đã loại đơn sỉ' not in r['answer']
    assert any(a['event']=='adaptive_disclosure_normalized' for a in audits)


def test_mandatory_multiscalar_reference_even_if_reviewer_omits_it():
    cols = [col('total',aggregation='constant'),col('revenue','currency',aggregation='constant')]
    candidate = sql('SELECT COUNT(DISTINCT id) total,SUM(thanh_tien) revenue FROM data_analytics.order_items')
    reference = scalar_reference('SELECT COUNT(*) total,SUM(money) revenue FROM (SELECT id,SUM(thanh_tien) money FROM data_analytics.order_items GROUP BY id)', ['total','revenue'])
    r,calls,audits,executed,answered = harness([('intent',intent()),('sql',candidate),('review',review(columns=cols)),('reference',reference)],
        [data([{'total':16,'revenue':100}]),data([{'total':16,'revenue':100}])])
    assert r['status']=='ok' and len(executed)==2 and len(answered)==1
    payload = next(p for stage,p in calls if stage=='reference')
    assert set(payload['required_scalar_columns']) == {'total','revenue'}
    assert not {'candidate','previous_candidate','intent','feedback','compiler_metadata','rows','result'} & payload.keys()
    assert candidate.sql not in repr(payload)
    assert any(a['event']=='adaptive_validated' and a['details']['independent_query'] for a in audits)


def test_reference_requires_every_scalar_and_bounded_tolerance():
    rv = clean_review(columns=[col('total'),col('revenue','currency')])
    v = scalar_reference('SELECT COUNT(*) total FROM data_analytics.order_items', ['total'])
    with pytest.raises(ContractError, match='revenue exactly once'):
        validate_reference_coverage(rv,v,['total','revenue'])
    v2 = v.model_copy(update={'comparisons':[v.comparisons[0].model_copy(update={'tolerance':1})]})
    with pytest.raises(ContractError, match='tolerance too large'):
        validate_reference_coverage(rv,v2,['total'])


def test_mandatory_reference_rejects_unauthorized_filters():
    v = scalar_reference('SELECT COUNT(DISTINCT id) total FROM data_analytics.order_items WHERE is_ban_si IS FALSE',['total'])
    r,_,_,executed,answered = harness([('intent',intent()),('sql',sql()),('review',clean_review()),('reference',v)],
        [data([{'total':16}])], attempts=1, reference_attempts=1, question='Đếm khách. Không tự bổ sung điều kiện loại trừ.')
    assert r['status']=='error' and len(executed)==1 and not answered


def test_lifetime_revenue_mismatch_forces_repair_despite_approval():
    # A generic cohort metric regression: the first SQL leaks the event's
    # sale filter into lifetime revenue. Both fake reviewers approve, but a
    # separately formulated reference reconciles all requested summary KPIs.
    question = 'Tính số khách từng mua năm 2025 và tổng doanh thu toàn bộ lịch sử. Không tự bổ sung điều kiện loại trừ.'
    wrong = sql("WITH cohort AS (SELECT DISTINCT id FROM data_analytics.order_items WHERE loai_don='Bán') SELECT COUNT(DISTINCT o.id) total,SUM(o.thanh_tien) revenue FROM data_analytics.order_items o JOIN cohort c ON c.id=o.id WHERE o.loai_don='Bán'")
    corrected = sql("WITH cohort AS (SELECT DISTINCT id FROM data_analytics.order_items WHERE loai_don='Bán') SELECT COUNT(DISTINCT o.id) total,SUM(o.thanh_tien) revenue FROM data_analytics.order_items o JOIN cohort c ON c.id=o.id")
    v = scalar_reference("WITH f AS (SELECT id,COUNTIF(loai_don='Bán') n,SUM(thanh_tien) money FROM data_analytics.order_items GROUP BY id) SELECT COUNT(*) total,SUM(money) revenue FROM f WHERE n>0", ['total','revenue'])
    rv = clean_review(columns=[col('total',aggregation='constant'),col('revenue','currency',aggregation='constant')])
    r,calls,audits,executed,answered = harness([
        ('intent',intent()),('sql',wrong),('review',rv),('reference',v),
        ('sql',corrected),('review',rv),('reference',v)
    ],[data([{'total':16,'revenue':100}]),data([{'total':16,'revenue':115}]),
       data([{'total':16,'revenue':115}]),data([{'total':16,'revenue':115}])], question=question)
    assert r['status']=='ok' and len(executed)==4 and len(answered)==1
    assert answered[0]['rows'][0]['revenue']==115
    assert any(a['event']=='adaptive_repair' and 'revenue' in a['details']['error'] for a in audits)
    assert len([stage for stage,_ in calls if stage=='reference'])==2


def test_reference_for_repeated_summary_but_not_detail_rows():
    rv=clean_review(columns=[col('id','identifier'),col('money','currency'),col('total',aggregation='constant'),col('avg','currency',aggregation='constant')],grain=['id'])
    d=data([{'id':1,'money':100,'total':16,'avg':90},{'id':2,'money':80,'total':16,'avg':90}])
    assert required_reference_fields(rv,d,explicit_optout=False)==['total','avg']
    rv2=clean_review(columns=[col('id','identifier'),col('money','currency')],grain=['id'])
    assert required_reference_fields(rv2,data([{'id':1,'money':100},{'id':2,'money':80}]),explicit_optout=False)==[]


def test_scalar_reference_accepts_matching_null_not_zero():
    v=scalar_reference('SELECT NULL AS ratio FROM data_analytics.order_items',['ratio'])
    verify_comparisons(v,data([{'ratio':None}]),data([{'ratio':None}]))
    with pytest.raises(ContractError,match='NULL mismatch'):
        verify_comparisons(v,data([{'ratio':None}]),data([{'ratio':0}]))


# Regressions from the actual opt-out / unqualified reference trace.
def test_log_regression_disclosure_and_reference_repair_are_local():
    question = 'Đếm khách có giao dịch. Không tự bổ sung điều kiện loại trừ.'
    primary = sql('SELECT COUNT(DISTINCT id) AS total FROM data_analytics.order_items')
    bad_reference = scalar_reference('SELECT COUNT(*) AS total FROM customers AS c', ['total'])
    good_reference = scalar_reference('SELECT COUNT(*) AS total FROM data_analytics.customers AS c', ['total'])
    # This is the exact opt-out note which was incorrectly rejected in the user log.
    rv = clean_review(verification=bad_reference).model_copy(update={'applied_defaults':[
        'Đã áp dụng blanket_default_filter_optout = true nên không loại trừ khách sỉ hay khách có cờ không phân tích.'
    ]})
    def guard(q):
        if 'FROM customers AS c' in q:
            raise ValueError('Chỉ được truy cập data_analytics.<bảng đã duyệt>; từ chối customers AS c')
        return q, ['customers'], 'hash'
    r,calls,audits,executed,answered = harness([
        ('intent',intent()),('sql',primary),('review',rv),
        ('reference',bad_reference),('reference',good_reference)
    ], [data([{'total':16}]),data([{'total':16}])], question=question, guard=guard, attempts=1)
    assert r['status']=='ok' and executed==[primary.sql,good_reference.query.sql] and len(answered)==1
    assert [stage for stage,_ in calls]==['intent','sql','review','reference','reference']
    assert r['data']['adaptive_verification']['applied_defaults']==[]
    assert 'Không áp dụng các bộ lọc loại trừ mặc định' in r['answer']
    assert any(a['event']=='adaptive_disclosure_normalized' for a in audits)
    retry = next(a for a in audits if a['event']=='adaptive_reference_repair')
    assert retry['sql']==bad_reference.query.sql and retry['details']['reference_attempt']==1
    ref_payload = calls[-1][1]
    assert ref_payload['previous_reference']['sql']==bad_reference.query.sql
    assert 'customers AS c' in ref_payload['reference_feedback'][0]
    assert primary.sql not in repr(ref_payload)
    assert not any(a['event']=='adaptive_repair' for a in audits)


def test_reference_exhaustion_never_regenerates_main_or_answers():
    primary=sql('SELECT COUNT(DISTINCT id) AS total FROM data_analytics.order_items')
    bad=scalar_reference('SELECT COUNT(*) AS total FROM customers',['total'])
    def guard(q):
        if q==bad.query.sql: raise ValueError('Unqualified physical table')
        return q,['order_items'],'hash'
    r,calls,audits,executed,answered=harness([('intent',intent()),('sql',primary),('review',clean_review()),
        ('reference',bad),('reference',bad)], [data([{'total':16}])], guard=guard,
        question='Đếm khách. Không tự bổ sung điều kiện loại trừ.')
    assert r['status']=='error' and r['explanation'].startswith('independent_reference:')
    assert executed==[primary.sql] and not answered
    assert len([a for a in audits if a['event']=='adaptive_reference_repair'])==2
    assert not any(a['event']=='adaptive_repair' for a in audits)


def test_reference_execution_failure_retries_only_reference():
    main=sql('SELECT COUNT(DISTINCT id) total FROM data_analytics.order_items')
    ref=scalar_reference('SELECT COUNT(*) AS total FROM data_analytics.customers',['total'])
    ref2=scalar_reference('SELECT COUNT(*) AS total FROM (SELECT DISTINCT id FROM data_analytics.customers)',['total'])
    r,_,audits,executed,answered=harness([('intent',intent()),('sql',main),('review',clean_review()),
        ('reference',ref),('reference',ref2)], [data([{'total':16}]),RuntimeError('reference runtime failure'),data([{'total':16}])],
        attempts=1,question='Đếm khách. Không tự thêm bộ lọc mặc định.')
    assert r['status']=='ok' and executed==[main.sql,ref.query.sql,ref2.query.sql] and len(answered)==1
    assert any(a['event']=='adaptive_reference_repair' for a in audits)


def test_timing_records_all_adaptive_stages():
    timing={'planner':0.0,'bigquery':0.0,'answerer':0.0}
    r,_,_,_,_=harness([('intent',intent()),('sql',sql()),('review',review())],
        [data([{'total':16}])],stage_ms=timing)
    assert r['status']=='ok' and all(v>0 for v in timing.values())


# Supplementary verification contract regressions. The primary SQL must run
# once even when the Reviewer proposes malformed comparisons.
@pytest.mark.parametrize('bad_kind,expected_error', [
    ('empty', 'got 0'), ('too_many', 'got 33'), ('clarify', "query.status must be 'sql'"),
])
def test_supplementary_invalid_verification_repaired_locally(bad_kind, expected_error):
    main = sql('SELECT category, SUM(thanh_tien) money FROM data_analytics.order_items GROUP BY category')
    ref = sql('SELECT SUM(thanh_tien) total_money FROM data_analytics.order_items')
    comp = Comparison(main_column='money', reduction='sum', verification_column='total_money', tolerance=0)
    good = Verification(query=ref, comparisons=[comp])
    if bad_kind == 'empty':
        bad = good.model_copy(update={'comparisons':[]})
    elif bad_kind == 'too_many':
        bad = good.model_copy(update={'comparisons':[comp]*33})
    else:
        bad = good.model_copy(update={'query':SQLPlan(status='clarify',sql='',parameters=[],clarification='How?',explanation='')})
    rv = clean_review(columns=[col('category','dimension'),col('money','currency','sum')],grain=['category'],verification=bad)
    r,calls,audits,executed,answered = harness([('intent',intent()),('sql',main),('review',rv),('reference',good)],
        [data([{'category':'a','money':100},{'category':'b','money':200}]),data([{'total_money':300}])],attempts=1)
    assert r['status']=='ok' and executed==[main.sql,ref.sql] and len(answered)==1
    retry = next(a for a in audits if a['event']=='adaptive_reference_repair')
    assert expected_error in retry['details']['error']
    assert not any(a['event']=='adaptive_repair' for a in audits)
    payload = calls[-1][1]
    assert payload['reference_mode']=='supplementary' and payload['required_scalar_columns']==[]
    assert main.sql not in repr(payload) and 'rows' not in payload and 'result' not in payload
    assert r['data']['adaptive_verification']['reference_origin']=='separate_model_call'


def test_supplementary_guard_repair_preserves_comparison():
    primary=sql('SELECT COUNT(*) AS total FROM data_analytics.order_items')
    bad=scalar_reference('SELECT COUNT(*) AS total FROM order_items',['total'])
    good=scalar_reference('SELECT COUNT(*) AS total FROM data_analytics.order_items AS oi',['total'])
    def guard(q):
        if q==bad.query.sql: raise ValueError('Unqualified table')
        return q,['order_items'],'hash'
    r,calls,audits,executed,answered=harness([('intent',intent()),('sql',primary),('review',review(verification=bad)),('reference',good)],
        [data([{'total':16}]),data([{'total':16}])],guard=guard,attempts=1)
    assert r['status']=='ok' and executed==[primary.sql,good.query.sql] and len(answered)==1
    assert calls[-1][1]['preserve_comparisons']==[c.model_dump(mode='json') for c in bad.comparisons]


def test_supplementary_retry_cannot_drop_preserved_check():
    primary=sql('SELECT category, SUM(thanh_tien) money FROM data_analytics.order_items GROUP BY category')
    comp=Comparison(main_column='money',reduction='sum',verification_column='money',tolerance=0)
    bad=Verification(query=sql('SELECT SUM(thanh_tien) money FROM order_items'),comparisons=[comp])
    weak=Verification(query=sql('SELECT COUNT(*) n FROM data_analytics.order_items'),comparisons=[Comparison(main_column='',reduction='row_count',verification_column='n',tolerance=0)])
    def guard(q):
        if q==bad.query.sql: raise ValueError('Unqualified table')
        return q,['order_items'],'hash'
    rv=clean_review(columns=[col('category','dimension'),col('money','currency','sum')],grain=['category'],verification=bad)
    r,_,audits,executed,answered=harness([('intent',intent()),('sql',primary),('review',rv),('reference',weak)],
        [data([{'category':'a','money':100},{'category':'b','money':200}])],guard=guard,attempts=1)
    assert r['status']=='error' and 'preserve comparison target' in r['explanation']
    assert executed==[primary.sql] and not answered


def test_supplementary_empty_retry_exhaustion_is_not_success():
    bad=Verification(query=sql('SELECT COUNT(*) n FROM data_analytics.customers'),comparisons=[])
    r,_,audits,executed,answered=harness([('intent',intent()),('sql',sql()),('review',review(verification=bad)),('reference',bad)],
        [data([{'total':16}])],attempts=1)
    assert r['status']=='error' and 'got 0' in r['explanation']
    assert executed==[sql().sql] and not answered
    assert len([a for a in audits if a['event']=='adaptive_reference_repair'])==2
    assert not any(a['event']=='adaptive_validated' for a in audits)


def test_mandatory_reference_empty_comparisons_retry_preserves_all_kpis():
    primary=sql('SELECT COUNT(*) total,SUM(thanh_tien) money FROM data_analytics.order_items')
    good=scalar_reference('SELECT SUM(n) total,SUM(m) money FROM (SELECT id,COUNT(*) n,SUM(thanh_tien) m FROM data_analytics.order_items GROUP BY id)',['total','money'])
    bad=good.model_copy(update={'comparisons':[]})
    rv=clean_review(columns=[col('total',aggregation='constant'),col('money','currency','constant')],verification=bad)
    d=data([{'total':16,'money':100}])
    r,calls,audits,executed,answered=harness([('intent',intent()),('sql',primary),('review',rv),('reference',bad),('reference',good)], [d,d],attempts=1)
    assert r['status']=='ok' and executed==[primary.sql,good.query.sql] and len(answered)==1
    assert calls[-1][1]['reference_mode']=='required_scalars'
    assert calls[-1][1]['required_scalar_columns']==['total','money']


def test_empty_comparisons_cannot_pass_direct_verification():
    v=Verification(query=sql(),comparisons=[])
    with pytest.raises(ContractError,match='got 0'):
        verify_comparisons(v,data([{'total':16}]),data([{'total':16}]))


def test_normalize_nonapproved_ui_filter_without_rewriting_sql():
    from src.adaptive_contract import normalize_review_filterability
    rv=review(columns=[col('top_customer_id','identifier',source='customers.id',filterable=True),
                       col('gap','number',filterable=True),
                       col('gender','dimension',source='customers.gioi_tinh',filterable=True),
                       col('city','dimension',source='customers.tinh_thanh',filterable=False)])
    normalized,disabled=normalize_review_filterability(rv,CATALOG)
    assert disabled==['top_customer_id','gap']
    assert [c.filterable for c in normalized.columns]==[False,False,True,False]
    assert rv.columns[0].filterable
    validate_review(normalized,sql(),CATALOG)


def test_normalize_does_not_hide_unknown_source():
    from src.adaptive_contract import normalize_review_filterability
    rv=review(columns=[col('x','dimension',source='customers.nonexistent',filterable=True)])
    normalized,_=normalize_review_filterability(rv,CATALOG)
    with pytest.raises(ContractError,match='Unknown source field'):
        validate_review(normalized,sql(),CATALOG)


def test_normalize_does_not_hide_phone_type_error():
    from src.adaptive_contract import normalize_review_filterability
    rv=review(columns=[col('x','dimension',source='customers.phone',filterable=True)])
    normalized,_=normalize_review_filterability(rv,CATALOG)
    with pytest.raises(ContractError,match='phone'):
        validate_review(normalized,sql(),CATALOG)


def test_ui_filter_metadata_does_not_trigger_main_sql_repair():
    candidate=sql('SELECT id AS top_customer_id FROM data_analytics.customers')
    rv=review(columns=[col('top_customer_id','identifier',source='customers.id',filterable=True)],grain=['top_customer_id'])
    r,calls,audits,executed,_=harness([('intent',intent()),('sql',candidate),('review',rv)],
        [data([{'top_customer_id':1},{'top_customer_id':2}])])
    assert r['status']=='ok' and executed==[candidate.sql]
    assert [x[0] for x in calls]==['intent','sql','review']
    assert any(a['event']=='adaptive_metadata_normalized' for a in audits)
    assert not any(a['event']=='adaptive_repair' for a in audits)
    assert r['data']['column_metadata'][0]['filterable'] is False


def test_sql_parse_diagnostic_keeps_location_token_and_version():
    from src.sql_diagnostics import format_sql_parse_error
    exc = ValueError('fallback')
    exc.errors = [{'description': 'Invalid expression', 'line': 4, 'col': 19,
                   'highlight': '\x1b[4mFROM\x1b[0m', 'start_context': 'SELECT COUNT(', 'end_context': ' table'}]
    message = format_sql_parse_error(exc, parser_version='test-version')
    assert 'line 4, col 19' in message and 'Invalid expression' in message
    assert "token='FROM'" in message and 'sqlglot test-version' in message
    assert '\x1b' not in message


def test_sql_parse_diagnostic_fallback_is_bounded():
    from src.sql_diagnostics import format_sql_parse_error
    message = format_sql_parse_error(ValueError('Unexpected token ' + 'x' * 20000))
    assert 'Unexpected token' in message and len(message) <= 1400


def test_generation_repair_passes_parser_diagnostic_and_previous_candidate():
    from src.sql_diagnostics import format_sql_parse_error
    bad = sql('SELECT COUNT( FROM data_analytics.order_items')
    good = sql('SELECT COUNT(*) AS total FROM data_analytics.order_items')
    exc = ValueError('Invalid expression')
    exc.errors = [{'description': 'Expected expression', 'line': 1, 'col': 18, 'highlight': 'FROM'}]
    def guard(q):
        if q == bad.sql:
            raise ValueError(format_sql_parse_error(exc))
        return q, ['order_items'], 'hash'
    r,calls,audits,executed,answered=harness([('intent',intent()),('sql',bad),('sql',good),('review',review())],
        [data([{'total':1}])],guard=guard)
    assert r['status']=='ok' and executed==[good.sql] and len(answered)==1
    payload=calls[2][1]
    assert 'line 1, col 18' in payload['feedback'][0]
    assert payload['previous_candidate']['sql']==bad.sql
    repair=next(a for a in audits if a['event']=='adaptive_repair')
    assert repair['sql']==bad.sql and 'Expected expression' in repair['details']['error']


def test_parser_failure_remains_fail_closed():
    from src.sql_diagnostics import format_sql_parse_error
    def guard(q):
        raise ValueError(format_sql_parse_error(ValueError('Unexpected token')))
    r,_,audits,executed,answered=harness([('intent',intent()),('sql',sql())],[],guard=guard,attempts=1)
    assert r['status']=='error' and 'Unexpected token' in r['explanation']
    assert not executed and not answered
    assert not any(a['event']=='adaptive_validated' for a in audits)


def test_real_sql_guard_parser_diagnostic_when_dependencies_available():
    pytest.importorskip('sqlglot')
    pytest.importorskip('google.cloud.bigquery')
    from src.bigquery_runtime import BigQuerySQLRejected, check_bigquery_sql
    with pytest.raises(BigQuerySQLRejected, match='Không phân tích được GoogleSQL') as exc:
        check_bigquery_sql('SELECT * FROM data_analytics.order_items WHERE (')
    assert 'sqlglot' in str(exc.value) and 'BigQuery dialect' in str(exc.value)
    # The diagnostic must not relax the read-only or table access rules.
    with pytest.raises(BigQuerySQLRejected):
        check_bigquery_sql('DELETE FROM data_analytics.order_items WHERE TRUE')
    with pytest.raises(BigQuerySQLRejected):
        check_bigquery_sql('SELECT * FROM data_analytics.unapproved_table')
