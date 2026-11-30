import pytest

from src.prompt_loader import load_prompt, render_prompt


def test_load_answerer_prompt() -> None:
    prompt = load_prompt("result_answerer.txt")

    assert "Data Analyst" in prompt
    assert "Không tự tạo thêm số liệu" in prompt


def test_render_planner_prompt() -> None:
    prompt = render_prompt(
        "sql_planner.txt",
        vietnam_date="2026-11-03",
        metadata_json='{"tables": ["orders"]}',
    )

    assert "2026-11-03" in prompt
    assert '"orders"' in prompt
    assert "$vietnam_date" not in prompt
    assert "$metadata_json" not in prompt


def test_missing_template_variable_is_rejected() -> None:
    with pytest.raises(KeyError):
        render_prompt(
            "sql_planner.txt",
            vietnam_date="2026-11-03",
        )


def test_prompt_path_traversal_is_rejected() -> None:
    with pytest.raises(ValueError, match="không hợp lệ"):
        load_prompt("../secret.txt")

