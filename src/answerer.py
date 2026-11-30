"""Dùng Gemini diễn giải kết quả BigQuery thành câu trả lời."""

from __future__ import annotations

import json
from typing import Any

from google import genai
from google.genai import types
from pydantic import BaseModel, ConfigDict

from .config import load_settings
from .planner import SQLPlan
from .prompt_loader import load_prompt
from .semantic import catalog


class AnalysisAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str
    limitations: list[str]


def explain_result(
    question: str,
    plan: SQLPlan,
    data: dict[str, Any],
    *,
    ai_client: Any | None = None,
) -> AnalysisAnswer:
    """Giải thích kết quả phân tích; không thực thi SQL."""

    rows = data.get("rows", [])

    if not rows:
        raise ValueError(
            "Không được gọi Answerer khi truy vấn không có dữ liệu"
        )

    if len(rows) > 50:
        raise ValueError(
            "Answerer chỉ được nhận tối đa 50 dòng"
        )

    settings = load_settings()

    if not settings.gemini_api_key and ai_client is None:
        raise RuntimeError(
            "Chưa cấu hình GEMINI_API_KEY trong .env"
        )

    business = catalog()["business"]

    payload = {
        "question": question,
        "planned_sql": plan.sql,
        "parameters": [
            parameter.model_dump()
            for parameter in plan.parameters
        ],
        "plan_explanation": plan.explanation,
        "columns": data.get("columns", []),
        "rows": rows,
        "truncated": data.get("truncated", False),
        "currency": business["currency"],
        "timezone": business["timezone"],
        "paid_only_source": business.get("paid_only_source", False),
        "business_notes": business.get("notes", []),
    }

    instructions = load_prompt("result_answerer.txt")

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
        response = client.models.generate_content(
            model=settings.gemini_model,
            contents=json.dumps(
                payload,
                ensure_ascii=False,
                default=str,
            ),
            config={
                "system_instruction": instructions,
                "temperature": 0.0,
                "response_mime_type": "application/json",
                "response_json_schema": AnalysisAnswer.model_json_schema(),
            },
        )

        output_text = getattr(response, "text", None)
        if not output_text:
            raise RuntimeError(
                "Gemini Answerer không trả về nội dung"
            )

        answer = AnalysisAnswer.model_validate_json(
            output_text
        )

        if not answer.answer.strip():
            raise ValueError(
                "Gemini trả về câu trả lời rỗng"
            )

        return answer

    finally:
        if owns_client:
            client.close()
