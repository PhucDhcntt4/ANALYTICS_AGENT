"""Runs when the production SDK dependencies are installed.
Does not contact AI providers or BigQuery; tests SDK binding/guard contracts.
"""
import pytest
pytest.importorskip('sqlglot')
pytest.importorskip('google.cloud.bigquery')
from evaluation.semantic_cases import cases
from src.semantic import catalog
from src.structured_sql_compiler import compile_plan
from src.sql_generator import validate_generated_sql, SQLGenerationError
from src.agent import _parse_parameters
from src.bigquery_runtime import _parameters, check_bigquery_sql

@pytest.mark.parametrize('case_id',[f'TC{i:02}' for i in range(1,8)])
def test_compiler_passes_runtime_guard_and_typed_bindings(case_id):
    plan=next(c['plan'] for c in cases() if c['id']==case_id)
    from src.bigquery_runtime import bigquery_dataset_id
    sql=compile_plan(plan,catalog(),bigquery_dataset_id())
    validate_generated_sql(plan,sql,catalog())
    checked,_,_=check_bigquery_sql(sql.sql)
    params=_parameters(checked,_parse_parameters(sql.parameters))
    assert len(params)==len(sql.parameters)


def test_modified_compiler_sql_rejected():
    plan=next(c['plan'] for c in cases() if c['id']=='TC06')
    from src.bigquery_runtime import bigquery_dataset_id
    sql=compile_plan(plan,catalog(),bigquery_dataset_id())
    modified=sql.model_copy(update={'sql':sql.sql.replace('COALESCE(f.recent, FALSE) IS FALSE','COALESCE(f.recent, FALSE) IS TRUE')})
    with pytest.raises(SQLGenerationError): validate_generated_sql(plan,modified,catalog())
