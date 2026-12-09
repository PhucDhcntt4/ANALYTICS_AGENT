"""Pure scope resolution. No LLM, no database, no implicit optional exclusions."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from .analysis_plan import AnalysisPlan, FilterCondition


def _merge_filters(*groups):
    result = []
    seen = set()
    for group in groups:
        for condition in group:
            key = (condition.field, condition.operator, repr(condition.value))
            if key not in seen:
                seen.add(key)
                result.append(condition)
    return result


def time_filters(time_range):
    if time_range is None:
        return []
    return [FilterCondition(field=time_range.field, operator=op, value=value, source="business_rule")
            for op, value in (("gte", time_range.start), ("lt", time_range.end))]


def requests_wholesale(plan: AnalysisPlan, local_filters=()) -> bool:
    """A wholesale override belongs to the current scope, never a sibling."""
    for condition in [*plan.filters, *local_filters]:
        values = condition.value if isinstance(condition.value, list) else [condition.value]
        if condition.field == "order_items.is_ban_si":
            if condition.operator in {"eq", "in"} and any(value is True for value in values):
                return True
            if condition.operator == "ne" and condition.value is False:
                return True
            if condition.operator == "not_in" and values == [False]:
                return True
        if condition.field == "order_items.cua_hang":
            if condition.operator in {"eq", "in"} and any(
                str(value).strip().casefold() == "direct" for value in values
            ):
                return True
    return False


def default_business_filters(plan: AnalysisPlan, source: str, metadata, *, local_filters=()):
    """Resolve catalog defaults at the actual grain/scope being compiled.

    Explicit field predicates replace the corresponding default. A wholesale
    comparison/exclusion in another scope must not disable this scope's filter.
    """
    result = []
    explicit = [*plan.filters, *local_filters]
    for raw in metadata.get("business", {}).get("default_filters", {}).get(source, []):
        if raw.get("unless") == "wholesale_requested" and requests_wholesale(plan, local_filters):
            continue
        # Only an explicit request for the excluded value overrides a default.
        # A compatible predicate (e.g. IS NOT NULL) does not remove it.
        if raw.get('operator') == 'ne' and raw.get('value') is True:
            if any(f.field == raw['field'] and (
                (f.operator == 'eq' and f.value is True) or
                (f.operator == 'in' and True in f.value) or
                (f.operator == 'ne' and f.value is False) or
                (f.operator == 'not_in' and f.value == [False])
            ) for f in explicit):
                continue
        payload = {key: value for key, value in raw.items() if key not in {"unless", "description"}}
        result.append(FilterCondition.model_validate(payload))
    return result


def has_scope_specific_defaults(plan: AnalysisPlan, metadata) -> bool:
    """Conservative compiler routing for scope-specific default overrides.

    Some older compilers push fact defaults into a shared WHERE clause.
    Reject those shapes rather than silently change a sibling population.
    The adaptive SQL route supports them without that restriction.
    """
    for req in [*plan.metrics, *plan.calculations, *plan.event_conditions]:
        if req in plan.metrics:
            source = metadata['metrics'][req.name]['source']
            local = scoped_filters(plan, req.scope, [], None, source, metadata)
        elif req in plan.calculations:
            source = req.field.split('.')[0]
            local = scoped_filters(plan, req.scope, req.filters, req.event_type, source, metadata)
        else:
            source = req.source
            local = scoped_filters(plan, req.scope, req.filters, req.event_type, source, metadata)
        global_defaults = default_business_filters(plan, source, metadata)
        local_defaults = default_business_filters(plan, source, metadata, local_filters=local)
        if global_defaults != local_defaults:
            return True
    return False


def scoped_filters(plan, scope_name, local_filters, event_type, source, metadata):
    scopes = {s.name: s for s in plan.scopes}
    scope = scopes.get(scope_name) if scope_name else None
    if scope_name and scope is None:
        raise ValueError(f"Unknown scope: {scope_name}")
    if scope and scope.source != source:
        raise ValueError("Scope source does not match request source")
    if scope and event_type and event_type != scope.event_type:
        raise ValueError("Conflicting scope event_type")
    kind = event_type or (scope.event_type if scope else None)
    conditions = _merge_filters(scope.filters if scope else [], time_filters(scope.time_range) if scope else [], local_filters)
    if any(f.field.split('.')[0] != source for f in conditions):
        raise ValueError("Cross-source scope filter")
    if kind == "purchase":
        required = [FilterCondition.model_validate(f) for f in metadata['business_concepts']['valid_sale']['required_filters']]
    elif kind in {"return", "exchange"}:
        required = [FilterCondition(field="order_items.loai_don", operator="eq", value={"return":"Trả","exchange":"Đổi"}[kind], source="business_rule")]
    else:
        required = []
    for rule in required:
        for existing in conditions:
            if existing.field == rule.field and (existing.operator != rule.operator or existing.value != rule.value):
                raise ValueError(f"Conflicting event filter: {rule.field}")
    return _merge_filters(conditions, required)


def validate_scope_contract(plan: AnalysisPlan, metadata):
    names = [s.name for s in plan.scopes]
    if len(names) != len(set(names)):
        raise ValueError("Duplicate scope names")
    events = {e.name for e in plan.event_conditions}
    grouped = set()
    for group in plan.event_any_groups:
        if len(group) < 2 or len(group) != len(set(group)) or not set(group) <= events or grouped.intersection(group):
            raise ValueError("Each OR group must contain distinct existing event names and not overlap")
        grouped.update(group)
    used = {r.scope for r in [*plan.metrics, *plan.calculations, *plan.event_conditions] if r.scope}
    unknown = used - set(names)
    unused = set(names) - used
    if unknown or unused:
        raise ValueError(
            f"Scope reference mismatch: undefined={sorted(unknown)}, unused={sorted(unused)}. "
            "Every scope must be referenced by metrics[].scope, calculations[].scope "
            "or event_conditions[].scope. Attach the correct scope to its intended request; "
            "remove only duplicate definitions, never remove unique business filters."
        )
    for scope in plan.scopes:
        if scope.source != "order_items":
            raise ValueError("Only order_items fact scopes are supported")
        if scope.time_range and scope.time_range.field.split('.')[0] != scope.source:
            raise ValueError("Scope time_range source mismatch")
    for e in plan.event_conditions:
        conditions = scoped_filters(plan,e.scope,e.filters,e.event_type,e.source,metadata)
        # Legacy explicit transaction types remain valid. A category/date-only
        # event is ambiguous: require an explicit purchase/transaction intent.
        if e.source == 'order_items' and not (e.scope or e.event_type or any(f.field == 'order_items.loai_don' for f in conditions)):
            if not conditions or any(f.field != 'order_items.is_ban_si' for f in conditions):
                raise ValueError(f"Event {e.name} requires event_type or explicit loai_don; purchase means valid_sale")
    for c in plan.calculations:
        source = c.field.split('.')[0]
        scoped_filters(plan,c.scope,c.filters,c.event_type,source,metadata)
        if source == 'order_items' and not (c.scope or c.event_type or 'valid_sale' in plan.concepts or any(f.field == 'order_items.loai_don' for f in c.filters)):
            raise ValueError(f'Calculation {c.alias} requires an explicit fact scope or event_type')
        if c.output_type == 'date':
            table,col=c.field.split('.')
            if c.operation not in {'min','max'} or metadata['tables'][table]['columns'][col]['data_type'].upper() not in {'DATE','DATETIME','TIMESTAMP','TIMESTAMPTZ'}:
                raise ValueError('date output requires min/max of temporal field')
    for m in plan.metrics:
        if m.scope:
            spec = metadata['metrics'][m.name]
            conditions = scoped_filters(plan,m.scope,[],None,spec['source'],metadata)
            concept = spec.get('compiler',{}).get('concept')
            if concept:
                for raw in metadata['business_concepts'][concept].get('required_filters', []):
                    rule=FilterCondition.model_validate(raw)
                    if any(f.field == rule.field and (f.operator != rule.operator or f.value != rule.value) for f in conditions):
                        raise ValueError(f'Metric {m.name} conflicts with scope {m.scope}')
    return plan


def normalize_customer_scope_filters(plan: AnalysisPlan):
    """Lift misplaced customer predicates out of order-item scopes.

    A customer predicate cannot have a different meaning inside an
    ``order_items`` scope because both tables are joined by the same customer
    key. Keeping it there only creates an invalid cross-source scope. The
    predicate is preserved globally; no business condition is discarded.
    """

    if plan.status != "analysis" or plan.entity != "customer":
        return plan

    global_filters = list(plan.filters)
    scopes = []
    event_names = {event.name for event in plan.event_conditions}
    referenced = {
        request.scope
        for request in [
            *plan.metrics,
            *plan.calculations,
            *plan.event_conditions,
        ]
        if request.scope
    }
    changed = False

    for scope in plan.scopes:
        if scope.source != "order_items":
            scopes.append(scope)
            continue
        customer_filters = [
            condition
            for condition in scope.filters
            if condition.field.startswith("customers.")
        ]
        fact_filters = [
            condition
            for condition in scope.filters
            if not condition.field.startswith("customers.")
        ]
        if not customer_filters:
            scopes.append(scope)
            continue
        changed = True
        global_filters = _merge_filters(global_filters, customer_filters)

        # If moving the customer predicate leaves a completely empty orphan
        # definition, it carries no remaining business meaning. Keep scopes
        # that are referenced or whose exact name can be attached to an event.
        is_empty_orphan = (
            not fact_filters
            and scope.time_range is None
            and scope.name not in referenced
            and scope.name not in event_names
        )
        if not is_empty_orphan:
            scopes.append(scope.model_copy(update={"filters": fact_filters}))

    if not changed:
        return plan
    return plan.model_copy(
        update={"filters": global_filters, "scopes": scopes}
    )


def normalize_named_scope_references(plan: AnalysisPlan):
    """Attach an event to the scope with the exact same unique name.

    This is an identity repair, not a semantic guess. Different names, metric
    aliases and calculations are intentionally left untouched for validation
    and an LLM retry.
    """

    if plan.status != "analysis" or not plan.scopes:
        return plan
    scope_by_name = {scope.name: scope for scope in plan.scopes}
    if len(scope_by_name) != len(plan.scopes):
        return plan

    changed = False
    events = []
    for event in plan.event_conditions:
        matching = scope_by_name.get(event.name)
        if (
            event.scope is None
            and matching is not None
            and event.source == matching.source
        ):
            event = event.model_copy(update={"scope": matching.name})
            changed = True
        events.append(event)
    if not changed:
        return plan
    return plan.model_copy(update={"event_conditions": events})



def _predicate_signature(conditions, metadata):
    """Exact predicate identity, ignoring provenance and ISO timestamp spelling.

    No subset matching: a narrower or broader scope is not redundant.
    """
    def value_key(field, value):
        table, column = field.split('.')
        dtype = metadata['tables'][table]['columns'][column]['data_type'].upper()
        if isinstance(value, list):
            return tuple(value_key(field, item) for item in value)
        if value is None:
            return ('null', '')
        if dtype in {'TIMESTAMP', 'TIMESTAMPTZ'} and isinstance(value, str):
            dt = datetime.fromisoformat(normalized_parameter(value, dtype, metadata['business']['timezone']))
            return ('timestamp', dt.astimezone(timezone.utc).isoformat())
        return (type(value).__name__, json.dumps(value, sort_keys=True, ensure_ascii=False, default=str))

    return frozenset((f.field, f.operator, value_key(f.field, f.value)) for f in conditions)


def normalize_redundant_scopes(plan: AnalysisPlan, metadata):
    """Remove only orphan scope definitions identical to an active fact population.

    Never attach a scope based on its name, change quantifiers, or discard unique
    filters. Unknown references and genuinely unused scopes remain validation
    errors; the planner must repair those using the original question.
    """
    if plan.status != 'analysis' or not plan.scopes:
        return plan, []
    names = [s.name for s in plan.scopes]
    used = {r.scope for r in [*plan.metrics, *plan.calculations, *plan.event_conditions] if r.scope}
    if len(names) != len(set(names)) or used - set(names) or set(names) == used:
        return plan, []
    if any(s.source != 'order_items' for s in plan.scopes):
        return plan, []

    active = set()
    def remember(filters):
        active.add(_predicate_signature(filters, metadata))

    # Actual, independent event predicates, including inline event filters.
    for e in plan.event_conditions:
        if e.source == 'order_items':
            remember(scoped_filters(plan, e.scope, e.filters, e.event_type, e.source, metadata))
    # Active reusable scope definitions are already referenced explicitly.
    for s in plan.scopes:
        if s.name in used:
            remember(scoped_filters(plan, s.name, [], None, s.source, metadata))
    common = [FilterCondition.model_validate(f) for name in plan.concepts
              if metadata['business_concepts'][name].get('type') == 'filter'
              for f in metadata['business_concepts'][name].get('required_filters', [])]
    # Only mirror global aggregate scope for supported, non-comparison reports.
    # Comparison expands its scan interval, so never infer equivalence there.
    aggregate = plan.entity in {'sales', 'order'} and not plan.comparison
    customer = plan.entity == 'customer' and not plan.time_range
    if aggregate or customer:
        global_facts = [f for f in [*plan.filters, *common, *time_filters(plan.time_range)]
                        if f.field.startswith('order_items.')] if aggregate else []
        for m in plan.metrics:
            spec = metadata['metrics'][m.name]
            if spec['source'] != 'order_items' or not spec.get('compiler'):
                continue
            local = scoped_filters(plan, m.scope, [], None, spec['source'], metadata)
            concept = spec['compiler'].get('concept')
            required = [FilterCondition.model_validate(f) for f in metadata['business_concepts'][concept].get('required_filters', [])] if concept else []
            remember(_merge_filters(global_facts, common if customer and not m.scope else [], local, required))
        for c in plan.calculations:
            if c.field.startswith('order_items.'):
                local = scoped_filters(plan, c.scope, c.filters, c.event_type, 'order_items', metadata)
                remember(_merge_filters(global_facts, common if customer and not (c.scope or c.event_type) else [], local))

    removed = []
    for s in plan.scopes:
        if s.name not in used and _predicate_signature(scoped_filters(plan, s.name, [], None, s.source, metadata), metadata) in active:
            removed.append(s.name)
    if not removed:
        return plan, []
    return plan.model_copy(update={'scopes': [s for s in plan.scopes if s.name not in removed]}), removed

def normalized_parameter(value, raw_type, timezone):
    kind = raw_type.upper()
    if kind in {'BOOL','BOOLEAN'}:
        if not isinstance(value,bool):
            raise ValueError('Boolean filter must be a JSON boolean')
        return 'true' if value else 'false'
    if kind in {'TIMESTAMP','TIMESTAMPTZ','DATETIME'}:
        dt=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        tz=ZoneInfo(timezone)
        if kind == 'DATETIME':
            if dt.tzinfo: dt=dt.astimezone(tz).replace(tzinfo=None)
        elif dt.tzinfo is None: dt=dt.replace(tzinfo=tz)
        return dt.isoformat()
    return str(value)
