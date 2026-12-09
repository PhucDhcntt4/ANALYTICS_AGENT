import pytest

from src.prompt_loader import load_prompt, render_prompt


def test_load_answerer_prompt() -> None:
    prompt = load_prompt("answerer.txt")

    assert "Analytics Answerer" in prompt
    assert "không tự tính nhẩm" in prompt


def test_render_planner_prompt() -> None:
    prompt = render_prompt(
        "planner.txt",
    )

    assert "UnifiedQueryPlan" in prompt


def test_missing_template_variable_is_rejected() -> None:
    assert render_prompt("planner.txt")


def test_prompt_path_traversal_is_rejected() -> None:
    with pytest.raises(ValueError, match="không hợp lệ"):
        load_prompt("../secret.txt")

