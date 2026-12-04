"""Deterministic checks on returned schema/grain and explicitly requested presence."""
from __future__ import annotations


def output_metadata(plan, catalog):
    fields = []
    emitted = set()
    for d in plan.dimensions:
        t,c=d.field.split('.')
        table_spec=catalog['tables'][t]
        spec=table_spec['columns'][c]
        name=d.alias or c
        semantic=spec.get('semantic_type','unknown')
        if d.time_grain: semantic='date'
        if c=='phone': semantic='phone'
        if c in {'id','order_id','line_id','ma_don'}: semantic='identifier'
        # The client must not guess that every short result column is a
        # categorical filter.  Only catalog-approved dimensions with a
        # bounded business vocabulary (``distinct_allowed``) expose a table
        # filter.  Measures, identifiers and time buckets therefore never
        # receive a meaningless "Tất cả" control.
        filterable=(
            semantic == 'dimension'
            and c in set(table_spec.get('distinct_allowed', []))
        )
        fields.append({
            'name':name,
            'semantic_type':semantic,
            'source_field':d.field,
            'filterable':filterable,
        })
        emitted.add(name)
    for m in plan.metrics:
        spec=catalog['metrics'][m.name]
        name=m.alias or m.name
        definition=spec.get('compiler',{})
        output_fields=definition.get('output_fields',[])
        if output_fields:
            for output_name in output_fields:
                if output_name in emitted:
                    continue
                semantic = 'date' if output_name == 'period_month' else 'count'
                fields.append({'name':output_name,'semantic_type':semantic,'unit':None})
                emitted.add(output_name)
            continue
        field=definition.get('field','')
        semantic='percentage' if m.name.endswith('_pct') else 'count' if definition.get('operation')=='count_distinct' or m.name.endswith('_count') else 'currency' if field.endswith('.thanh_tien') or m.name=='average_order_value' else 'number'
        fields.append({'name':name,'semantic_type':semantic,'unit': {'currency':'VND','percentage':'%'}.get(semantic)})
        emitted.add(name)
        if plan.comparison and m.name==plan.comparison.metric:
            fields.append({'name':name+'_previous','semantic_type':semantic})
            if plan.comparison.include_absolute_change: fields.append({'name':name+'_change','semantic_type':semantic})
            if plan.comparison.include_percentage_change: fields.append({'name':name+'_change_pct','semantic_type':'percentage','unit':'%'})
    for c in plan.calculations:
        semantic='date' if c.output_type=='date' else 'count' if c.operation.startswith('count') else 'currency' if c.field.endswith('.thanh_tien') else 'number'
        fields.append({'name':c.alias,'semantic_type':semantic,'unit':'VND' if semantic=='currency' else None})
    return fields


def validate_result(plan, result, catalog):
    expected={f['name'] for f in output_metadata(plan,catalog)}
    actual=result.get('columns',[])
    if set(actual)!=expected or len(actual)!=len(expected):
        raise ValueError(f'Result schema mismatch: expected {sorted(expected)}, got {actual}')
    rows=result.get('rows',[])
    if any(set(r)!=expected for r in rows): raise ValueError('Result row schema mismatch')
    keys=[d.alias or d.field.split('.')[-1] for d in plan.dimensions]
    if keys and (plan.metrics or plan.calculations or plan.entity=='customer' and any(d.field=='customers.id' for d in plan.dimensions)):
        tuples=[tuple(str(r[k]) if r[k] is not None else None for k in keys) for r in rows]
        if len(set(tuples))!=len(tuples): raise ValueError('Duplicate output grain')
    for d in plan.dimensions:
        if d.field!='customers.phone': continue
        key=d.alias or 'phone'
        present=lambda r:r[key] is not None and bool(str(r[key]).strip())
        if 'customer_with_phone' in plan.concepts and any(not present(r) for r in rows): raise ValueError('Unexpected missing phone')
        if 'customer_without_phone' in plan.concepts and any(present(r) for r in rows): raise ValueError('Unexpected present phone')
    return result
