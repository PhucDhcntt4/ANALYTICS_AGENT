"""Bounded diagnostics for SQL parser failures, without changing guard policy."""
from __future__ import annotations

import re
from typing import Any

_ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')


def _clean(value: Any, limit: int) -> str:
    text = _ANSI.sub('', str(value or ''))
    text = ' '.join(text.split())
    # Remove other control characters; preserve visible SQL and Unicode.
    return ''.join(ch for ch in text if ch.isprintable())[:limit]


def format_sql_parse_error(exc: Exception, *, parser_version: str = '') -> str:
    """Return useful, bounded error details for logs and the existing repair loop.

    sqlglot exposes structured errors on ParseError.errors. The fallback also
    handles parser versions without structured metadata. Never approve SQL on
    parser failure; this helper only formats a rejection.
    """
    details = []
    errors = getattr(exc, 'errors', None)
    if isinstance(errors, (list, tuple)):
        for item in errors[:2]:
            if not isinstance(item, dict):
                continue
            description = _clean(item.get('description'), 220)
            line, col = item.get('line'), item.get('col')
            location = f'line {line}, col {col}' if isinstance(line, int) and isinstance(col, int) else ''
            token = _clean(item.get('highlight'), 100)
            context = _clean(str(item.get('start_context') or '')[-100:] + str(item.get('highlight') or '')[:100] + str(item.get('end_context') or '')[:100], 300)
            parts = [p for p in (location, description, f'token={token!r}' if token else '', f'near={context!r}' if context else '') if p]
            if parts:
                details.append('; '.join(parts))
    detail = ' | '.join(details) or _clean(exc, 650) or type(exc).__name__
    version = _clean(parser_version, 40)
    suffix = f' (sqlglot {version}; BigQuery dialect)' if version else ' (BigQuery dialect)'
    return ('Không phân tích được GoogleSQL' + suffix + ': ' + detail)[:1400]
