"""Abstraction cho Gemini và OpenAI Structured Outputs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

from .config import Settings


ProviderName = Literal["gemini", "openai"]
StructuredModel = TypeVar("StructuredModel", bound=BaseModel)


@dataclass
class AIClientHandle:
    provider: ProviderName
    client: Any
    model: str
    owns_client: bool


def validate_provider_credentials(settings: Settings) -> None:
    """Kiểm tra API key của provider đang được chọn."""

    if settings.ai_provider == "gemini" and not settings.gemini_api_key:
        raise RuntimeError("Thiếu GEMINI_API_KEY trong file .env")

    if settings.ai_provider == "openai" and not settings.openai_api_key:
        raise RuntimeError("Thiếu OPENAI_API_KEY trong file .env")


def create_ai_client(
    settings: Settings,
    *,
    injected_client: Any | None = None,
) -> AIClientHandle:
    """Tạo client theo AI_PROVIDER; injected client giữ tương thích test."""

    if injected_client is not None:
        return AIClientHandle(
            provider="gemini",
            client=injected_client,
            model=settings.gemini_model,
            owns_client=False,
        )

    validate_provider_credentials(settings)

    if settings.ai_provider == "openai":
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError(
                "Chưa cài thư viện openai; hãy cài lại requirements.txt"
            ) from exc

        return AIClientHandle(
            provider="openai",
            client=OpenAI(
                api_key=settings.openai_api_key,
                timeout=30.0,
                max_retries=3,
            ),
            model=settings.openai_model,
            owns_client=True,
        )

    from google import genai
    from google.genai import types

    return AIClientHandle(
        provider="gemini",
        client=genai.Client(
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
        ),
        model=settings.gemini_model,
        owns_client=True,
    )


def generate_structured(
    handle: AIClientHandle,
    *,
    instructions: str,
    contents: str,
    output_model: type[StructuredModel],
) -> StructuredModel:
    """Gọi provider và trả về Pydantic model đã validate."""

    if handle.provider == "openai":
        response = handle.client.responses.parse(
            model=handle.model,
            instructions=instructions,
            input=contents,
            text_format=output_model,
        )
        parsed = getattr(response, "output_parsed", None)
        if parsed is None:
            raise RuntimeError("OpenAI không trả về Structured Output")
        if isinstance(parsed, output_model):
            return parsed
        return output_model.model_validate(parsed)

    response = handle.client.models.generate_content(
        model=handle.model,
        contents=contents,
        config={
            "system_instruction": instructions,
            "temperature": 0.0,
            "response_mime_type": "application/json",
            "response_json_schema": output_model.model_json_schema(),
        },
    )
    output_text = getattr(response, "text", None)
    if not output_text:
        raise RuntimeError("Gemini không trả về Structured Output")
    return output_model.model_validate_json(output_text)


def close_ai_client(handle: AIClientHandle) -> None:
    if handle.owns_client:
        handle.client.close()
