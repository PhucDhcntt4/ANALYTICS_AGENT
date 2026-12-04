"""Export compiler SQL and parameters without AI SDK/BigQuery SDK dependencies."""
import json
from evaluation.semantic_cases import cases
from src.semantic import catalog
from src.structured_sql_compiler import compile_plan
from src.sql_plan import validate_sql_plan_contract


def export_cases(dataset='data_analytics'):
    out=[]
    for case in cases(dataset):
        sql=compile_plan(case['plan'],catalog(),dataset)
        if sql is None: raise AssertionError(case['id']+' unsupported')
        validate_sql_plan_contract(sql)
        out.append({'id':case['id'],'question':case['question'],'analysis_plan':case['plan'].model_dump(mode='json'),'sql':sql.sql,'parameters':[p.model_dump() for p in sql.parameters],'reference_sql':case['reference_sql']})
    return out

if __name__=='__main__':
    print(json.dumps(export_cases(),ensure_ascii=False,indent=2))
