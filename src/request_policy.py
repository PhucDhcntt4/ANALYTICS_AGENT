"""Small deterministic guard for explicit overrides of business default filters.

This is not a natural-language SQL compiler. Unambiguous request-level opt-outs
are resolved before either model sees the question. Ambiguous or scope-local
language stays with the planner/reviewer. The guard conservatively rejects
references to a suppressed catalog filter column unless the current question
explicitly names that dimension. It does not replace the BigQuery SQL guard.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

from .adaptive_contract import ContractError


def _fold(text: str) -> str:
    text = unicodedata.normalize('NFKD', text.casefold().replace('đ', 'd'))
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9_]+', ' ', text).strip()


# Only high-confidence blanket opt-outs, not words like "all history" or
# "khong co don Ban" (which specify a separate cohort condition).
_GLOBAL_OPTOUT = tuple(re.compile(pattern) for pattern in (
    r'\bkhong (?:duoc )?(?:tu )?(?:bo sung|them|ap dung|su dung) (?:bat ky |them |cac |moi |nhung )*(?:dieu kien|bo loc) (?:loai tru|mac dinh|ngoai|khac)\b',
    r'\bkhong (?:duoc )?(?:tu )?(?:bo sung|them|ap dung|su dung) bat ky (?:dieu kien|bo loc) nao\b',
    r'\b(?:bo|tat|vo hieu hoa|khong ap dung) (?:tat ca |toan bo |moi |bat ky )?(?:cac )?(?:bo loc|dieu kien(?: loc| loai tru)?) mac dinh\b',
    r'\bchi (?:ap dung|su dung|giu) (?:cac )?(?:dieu kien|bo loc) (?:da neu|da yeu cau|toi neu|toi yeu cau|trong cau hoi)\b',
    r'\b(?:do not|don t|never) (?:automatically )?(?:add|apply|use) (?:any )?(?:extra|additional|default) (?:exclusion |filtering )?filters\b',
    r'\bno (?:extra|additional|default) (?:exclusion |filtering )?filters\b',
))


def _mentions(text: str, terms: tuple[str, ...]) -> bool:
    return any(re.search(r'(?<![a-z0-9_])' + re.escape(t) + r'(?![a-z0-9_])', text) for t in terms if t)


@dataclass(frozen=True)
class RequestPolicy:
    blanket_optout: bool
    suppressed_fields: tuple[str, ...]
    guarded_fields: tuple[str, ...]
    explicitly_mentioned_fields: tuple[str, ...]
    terms: dict[str, tuple[str, ...]]
    unrestricted_revenue_guard: bool = False

    def payload(self) -> dict:
        return {
            'blanket_default_filter_optout': self.blanket_optout,
            'unrestricted_revenue_guard': self.unrestricted_revenue_guard,
            'suppressed_default_fields': list(self.suppressed_fields),
            'guarded_fields': list(self.guarded_fields),
            'explicitly_mentioned_fields': list(self.explicitly_mentioned_fields),
            'interpretation': (
                'Explicit current-question override: catalog default exclusions are disabled. '
                'Keep explicitly requested selection/exclusion conditions and metric definitions. '
                'A named field may be used only for its explicit purpose, not as an automatic default.'
                if self.blanket_optout else
                'Apply catalog default filters only in scopes not overridden by the current request.'
            ),
        }


def resolve_request_policy(question: str, metadata: dict) -> RequestPolicy:
    business = metadata.get('business', {})
    aliases = business.get('default_filter_terms', {})
    terms = {}
    for rules in business.get('default_filters', {}).values():
        for rule in rules:
            field = rule['field']
            terms[field] = tuple(sorted(set(_fold(x) for x in (
                field, field.rsplit('.', 1)[-1], *aliases.get(field, [])
            ))))
    text = _fold(question)
    # Don't infer a global opt-out from previous questions or from the SQL.
    blanket = any(pattern.search(text) for pattern in _GLOBAL_OPTOUT)
    mentioned = tuple(sorted(field for field, names in terms.items() if _mentions(text, names)))
    suppressed = tuple(sorted(terms)) if blanket else ()
    guarded = tuple(field for field in suppressed if field not in mentioned)
    # Conservative standalone revenue-only guard, driven by catalog terminology.
    # Mixed event/metric questions remain the responsibility of scoped review
    # and independent reference. Never infer an order-type restriction from
    # "ban si"/"ban le": these are business segments, not loai_don values.
    rule = business.get('unrestricted_revenue_guard', {})
    stripped = text
    for term in sorted((_fold(t) for t in rule.get('segment_terms', [])), key=len, reverse=True):
        stripped = re.sub(r'(?<![a-z0-9_])' + re.escape(term) + r'(?![a-z0-9_])', ' ', stripped)
    revenue_terms = tuple(_fold(t) for t in metadata.get('metrics', {}).get('sales_amount', {}).get('aliases', []))
    exceptions = tuple(_fold(t) for t in rule.get('scope_exception_terms', []))
    pure_revenue = bool(rule.get('enabled') and _mentions(text, revenue_terms)
                        and not _mentions(stripped, exceptions))
    return RequestPolicy(blanket, suppressed, guarded, mentioned, terms, pure_revenue)


# This token scanner is deliberately conservative: on a SQL already accepted
# by the real parser/guard, inspect identifiers, including quoted ones. Strings,
# comments and named parameters are not source column references. It handles
# BigQuery raw/bytes strings, triple quotes, backticks and doubled quotes.
_SQL_TOKENS = re.compile(
    r"(?P<comment>--[^\r\n]*|\#[^\r\n]*|/\*[\s\S]*?\*/)"
    r"|(?P<string>(?i:rb|br|r|b)?(?:'''[\s\S]*?'''|\"\"\"[\s\S]*?\"\"\"|'(?:\\[\s\S]|''|[^'\\])*'|\"(?:\\[\s\S]|\"\"|[^\"\\])*\"))"
    r"|(?P<quoted>`(?:\\[\s\S]|[^`\\])*`)"
    r"|(?P<parameter>@[A-Za-z_][A-Za-z0-9_]*)"
    r"|(?P<identifier>[A-Za-z_][A-Za-z0-9_]*)"
)


def _identifier_tokens(sql: str) -> set[str]:
    identifiers: set[str] = set()
    for match in _SQL_TOKENS.finditer(sql):
        if match.lastgroup in {'identifier', 'quoted'}:
            identifiers.update(re.findall(r'[a-z_][a-z0-9_]*', match.group().casefold()))
    return identifiers


def validate_policy_sql(policy: RequestPolicy, sql: str) -> None:
    if not policy.guarded_fields and not policy.unrestricted_revenue_guard:
        return
    identifiers = _identifier_tokens(sql)
    if policy.unrestricted_revenue_guard and "loai_don" in identifiers:
        raise ContractError("Unrestricted revenue policy: this standalone revenue request does not request any order-type restriction or breakdown. Remove loai_don references; use signed SUM(thanh_tien) across all order types.")
    violations = [field for field in policy.guarded_fields if field.rsplit('.', 1)[-1].casefold() in identifiers]
    if violations:
        raise ContractError(
            'Explicit default-filter opt-out violated: ' + ', '.join(violations) +
            '. Remove these unrequested field references from every CTE, JOIN, filter and conditional aggregate. '
            'Keep explicitly requested conditions; do not reintroduce them in verification SQL.'
        )


def validate_policy_disclosure(policy: RequestPolicy, applied_defaults: list[str]) -> None:
    for field in policy.suppressed_fields:
        if any(_mentions(_fold(note), policy.terms[field]) for note in applied_defaults):
            raise ContractError('Suppressed filter cannot be reported as an applied default: ' + field)


def normalize_policy_disclosure(policy: RequestPolicy, applied_defaults: list[str]) -> tuple[list[str], list[str]]:
    """Policy state is authoritative; model prose is not evidence of SQL filters.

    SQL must already have passed validate_policy_sql. Discard entries describing
    suppressed defaults (including false claims they were applied), and let
    the deterministic policy footer disclose the opt-out. Retain unrelated
    defaults. Audit the discarded text separately; never change SQL here.
    """
    kept, discarded = [], []
    for note in applied_defaults:
        folded = _fold(note)
        suppressed = any(_mentions(folded, policy.terms[field])
                         for field in policy.suppressed_fields)
        optout_description = policy.blanket_optout and (
            'blanket_default_filter_optout' in folded
            or any(pattern.search(folded) for pattern in _GLOBAL_OPTOUT)
        )
        (discarded if suppressed or optout_description else kept).append(note)
    validate_policy_disclosure(policy, kept)
    return kept, discarded
