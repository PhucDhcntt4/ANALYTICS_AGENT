from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from src.ai_provider import AIClientHandle, generate_structured
from src.config import load_settings


class DemoOutput(BaseModel):
    value: int


class FakeOpenAIResponses:
    def __init__(self) -> None:
        self.request = None

    def parse(self, **kwargs):
        self.request = kwargs
        return SimpleNamespace(
            output_parsed=DemoOutput(value=42),
        )


def test_openai_provider_returns_structured_model() -> None:
    responses = FakeOpenAIResponses()
    handle = AIClientHandle(
        provider="openai",
        client=SimpleNamespace(responses=responses),
        model="gpt-4.1-mini",
        owns_client=False,
    )

    result = generate_structured(
        handle,
        instructions="Return structured data.",
        contents="Question",
        output_model=DemoOutput,
    )

    assert result == DemoOutput(value=42)
    assert responses.request["model"] == "gpt-4.1-mini"
    assert responses.request["text_format"] is DemoOutput


def test_rejects_unknown_ai_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_PROVIDER", "unknown")

    with pytest.raises(ValueError, match="AI_PROVIDER"):
        load_settings()
