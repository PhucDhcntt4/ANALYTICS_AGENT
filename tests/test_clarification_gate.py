from __future__ import annotations

from src.pipeline_v2.clarification_gate import detect_material_ambiguity


def test_multi_period_unscoped_threshold_and_latest_event_require_clarification() -> None:
    decision = detect_material_ambiguity(
        "Tìm khách mua từ ba danh mục trở lên trong năm 2025, "
        "có doanh thu trên 20 triệu, lần mua gần nhất thuộc Online "
        "nhưng chưa từng mua E-commerce trong năm 2026."
    )

    assert decision is not None
    assert set(decision.reasons) == {
        "metric_threshold_without_time_scope",
        "latest_event_without_as_of_scope",
    }
    assert "doanh thu theo kỳ nào" in decision.question
    assert "lần mua gần nhất" in decision.question


def test_explicit_metric_and_latest_event_scopes_do_not_require_clarification() -> None:
    decision = detect_material_ambiguity(
        "Tìm khách mua từ ba danh mục trở lên trong năm 2025, "
        "có doanh thu năm 2025 trên 20 triệu, lần mua gần nhất trong toàn bộ "
        "lịch sử thuộc Online nhưng chưa từng mua E-commerce trong năm 2026."
    )

    assert decision is None


def test_single_period_request_is_left_to_normal_planning() -> None:
    assert (
        detect_material_ambiguity(
            "Tìm khách có doanh thu trên 20 triệu trong năm 2025."
        )
        is None
    )


def test_clarification_followup_is_not_blocked_again() -> None:
    decision = detect_material_ambiguity(
        "Doanh thu tính trong năm 2025 và lần gần nhất tính toàn bộ lịch sử.",
        history=[
            {
                "role": "assistant",
                "status": "clarify",
                "content": "Bạn muốn dùng phạm vi nào?",
            }
        ],
    )

    assert decision is None
