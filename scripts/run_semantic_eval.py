"""Read-only compiler or full-agent BigQuery regression runner.

python -m scripts.run_semantic_eval --mode compiler
python -m scripts.run_semantic_eval --mode agent
No hardcoded counts are used; reference SQL runs on the same dataset.
Only aggregate evidence is saved, not customer PII.
"""
from __future__ import annotations
import argparse
import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from evaluation.semantic_cases import cases
from src.semantic import catalog
from src.structured_sql_compiler import compile_plan


def equal_cell(a,b,column):
    if a is None or b is None: return a is b
    if a == b: return True
    if column.endswith('_pct'):
        try: return abs(Decimal(str(a))-Decimal(str(b))) <= Decimal('0.000001')
        except (InvalidOperation, ValueError): return False
    # No numeric coercion of identifiers/phones, only equality of SQL values.
    return False


def compare_results(actual, reference, *, ordered=False):
    ac,rc=actual.get('columns',[]),reference.get('columns',[])
    if set(ac)!=set(rc) or len(ac)!=len(rc): return False,'schema mismatch'
    if actual.get('truncated') or reference.get('truncated'): return False,'truncated result'
    ar,rr=actual.get('rows',[]),reference.get('rows',[])
    if len(ar)!=len(rr): return False,'row count mismatch'
    matches=lambda a,b: all(equal_cell(a.get(k),b.get(k),k) for k in rc)
    if ordered:
        return (True,'all ordered rows match') if all(matches(a,b) for a,b in zip(ar,rr)) else (False,'ordered values mismatch')
    # Multiset matching. Duplicate rows cannot pass by checking sets alone.
    remaining=list(rr)
    for row in ar:
        index=next((i for i,r in enumerate(remaining) if matches(row,r)),None)
        if index is None:return False,'value mismatch'
        remaining.pop(index)
    return True,'all row values match'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode',choices=['compiler','agent'],default='compiler')
    parser.add_argument('--case',action='append',help='Only run selected case IDs')
    parser.add_argument('--output',default='evaluation/results/semantic_eval.json')
    args=parser.parse_args()
    from src.bigquery_runtime import execute_bigquery_sql, bigquery_dataset_id
    from src.agent import _parse_parameters, ask_analytics
    from src.sql_generator import validate_generated_sql
    from src.result_validator import validate_result
    data=catalog(); records=[]
    for item in cases(bigquery_dataset_id()):
        if args.case and item['id'] not in args.case: continue
        try:
            if args.mode=='compiler':
                sql=compile_plan(item['plan'],data,bigquery_dataset_id())
                if sql is None: raise ValueError('Unsupported plan')
                validate_generated_sql(item['plan'],sql,data)
                actual=execute_bigquery_sql(sql.sql,parameters=_parse_parameters(sql.parameters),max_rows=10000)
                validate_result(item['plan'],actual,data)
            else:
                response=ask_analytics(item['question'])
                if response.get('status') not in {'ok','partial','no_rows'}: raise ValueError('Agent status: '+str(response.get('status')))
                actual=response['data']
            expected=execute_bigquery_sql(item['reference_sql'],max_rows=10000)
            # A natural-language agent may use other aliases; intentionally
            # keep schema checks strict for the versioned golden contract.
            passed,reason=compare_results(actual,expected,ordered=bool(item['plan'].sort))
            record={'id':item['id'],'pass':passed,'reason':reason,'actual_rows':actual['row_count'],'expected_rows':expected['row_count'],'actual_job_id':actual.get('bigquery_job_id'),'reference_job_id':expected.get('bigquery_job_id'),'sql_hash':actual.get('sql_hash')}
        except Exception as exc:
            record={'id':item['id'],'pass':False,'reason':type(exc).__name__+': '+str(exc)[:500]}
        print(item['id'], 'PASS' if record['pass'] else 'FAIL', record['reason'])
        records.append(record)
    if not records: raise SystemExit('No matching test cases')
    path=Path(args.output);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps({'time':datetime.now(timezone.utc).isoformat(),'mode':args.mode,'cases':records},ensure_ascii=False,indent=2),encoding='utf-8')
    raise SystemExit(0 if all(r['pass'] for r in records) else 1)

if __name__=='__main__': main()
