"""Deterministic SQL repair diagnostics and loop control for pipeline v2."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import re
from typing import Any

from ..sql_plan import SQLPlan


TECHNICAL_CATEGORIES = {
    "sql_parse",
    "type_mismatch",
    "schema_resolution",
    "parameter_contract",
    "sql_syntax",
    "execution",
}


@dataclass(frozen=True)
class RepairDiagnostic:
    source: str
    phase: str
    category: str
    message: str
    location: str
    signature: str
    repeated_count: int
    sql_hash: str
    duplicate_sql: bool
    repairable: bool

    def payload(self) -> dict[str, Any]:
        return asdict(self)


def sql_fingerprint(sql: str) -> str:
    normalized = " ".join((sql or "").split()).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def _location(message: str) -> str:
    for pattern in (
        r"line\s+\d+\s*,\s*col\s*\d+",
        r"at\s*\[\s*\d+\s*:\s*\d+\s*\]",
        r"location:\s*[^;\n]+",
    ):
        match = re.search(pattern, message, re.IGNORECASE)
        if match:
            return match.group(0)[:240]
    return ""


def _category(phase: str, message: str, exc: Exception) -> tuple[str, str, bool]:
    lowered = message.casefold()
    class_name = type(exc).__name__.casefold()
    if phase in {"independent_review", "result_validation", "grouped_reference", "scalar_reference"}:
        return "business_verification", "semantic_reviewer", False
    if any(token in lowered for token in ("ddl", "dml", "chỉ cho phép", "read-only", "không cho phép")):
        return "safety_policy", "sql_guard", False
    if "không phân tích được googlesql" in lowered or "parseerror" in class_name:
        return "sql_parse", "sqlglot", True
    if (
        "repeated a previously failed candidate" in lowered
        or "repeated a previously failed reference candidate" in lowered
    ):
        return "sql_syntax", "repair_controller", True
    if "parameter" in lowered and any(
        token in lowered for token in ("không khớp", "not match", "missing", "extra", "synchronized")
    ):
        return "parameter_contract", "sql_contract", True
    if any(
        token in lowered
        for token in (
            "no matching signature",
            "unable to coerce",
            "incompatible type",
            "common supertype",
            "has changed type",
        )
    ):
        return "type_mismatch", "bigquery", True
    if any(
        token in lowered
        for token in (
            "unrecognized name",
            "not found inside",
            "column not found",
            "name not found",
            "ambiguous",
        )
    ):
        return "schema_resolution", "bigquery", True
    if any(
        token in lowered
        for token in (
            "syntax error",
            "unexpected keyword",
            "unexpected token",
            "expecting )",
            "nested arrays",
            "correlated subqueries",
        )
    ):
        return "sql_syntax", "bigquery" if phase != "unified_planning" else "sqlglot", True
    if any(token in lowered for token in ("quota", "billing", "permission", "access denied", "forbidden")):
        return "infrastructure", "bigquery", False
    if phase in {
        "dry_run",
        "execution",
        "reference_guard",
        "reference_dry_run",
        "reference_execution",
    }:
        return "execution", "bigquery", True
    return "orchestration", "pipeline", False


def _signature(category: str, message: str) -> str:
    stable = message.casefold()
    stable = re.sub(r"job id:\s*[a-z0-9-]+", "job id:<id>", stable)
    stable = re.sub(r"https?://\S+", "<url>", stable)
    stable = re.sub(r"\s+", " ", stable).strip()[:800]
    return hashlib.sha256(f"{category}|{stable}".encode("utf-8")).hexdigest()[:16]


def relevant_schema(metadata: dict[str, Any], sql: str) -> dict[str, Any]:
    tables = metadata.get("tables", {})
    lowered = (sql or "").casefold()
    selected = {
        name: {
            "description": definition.get("description", ""),
            "primary_key": definition.get("primary_key"),
            "columns": {
                column_name: {
                    "data_type": column.get("data_type"),
                    "semantic": column.get("semantic"),
                    "description": column.get("description", ""),
                }
                for column_name, column in definition.get("columns", {}).items()
            },
        }
        for name, definition in tables.items()
        if re.search(rf"(?<![a-z0-9_]){re.escape(name.casefold())}(?![a-z0-9_])", lowered)
    }
    # Guard failures can happen before table extraction. The current catalog is
    # intentionally small; include all approved schemas rather than guess.
    if not selected:
        return {
            name: {
                "description": definition.get("description", ""),
                "primary_key": definition.get("primary_key"),
                "columns": {
                    column_name: {
                        "data_type": column.get("data_type"),
                        "semantic": column.get("semantic"),
                        "description": column.get("description", ""),
                    }
                    for column_name, column in definition.get("columns", {}).items()
                },
            }
            for name, definition in tables.items()
        }
    return selected


class SQLRepairTracker:
    """Request-local memory for targeted SQL repair and loop detection."""

    def __init__(self, metadata: dict[str, Any]) -> None:
        self.metadata = metadata
        self.failures: list[dict[str, Any]] = []
        self.failed_sql_hashes: set[str] = set()
        self.candidate_counts: dict[str, int] = {}
        self.signature_counts: dict[str, int] = {}

    def register_candidate(self, plan: SQLPlan) -> tuple[str, bool, int]:
        fingerprint = sql_fingerprint(plan.sql)
        count = self.candidate_counts.get(fingerprint, 0) + 1
        self.candidate_counts[fingerprint] = count
        return fingerprint, fingerprint in self.failed_sql_hashes, count

    def capture(self, phase: str, exc: Exception, plan: SQLPlan | None) -> RepairDiagnostic:
        # Keep the provider/BigQuery message intact for the next repair call.
        # The audit/UI layer may choose a shorter presentation separately.
        message = str(exc).strip() or type(exc).__name__
        category, source, repairable = _category(phase, message, exc)
        fingerprint = sql_fingerprint(plan.sql) if plan else ""
        # A candidate may legitimately be reviewed more than once before it
        # reaches its first technical failure. Only treat it as a duplicate
        # repair when the same SQL had already failed technically earlier in
        # this request; candidate occurrence count alone is not sufficient.
        failed_before = bool(fingerprint and fingerprint in self.failed_sql_hashes)
        if fingerprint and repairable and category in TECHNICAL_CATEGORIES:
            self.failed_sql_hashes.add(fingerprint)
        signature = _signature(category, message)
        repeated = self.signature_counts.get(signature, 0) + 1
        self.signature_counts[signature] = repeated
        duplicate = failed_before
        diagnostic = RepairDiagnostic(
            source=source,
            phase=phase,
            category=category,
            message=message,
            location=_location(message),
            signature=signature,
            repeated_count=repeated,
            sql_hash=fingerprint,
            duplicate_sql=duplicate,
            repairable=repairable and category in TECHNICAL_CATEGORIES,
        )
        self.failures.append(diagnostic.payload())
        return diagnostic

    def repair_payload(
        self,
        *,
        question: str,
        plan: SQLPlan,
        diagnostic: RepairDiagnostic,
        unified_plan: Any,
        request_policy: dict[str, Any],
        target: str = "primary",
    ) -> dict[str, Any]:
        unified = (
            unified_plan.model_dump(mode="json")
            if hasattr(unified_plan, "model_dump")
            else unified_plan
        )
        return {
            "repair_target": target,
            "current_question": question,
            "immutable_business_contract": {
                "method": (unified or {}).get("method", ""),
                "requirements": (unified or {}).get("requirements", []),
                "assumptions": (unified or {}).get("assumptions", []),
                "request_policy": request_policy,
            },
            "latest_sql_plan": plan.model_dump(mode="json"),
            "diagnostic": diagnostic.payload(),
            "relevant_schema": relevant_schema(self.metadata, plan.sql),
            "failed_repairs": self.failures.copy(),
            "instructions": (
                "Edit the latest SQLPlan with the smallest targeted technical change. "
                "Preserve every business requirement, KPI definition, filter, grain, "
                "time boundary, numerator, denominator and requested output."
            ),
        }

    def should_switch_model(self, diagnostic: RepairDiagnostic) -> bool:
        return diagnostic.repairable and (
            diagnostic.duplicate_sql or diagnostic.repeated_count >= 2
        )

    def should_stop(self, diagnostic: RepairDiagnostic) -> bool:
        # The exact SQL has already failed in this request. Retrying it with
        # the same active model adds cost without new evidence. A configured
        # fallback model may still receive one targeted attempt.
        return diagnostic.duplicate_sql

