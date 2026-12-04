"""Build planner vocabulary from the validated Semantic Catalog.

The catalog remains the single source of truth.  This module only projects
its descriptions and aliases into a compact, SQL-free dictionary for an LLM.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any


def _terms(name: str, spec: dict[str, Any]) -> list[str]:
    values = [name, *spec.get("aliases", [])]
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value).strip()
        key = text.casefold()
        if text and key not in seen:
            seen.add(key)
            result.append(text)
    return result


def build_business_dictionary(
    semantic_catalog: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Return all user-facing business vocabulary without SQL expressions."""

    dictionary: dict[str, dict[str, Any]] = {
        "entities": {},
        "metrics": {},
        "dimensions": {},
        "concepts": {},
        "fields": {},
    }

    for name, spec in semantic_catalog.get("entities", {}).items():
        dictionary["entities"][name] = {
            "terms": _terms(name, spec),
            "description": spec["description"],
            "base_table": spec["base_table"],
        }

    for name, spec in semantic_catalog.get("metrics", {}).items():
        dictionary["metrics"][name] = {
            "terms": _terms(name, spec),
            "description": spec["description"],
            "source": spec["source"],
        }

    for name, spec in semantic_catalog.get("dimensions", {}).items():
        dictionary["dimensions"][name] = {
            "terms": _terms(name, spec),
            "description": spec["description"],
            "field": spec["field"],
            "type": spec["type"],
        }

    for name, spec in semantic_catalog.get("business_concepts", {}).items():
        dictionary["concepts"][name] = {
            "terms": _terms(name, spec),
            "description": spec["description"],
            "entity": spec["entity"],
            "type": spec["type"],
        }

    for table_name, table in semantic_catalog.get("tables", {}).items():
        for column_name, column in table.get("columns", {}).items():
            reference = f"{table_name}.{column_name}"
            dictionary["fields"][reference] = {
                "terms": _terms(column_name, column),
                "description": column["description"],
                "data_type": column["data_type"],
                "semantic_type": column.get("semantic_type", "unknown"),
            }

    return dictionary


def _normalize_text(value: str, *, strip_accents: bool) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    if strip_accents:
        value = "".join(
            char for char in value if not unicodedata.combining(char)
        )
        value = value.replace("đ", "d")
    else:
        value = unicodedata.normalize("NFC", value)
    return " ".join(re.findall(r"\w+", value, flags=re.UNICODE))


def _contains_phrase(text: str, phrase: str) -> bool:
    return bool(
        re.search(
            rf"(?<!\w){re.escape(phrase)}(?!\w)",
            text,
            flags=re.UNICODE,
        )
    )


def retrieve_business_terms(
    question: str,
    dictionary: dict[str, dict[str, Any]],
    *,
    limit_per_kind: int = 8,
) -> dict[str, list[dict[str, Any]]]:
    """Retrieve likely semantics as hints, without deciding the intent."""

    accented_question = _normalize_text(question, strip_accents=False)
    plain_question = _normalize_text(question, strip_accents=True)
    matches: dict[str, list[dict[str, Any]]] = {}
    optional_keys = (
        "source",
        "field",
        "type",
        "entity",
        "base_table",
        "data_type",
    )
    for kind, entries in dictionary.items():
        ranked: list[tuple[float, str, dict[str, Any], str]] = []
        for name, spec in entries.items():
            best_score = 0.0
            best_term = ""
            for term in spec.get("terms", []):
                accented_term = _normalize_text(
                    str(term),
                    strip_accents=False,
                )
                plain_term = _normalize_text(str(term), strip_accents=True)
                if not accented_term:
                    continue
                token_count = len(accented_term.split())
                if _contains_phrase(accented_question, accented_term):
                    score = token_count * 100.0 + 20.0
                elif token_count > 1 and _contains_phrase(
                    plain_question,
                    plain_term,
                ):
                    score = token_count * 100.0 + 10.0
                else:
                    score = 0.0
                if score > best_score:
                    best_score = score
                    best_term = str(term)
            if best_score >= 1.0:
                ranked.append((best_score, name, spec, best_term))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        matches[kind] = []
        for _, name, spec, matched_term in ranked[:limit_per_kind]:
            candidate = {
                "name": name,
                "matched_term": matched_term,
                "description": spec["description"],
            }
            candidate.update(
                {key: spec[key] for key in optional_keys if key in spec}
            )
            matches[kind].append(candidate)
    return matches
