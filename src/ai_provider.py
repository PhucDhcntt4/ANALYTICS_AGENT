"""Abstraction cho Gemini và OpenAI Structured Outputs."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
import logging
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

from .config import Settings


log = logging.getLogger(__name__)

ProviderName = Literal["gemini", "openai"]
StructuredModel = TypeVar("StructuredModel", bound=BaseModel)


@dataclass
class AIClientHandle:
    provider: ProviderName
    client: Any
    model: str
    owns_client: bool
    shared: bool = False


def validate_provider_credentials(settings: Settings) -> None:
    """Kiểm tra API key của provider đang được chọn."""

    if settings.ai_provider == "gemini" and not settings.gemini_api_key:
        raise RuntimeError("Thiếu GEMINI_API_KEY trong file .env")

    if settings.ai_provider == "openai" and not settings.openai_api_key:
        raise RuntimeError("Thiếu OPENAI_API_KEY trong file .env")


def _create_single_client(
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


def _generate_once(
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


class AIServiceUnavailable(RuntimeError):
    """Transport availability exhausted, not an SQL or schema error."""


_TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}


def _transient(exc: Exception) -> bool:
    # SDKs expose either status_code (OpenAI) or code (google.genai).
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    try:
        if int(status) in _TRANSIENT_STATUS:
            return True
    except (ValueError, TypeError):
        pass
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    # Restrict SDK class-name matches to actual SDK modules.
    module = type(exc).__module__
    return module.startswith(("openai.", "httpx.", "google.genai.")) and type(exc).__name__ in {
        "APITimeoutError", "APIConnectionError", "ConnectError", "ReadTimeout", "ConnectTimeout", "PoolTimeout"
    }


def _provider_specs(settings):
    primary = (settings.ai_provider, settings.gemini_model if settings.ai_provider == "gemini" else settings.openai_model)
    specs = [primary]
    for entry in settings.ai_fallback_models:
        provider, sep, model = entry.partition(":")
        provider, model = provider.strip().lower(), model.strip()
        if not sep or provider not in {"gemini", "openai"} or not model:
            raise ValueError("AI_FALLBACK_MODELS must contain provider:model entries")
        if (provider, model) not in specs:
            specs.append((provider, model))
    if len(specs) > 4:
        raise ValueError("At most three fallback models are allowed")
    for provider, model in specs:
        if not (settings.gemini_api_key if provider == "gemini" else settings.openai_api_key):
            raise RuntimeError(f"Missing API key for configured provider {provider}")
    return specs


class ProviderSession:
    """One bounded chain per request; retain successful provider for later stages."""
    def __init__(self, settings):
        self.settings = settings
        self.specs = _provider_specs(settings)
        self.index = 0
        self.handles = {}
        self.calls = 0
        self.failovers = []
        self.repair_switches = []

    def handle(self):
        provider, model = self.specs[self.index]
        if self.index not in self.handles:
            configured = replace(self.settings, ai_provider=provider,
                                 **({"gemini_model": model} if provider == "gemini" else {"openai_model": model}))
            h = _create_single_client(configured)
            h.shared = True
            self.handles[self.index] = h
        return self.handles[self.index]

    def generate(self, **kwargs):
        while True:
            h = self.handle()
            self.calls += 1
            try:
                return _generate_once(h, **kwargs)
            except Exception as exc:
                if not _transient(exc):
                    raise  # 400 schema, 401, 403 and validation errors are NOT failover triggers.
                if self.index + 1 >= len(self.specs):
                    raise AIServiceUnavailable(f"AI provider unavailable after SDK retries: {h.provider}/{h.model}") from exc
                self.index += 1
                target = self.specs[self.index]
                self.failovers.append({"from": f"{h.provider}:{h.model}", "to": ":".join(target)})
                log.warning("AI model fallback: %s/%s -> %s/%s", h.provider, h.model, *target)

    def advance_for_repair(self, reason: str) -> bool:
        """Move to an explicitly configured fallback after repeated bad SQL.

        This is deliberately separate from transport failover: a SQL mistake
        must never silently switch providers unless the repair controller has
        detected a repeated candidate/error within the same request.
        """
        if self.index + 1 >= len(self.specs):
            return False
        previous = self.specs[self.index]
        self.index += 1
        target = self.specs[self.index]
        event = {
            "from": ":".join(previous),
            "to": ":".join(target),
            "reason": reason[:240],
        }
        self.repair_switches.append(event)
        log.warning(
            "AI repair model switch: %s -> %s (%s)",
            event["from"],
            event["to"],
            event["reason"],
        )
        return True

    def close(self):
        for h in self.handles.values():
            try:
                if h.owns_client:
                    h.client.close()
            except Exception:
                log.warning("AI client close failed for %s", h.provider)

    def telemetry(self):
        return {"provider_chain": [f"{p}:{m}" for p,m in self.specs],
                "model_calls": self.calls, "failovers": self.failovers.copy(),
                "repair_switches": self.repair_switches.copy(),
                "active_model": ":".join(self.specs[self.index])}


_SESSION: ContextVar[ProviderSession | None] = ContextVar("ai_provider_session", default=None)


@contextmanager
def provider_session(settings: Settings):
    session = ProviderSession(settings)
    token = _SESSION.set(session)
    try:
        yield session
    finally:
        _SESSION.reset(token)
        session.close()


def create_ai_client(settings: Settings, *, injected_client: Any | None = None) -> AIClientHandle:
    session = _SESSION.get()
    if session is not None and injected_client is None:
        return session.handle()
    return _create_single_client(settings, injected_client=injected_client)


def generate_structured(handle: AIClientHandle, *, instructions: str, contents: str,
                        output_model: type[StructuredModel]) -> StructuredModel:
    kwargs = dict(instructions=instructions, contents=contents, output_model=output_model)
    session = _SESSION.get()
    if session is not None and handle.shared:
        return session.generate(**kwargs)
    return _generate_once(handle, **kwargs)


def close_ai_client(handle: AIClientHandle) -> None:
    if handle.owns_client and not handle.shared:
        handle.client.close()
