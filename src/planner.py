"""Gemini planner: câu hỏi tự nhiên -> SQL plan có cấu trúc, chưa thực thi."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types
from pydantic import BaseModel, ConfigDict

from .config import load_settings
from .bigquery_runtime import bigquery_dataset_id
from .prompt_loader import render_prompt
from .semantic import catalog
from .tools import (
    get_business_metrics,
    get_distinct_values,
    get_relationships,
)


class SQLParameter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    value: str
    data_type: Literal[
        "string",
        "integer",
        "decimal",
        "date",
        "datetime",
        "timestamp",
        "boolean",
    ]


class SQLPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["sql", "clarify"]
    sql: str
    parameters: list[SQLParameter]
    clarification: str
    explanation: str


def _sql_parameter_names(sql: str) -> set[str]:
    """Chuẩn hóa các kiểu placeholder Planner có thể sinh và lấy tên bind."""
    normalized = re.sub(
        r"\$\$([A-Za-z_][A-Za-z0-9_]*)",
        r"@\1",
        sql,
    )
    normalized = re.sub(
        r"(?<!\$)\$([A-Za-z_][A-Za-z0-9_]*)",
        r"@\1",
        normalized,
    )
    normalized = re.sub(
        r"(?<![:A-Za-z0-9_]):([A-Za-z_][A-Za-z0-9_]*)",
        r"@\1",
        normalized,
    )
    return set(re.findall(r"@([A-Za-z_][A-Za-z0-9_]*)", normalized))


def build_dimension_values() -> dict[str, Any]:
    """Đọc các giá trị dimension được catalog cho phép cung cấp cho Planner."""
    values: dict[str, Any] = {}

    for table_name, table in catalog()["tables"].items():
        for column_name in table.get("distinct_allowed", []):
            result = get_distinct_values(
                table_name,
                column_name,
                limit=50,
            )
            values[f"{table_name}.{column_name}"] = {
                "values": result["values"],
                "truncated": result["truncated"],
            }

    return values


def build_planner_metadata() -> dict[str, Any]:
    """Tạo metadata từ catalog cục bộ, không chạy truy vấn phụ trên BigQuery.

    Schema đã được duyệt nằm trong Semantic Catalog. Trước đây mỗi lần cache
    hết hạn, Planner gọi nhiều truy vấn DISTINCT/GROUP BY trên các bảng lớn
    chỉ để lấy giá trị dimension mẫu, làm tăng đáng kể độ trễ câu hỏi.
    """
    semantic_catalog = catalog()
    tables: dict[str, Any] = {}

    for table_name, table_spec in semantic_catalog["tables"].items():
        columns = table_spec["columns"]
        tables[table_name] = {
            "view": f"{bigquery_dataset_id()}.{table_name}",
            "description": table_spec["description"],
            "primary_key": table_spec["primary_key"],
            "columns": [
                {
                    "name": column_name,
                    "database_type": column_spec["data_type"],
                    "description": column_spec["description"],
                    "semantic_type": column_spec.get(
                        "semantic_type",
                        "unknown",
                    ),
                }
                for column_name, column_spec in columns.items()
            ],
        }

    return {
        "tables": tables,
        "relationships": get_relationships(),
        "business_metrics": get_business_metrics(),
        "dimension_values": {
            "order_items.order_source": {
                "values": ["pos", "sale"],
                "truncated": False,
            },
            "order_items.kenh": {
                "values": ["Offline", "Online"],
                "truncated": False,
            },
            "order_items.loai_don": {
                "values": ["Bán", "Đổi", "Trả đặt"],
                "truncated": False,
            }
        },
    }


def _validate_plan_consistency(plan: SQLPlan) -> None:
    """Kiểm tra quy tắc chéo mà JSON Schema không biểu diễn đầy đủ."""
    if plan.status == "sql":
        if not plan.sql.strip():
            raise ValueError("Plan có status=sql nhưng không chứa SQL")
        if plan.clarification.strip():
            raise ValueError("Plan SQL không được chứa clarification")
        parameter_names = [parameter.name for parameter in plan.parameters]
        if len(parameter_names) != len(set(parameter_names)):
            raise ValueError("SQL plan chứa tên parameter trùng nhau")
        used_parameters = _sql_parameter_names(plan.sql)
        provided_parameters = set(parameter_names)
        if used_parameters != provided_parameters:
            missing = sorted(used_parameters - provided_parameters)
            unused = sorted(provided_parameters - used_parameters)
            raise ValueError(
                "SQL và parameters không đồng bộ: "
                f"thiếu giá trị={missing}, parameter thừa={unused}"
            )
        return

    if plan.sql.strip():
        raise ValueError("Plan clarify không được chứa SQL")
    if plan.parameters:
        raise ValueError("Plan clarify không được chứa parameters")
    if not plan.clarification.strip():
        raise ValueError("Plan clarify phải có câu hỏi làm rõ")


_EXPLICIT_MONTH_PATTERN = re.compile(
    r"\btháng\s*(1[0-2]|[1-9])(?:\s*(?:/|năm\s+)\s*(20\d{2}))?",
    re.IGNORECASE,
)
_YEAR_PATTERN = re.compile(r"\b(20\d{2})\b")
_RELATIVE_YEAR_PATTERN = re.compile(
    r"\b(năm\s+nay|năm\s+ngoái|năm\s+trước)\b",
    re.IGNORECASE,
)


def _needs_year_clarification(question: str) -> bool:
    """Phát hiện câu hỏi có tháng cụ thể nhưng chưa xác định năm."""
    if not _EXPLICIT_MONTH_PATTERN.search(question):
        return False

    if _YEAR_PATTERN.search(question):
        return False

    if _RELATIVE_YEAR_PATTERN.search(question):
        return False

    return True


def _requested_months(question: str) -> set[tuple[int, int]]:
    """Lấy các tháng/năm được nêu rõ trong câu hỏi so sánh."""
    matches = _EXPLICIT_MONTH_PATTERN.findall(question)
    if len({int(month) for month, _ in matches}) < 2:
        return set()

    years_in_question = {int(value) for value in _YEAR_PATTERN.findall(question)}
    requested: set[tuple[int, int]] = set()

    for month_text, year_text in matches:
        if year_text:
            year = int(year_text)
        elif len(years_in_question) == 1:
            # "tháng 9 với tháng 10 năm 2026": năm ở cuối áp dụng cho cả hai.
            year = next(iter(years_in_question))
        else:
            # Nhiều năm nhưng một tháng không gắn năm là mơ hồ.
            return set()
        requested.add((year, int(month_text)))

    return requested if len(requested) >= 2 else set()


def _parameter_month(value: str, data_type: str) -> tuple[int, int] | None:
    try:
        parsed = (
            date.fromisoformat(value)
            if data_type == "date"
            else datetime.fromisoformat(value)
        )
    except ValueError:
        return None
    return parsed.year, parsed.month


def _validate_explicit_month_coverage(question: str, plan: SQLPlan) -> None:
    """Chặn SQL tự đổi các tháng mà người dùng đã nêu rõ."""
    if plan.status != "sql":
        return

    requested = _requested_months(question)
    if not requested:
        return

    planned_starts = {
        parsed
        for parameter in plan.parameters
        if "start" in parameter.name.lower()
        and parameter.data_type in {"date", "datetime"}
        and (parsed := _parameter_month(parameter.value, parameter.data_type))
        is not None
    }
    missing = requested - planned_starts
    if missing:
        labels = ", ".join(
            f"tháng {month}/{year}" for year, month in sorted(missing)
        )
        raise ValueError(
            "SQL plan không bao phủ đúng các kỳ được nêu trong "
            f"câu hỏi: thiếu {labels}"
        )


def _planner_instructions(metadata: dict[str, Any]) -> str:
    vietnam_date = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date().isoformat()
    return render_prompt(
        "sql_planner.txt",
        vietnam_date=vietnam_date,
        metadata_json=json.dumps(metadata, ensure_ascii=False, default=str),
    )


def _normalize_conversation_history(
    history: list[dict[str, Any]] | None,
) -> list[dict[str, str]]:
    """Giới hạn và làm sạch lịch sử trước khi gửi Gemini."""

    if history is None:
        return []

    if not isinstance(history, list):
        raise ValueError(
            "conversation_history phải là danh sách"
        )

    normalized: list[dict[str, str]] = []

    # Chỉ gửi 6 lượt gần nhất để tránh prompt quá dài.
    for raw_turn in history[-6:]:
        if not isinstance(raw_turn, dict):
            continue

        role = raw_turn.get("role")
        content = raw_turn.get("content")
        status = raw_turn.get("status")

        if role not in {"user", "assistant"}:
            continue

        if not isinstance(content, str):
            continue

        content = content.strip()

        if not content:
            continue

        turn = {
            "role": role,
            "content": content[:1500],
        }

        if isinstance(status, str) and status:
            turn["status"] = status

        normalized.append(turn)

    return normalized


def plan_sql(
    question: str,
    *,
    conversation_history: (
        list[dict[str, Any]] | None
    ) = None,
    ai_client: Any | None = None,
) -> SQLPlan:
    """Tạo kế hoạch SQL bằng Gemini nhưng tuyệt đối chưa chạy SQL."""
    if not isinstance(question, str):
        raise ValueError("Câu hỏi phải là chuỗi")
    question = question.strip()
    if not 3 <= len(question) <= 2000:
        raise ValueError("Câu hỏi phải có từ 3 đến 2000 ký tự")

    normalized_history = _normalize_conversation_history(
        conversation_history
    )

    # Quy tắc xác định thời gian phải mang tính tất định. Không để mô hình
    # tự chọn năm hiện tại khi người dùng chỉ nêu một tháng cụ thể.
    if (
        _needs_year_clarification(question)
        and not normalized_history
    ):
        return SQLPlan(
            status="clarify",
            sql="",
            parameters=[],
            clarification="Bạn muốn xem tháng này của năm nào?",
            explanation=(
                "Câu hỏi có nêu tháng cụ thể nhưng chưa xác định năm."
            ),
        )

    settings = load_settings()
    if not settings.gemini_api_key and ai_client is None:
        raise RuntimeError("Chưa cấu hình GEMINI_API_KEY trong .env")

    metadata = build_planner_metadata()
    client = ai_client or genai.Client(
        api_key=settings.gemini_api_key,
        http_options=types.HttpOptions(
            timeout=30_000,
            retry_options=types.HttpRetryOptions(
                attempts=3,
                initial_delay=1.0,
                max_delay=8.0,
                exp_base=2.0,
                jitter=0.5,
                http_status_codes=[
                    408,
                    429,
                    500,
                    502,
                    503,
                    504,
                ],
            ),
        ),
    )
    owns_client = ai_client is None

    try:
        instructions = _planner_instructions(metadata)
        planner_input = {
            "conversation_history": normalized_history,
            "current_question": question,
        }
        contents = json.dumps(
            planner_input,
            ensure_ascii=False,
            indent=2,
        )

        for attempt in range(2):
            response = client.models.generate_content(
                model=settings.gemini_model,
                contents=contents,
                config={
                    "system_instruction": instructions,
                    "temperature": 0.0,
                    "response_mime_type": "application/json",
                    "response_json_schema": SQLPlan.model_json_schema(),
                },
            )

            output_text = getattr(response, "text", None)
            if not output_text:
                raise RuntimeError("Gemini không trả về SQL plan")

            plan = SQLPlan.model_validate_json(output_text)
            try:
                _validate_plan_consistency(plan)
                _validate_explicit_month_coverage(question, plan)
                return plan
            except ValueError as exc:
                if attempt == 1:
                    raise
                contents = (
                    "Dữ liệu hội thoại và câu hỏi hiện tại:\n"
                    f"{json.dumps(planner_input, ensure_ascii=False, indent=2)}\n\n"
                    "Kế hoạch SQL trước không hợp lệ:\n"
                    f"{plan.model_dump_json(indent=2)}\n\n"
                    f"Lỗi kiểm tra: {exc}\n"
                    "Hãy tạo lại toàn bộ SQLPlan. Mọi parameter khai báo "
                    "phải xuất hiện trong SQL dưới dạng $$parameter_name và "
                    "SQL không được dùng placeholder thiếu parameter."
                )

        raise RuntimeError("Planner không tạo được SQL plan hợp lệ")
    finally:
        if owns_client:
            client.close()

