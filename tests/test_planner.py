import json
from types import SimpleNamespace

import pytest

import src.planner as planner_module
from src.planner import (
    SQLPlan,
    _needs_year_clarification,
    _sql_repair_guidance,
    _validate_calendar_bucket_types,
    _validate_explicit_month_coverage,
    _validate_khong_phan_tich_direction,
    _validate_plan_consistency,
    _validate_rfm_sql_policy,
    _recognized_report_context,
    _validate_question_scoped_filters,
    build_dimension_values,
    load_dimension_value_cache,
    plan_sql,
)


class FakeModels:
    def __init__(self, output: dict, *, empty: bool = False) -> None:
        self.output = output
        self.empty = empty
        self.request: dict | None = None

    def generate_content(self, **kwargs):
        self.request = kwargs
        return SimpleNamespace(
            text=(
                None
                if self.empty
                else json.dumps(self.output, ensure_ascii=False)
            ),
        )


class FakeGeminiClient:
    def __init__(self, output: dict, *, empty: bool = False) -> None:
        self.models = FakeModels(output, empty=empty)


class SequenceModels:
    def __init__(self, outputs: list[dict]) -> None:
        self.outputs = outputs
        self.requests: list[dict] = []

    def generate_content(self, **kwargs):
        self.requests.append(kwargs)
        output = self.outputs[len(self.requests) - 1]
        return SimpleNamespace(
            text=json.dumps(output, ensure_ascii=False),
        )


class SequenceGeminiClient:
    def __init__(self, outputs: list[dict]) -> None:
        self.models = SequenceModels(outputs)


@pytest.fixture(autouse=True)
def fake_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        planner_module,
        "build_planner_metadata",
        lambda: {
            "tables": {"orders": {"columns": ["amount_total", "state"]}},
            "relationships": [],
            "business_metrics": {"valid_order_states": ["paid"]},
        },
    )
    monkeypatch.setattr(
        planner_module,
        "check_bigquery_sql",
        lambda sql: (sql, ["orders"], "test-hash"),
    )


def test_gemini_returns_structured_sql_plan() -> None:
    client = FakeGeminiClient(
        {
            "status": "sql",
            "sql": "SELECT COUNT(o.id) FROM analytics.orders AS o WHERE o.state = :state",
            "parameters": [
                {"name": "state", "value": "paid", "data_type": "string"}
            ],
            "clarification": "",
            "explanation": "Đếm đơn paid.",
        }
    )

    plan = plan_sql("Có bao nhiêu đơn paid?", ai_client=client)

    assert plan.status == "sql"
    assert plan.parameters[0].value == "paid"
    request = client.models.request
    assert request is not None
    assert request["config"]["response_mime_type"] == "application/json"
    assert request["config"]["response_json_schema"]["title"] == "SQLPlan"
    instructions = request["config"]["system_instruction"]
    assert "order_items.id = customers.id" in instructions
    assert "order_items.line_id" in instructions
    assert "loai_don = 'Bán'" in instructions
    assert "Facebook/Online -> order_source = 'sale'" in instructions
    assert "POS/cửa hàng trực tiếp/Offline -> order_source = 'pos'" in instructions
    assert "kenh = 'Ecom'" in instructions
    assert "view tạm logic bằng CTE" in instructions
    assert "Không dùng CREATE VIEW" in instructions
    assert "phải dùng IN hoặc các điều kiện OR" in instructions
    assert "'SHOPEE (SÀN)','SHOPEE ZUCIA (SÀN)'" in instructions
    assert "BÁO CÁO KHÁCH HÀNG SÀN TMĐT THEO THÁNG" in instructions
    assert "returning_with_phone_latest_offline" in instructions
    assert "không trả clarify" in instructions
    assert "Khách hàng mới không được xác định bằng customers.ngay_tao_khach" in instructions
    assert "ROW_NUMBER() OVER (PARTITION BY customer_id" in instructions
    assert "không lọc ngay_gio_don theo kỳ báo cáo trước" in instructions
    assert "METADATA giải thích ý nghĩa schema" in instructions
    assert "không được lọc la_qua_tang/la_dich_vu" in instructions
    assert "DATE_TRUNC(DATE(ngay_gio_don" in instructions
    assert "Không trả TIMESTAMP_TRUNC" in instructions
    assert 'Cụm "từ ngày X"' in instructions
    assert "không được tự giới hạn đến cuối tháng" in instructions
    assert "LỊCH SỬ MUA SẢN PHẨM" in instructions
    assert "MAX(IF(điều_kiện_mua" in instructions
    assert "LEFT JOIN CTE đó" in instructions
    assert "Không tự loại customers.khong_phan_tich" in instructions
    assert "res_partner" not in instructions
    assert "Bán hàng" not in instructions
    assert "retail_analytics" not in instructions
    assert "read_parquet" not in instructions
    assert "PRAGMA" not in instructions


def test_planner_retries_when_parameters_are_not_used_in_sql() -> None:
    invalid = {
        "status": "sql",
        "sql": "SELECT COUNT(*) FROM analytics.orders WHERE order_year = 2026",
        "parameters": [
            {"name": "start_date", "value": "2026-01-01", "data_type": "date"}
        ],
        "clarification": "",
        "explanation": "Kế hoạch lỗi có parameter thừa.",
    }
    valid = {
        "status": "sql",
        "sql": "SELECT COUNT(*) FROM analytics.orders WHERE date_order >= $$start_date",
        "parameters": [
            {"name": "start_date", "value": "2026-01-01", "data_type": "date"}
        ],
        "clarification": "",
        "explanation": "Kế hoạch đã sửa.",
    }
    client = SequenceGeminiClient([invalid, valid])

    plan = plan_sql("Có bao nhiêu đơn từ đầu năm 2026?", ai_client=client)

    assert plan.sql == valid["sql"]
    assert len(client.models.requests) == 2
    assert "parameter thừa" in client.models.requests[1]["contents"]


def test_planner_retries_when_sql_guard_rejects_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"count": 0}

    def guard(sql: str):
        calls["count"] += 1
        if calls["count"] == 1:
            raise ValueError("CREATE VIEW không được phép")
        return sql, ["order_items"], "hash"

    monkeypatch.setattr(planner_module, "check_bigquery_sql", guard)
    invalid = {
        "status": "sql",
        "sql": "CREATE VIEW x AS SELECT 1",
        "parameters": [],
        "clarification": "",
        "explanation": "Kế hoạch không an toàn.",
    }
    valid = {
        "status": "sql",
        "sql": "SELECT COUNT(*) FROM analytics.order_items",
        "parameters": [],
        "clarification": "",
        "explanation": "Kế hoạch chỉ đọc.",
    }
    client = SequenceGeminiClient([invalid, valid])

    plan = plan_sql("Phân tích dữ liệu phức tạp", ai_client=client)

    assert plan.sql == valid["sql"]
    assert len(client.models.requests) == 2
    assert "CREATE VIEW không được phép" in client.models.requests[1]["contents"]


def test_planner_can_repair_correlated_subquery_on_third_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"count": 0}

    def guard(sql: str):
        calls["count"] += 1
        if calls["count"] <= 2:
            raise ValueError(
                "Không cho phép correlated subquery tham chiếu alias "
                "bên ngoài (c.id)"
            )
        return sql, ["customers", "order_items"], "hash"

    monkeypatch.setattr(planner_module, "check_bigquery_sql", guard)
    invalid = {
        "status": "sql",
        "sql": (
            "SELECT c.id FROM analytics.customers AS c "
            "WHERE EXISTS (SELECT 1 FROM analytics.order_items AS oi "
            "WHERE oi.id = c.id)"
        ),
        "parameters": [],
        "clarification": "",
        "explanation": "Kế hoạch có correlated subquery.",
    }
    valid = {
        "status": "sql",
        "sql": (
            "WITH customer_flags AS ("
            "SELECT oi.id AS customer_id "
            "FROM analytics.order_items AS oi GROUP BY oi.id) "
            "SELECT c.id FROM analytics.customers AS c "
            "JOIN customer_flags AS f ON f.customer_id = c.id"
        ),
        "parameters": [],
        "clarification": "",
        "explanation": "Kế hoạch đã chuyển sang CTE và JOIN.",
    }
    client = SequenceGeminiClient([invalid, invalid, valid])

    plan = plan_sql(
        "Lọc khách hàng theo lịch sử mua hàng",
        ai_client=client,
    )

    assert plan.sql == valid["sql"]
    assert len(client.models.requests) == 3
    assert "GROUP BY oi.id" in client.models.requests[1]["contents"]
    assert "JOIN customer_order_flags" in client.models.requests[2]["contents"]


def test_correlated_subquery_repair_guidance_is_specific() -> None:
    guidance = _sql_repair_guidance(
        ValueError("correlated subquery tham chiếu c.id")
    )

    assert "LOGICAL_OR" in guidance
    assert "COUNT(DISTINCT oi.ma_don)" in guidance
    assert "flags.customer_id = c.id" in guidance


def test_dimension_values_are_loaded_from_approved_columns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        planner_module,
        "catalog",
        lambda: {
            "tables": {
                "stores": {"distinct_allowed": ["store_name"]},
                "orders": {"distinct_allowed": ["state"]},
            }
        },
    )
    monkeypatch.setattr(
        planner_module,
        "get_distinct_values",
        lambda table, column, limit: {
            "values": ["Cửa hàng A"] if table == "stores" else ["paid"],
            "truncated": False,
        },
    )

    result = build_dimension_values()

    assert result["stores.store_name"]["values"] == ["Cửa hàng A"]
    assert result["orders.state"]["values"] == ["paid"]


def test_dimension_value_cache_merges_runtime_values(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    semantic_path = tmp_path / "catalog.yaml"
    cache_path = tmp_path / "dimension_values.json"
    cache_path.write_text(
        json.dumps(
            {
                "dimension_values": {
                    "customers.gioi_tinh": {
                        "values": ["nam", "nu"],
                        "truncated": False,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        planner_module,
        "load_settings",
        lambda: SimpleNamespace(semantic_path=semantic_path),
    )

    values = load_dimension_value_cache()

    assert values["customers.gioi_tinh"]["values"] == ["nam", "nu"]
    assert values["order_items.order_source"]["values"] == [
        "pos",
        "sale",
    ]


def test_gemini_can_request_clarification() -> None:
    client = FakeGeminiClient(
        {
            "status": "clarify",
            "sql": "",
            "parameters": [],
            "clarification": "Bạn muốn phân tích chỉ số nào?",
            "explanation": "Câu hỏi chưa xác định chỉ số.",
        }
    )

    plan = plan_sql("Phân tích dữ liệu giúp tôi", ai_client=client)

    assert plan.status == "clarify"
    assert "chỉ số nào" in plan.clarification
    assert client.models.request is not None


def test_planner_receives_conversation_history() -> None:
    client = FakeGeminiClient(
        {
            "status": "clarify",
            "sql": "",
            "parameters": [],
            "clarification": (
                "Bạn muốn xem POS của cửa hàng nào?"
            ),
            "explanation": (
                "Câu hỏi tiếp nối nhưng thiếu cửa hàng."
            ),
        }
    )
    history = [
        {
            "role": "user",
            "content": "Doanh thu từng cửa hàng năm 2025",
            "status": None,
        },
        {
            "role": "assistant",
            "content": "Kho Vạn Hạnh có doanh thu cao nhất.",
            "status": "ok",
        },
    ]

    plan_sql(
        "Chỉ lấy POS thôi",
        conversation_history=history,
        ai_client=client,
    )

    request = client.models.request
    assert request is not None
    payload = json.loads(request["contents"])
    assert payload["current_question"] == "Chỉ lấy POS thôi"
    assert payload["conversation_history"] == [
        {
            "role": "user",
            "content": "Doanh thu từng cửa hàng năm 2025",
        },
        {
            "role": "assistant",
            "content": "Kho Vạn Hạnh có doanh thu cao nhất.",
            "status": "ok",
        },
    ]


def test_planner_receives_sql_repair_context() -> None:
    client = FakeGeminiClient(
        {
            "status": "clarify",
            "sql": "",
            "parameters": [],
            "clarification": "Cần tạo lại truy vấn.",
            "explanation": "Đã nhận lỗi kiểu dữ liệu.",
        }
    )

    plan_sql(
        "Báo cáo doanh thu tháng 10/2026",
        correction_context=(
            "SQL cũ so sánh DATE với TIMESTAMP."
        ),
        ai_client=client,
    )

    request = client.models.request
    assert request is not None
    payload = json.loads(request["contents"])
    assert (
        payload["sql_repair_context"]
        == "SQL cũ so sánh DATE với TIMESTAMP."
    )


def test_monthly_ecommerce_report_is_recognized() -> None:
    context = _recognized_report_context(
        "Lập báo cáo khách sàn TMĐT theo từng tháng năm 2026"
    )

    assert context is not None
    assert context["authoritative"] is True
    assert context["name"] == "monthly_ecommerce_customer_report"
    assert "period_month" in context["required_output_aliases"]
    assert "returning_with_phone" in context["required_output_aliases"]
    assert "new_customers" in context["required_output_aliases"]
    assert "returning_customers" in context["required_output_aliases"]
    assert "returning_with_phone_latest_s2d" in context["required_output_aliases"]
    assert "returning_with_phone_latest_tttm" in context["required_output_aliases"]


def test_implicit_exclusion_filter_is_rejected() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": (
                "SELECT COUNT(DISTINCT oi.id) FROM data_analytics.order_items oi "
                "JOIN data_analytics.customers c ON c.id = oi.id "
                "WHERE COALESCE(c.khong_phan_tich, FALSE) = FALSE"
            ),
            "parameters": [],
            "clarification": "",
            "explanation": "Đếm khách hàng.",
        }
    )

    with pytest.raises(ValueError, match="tự thêm"):
        _validate_question_scoped_filters(
            "Có bao nhiêu khách hàng?",
            plan,
        )


def test_explicit_exclusion_filter_is_allowed() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": (
                "SELECT COUNT(DISTINCT oi.id) FROM data_analytics.order_items oi "
                "JOIN data_analytics.customers c ON c.id = oi.id "
                "WHERE COALESCE(c.khong_phan_tich, FALSE) = FALSE "
                "AND NOT COALESCE(oi.la_qua_tang, FALSE)"
            ),
            "parameters": [],
            "clarification": "",
            "explanation": "Đếm khách theo điều kiện.",
        }
    )

    _validate_question_scoped_filters(
        "Loại khách không phân tích và loại quà tặng.",
        plan,
    )


def test_khong_phan_tich_exclusion_requires_false_with_null_fallback() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": (
                "SELECT SUM(oi.thanh_tien) FROM data_analytics.order_items oi "
                "JOIN data_analytics.customers c ON c.id = oi.id "
                "WHERE COALESCE(c.khong_phan_tich, FALSE) = FALSE"
            ),
            "parameters": [],
            "clarification": "",
            "explanation": "Loại nhóm khách không phân tích.",
        }
    )

    _validate_khong_phan_tich_direction(
        "Tính doanh thu và loại khách không phân tích.",
        plan,
    )


def test_khong_phan_tich_exclusion_rejects_true_direction() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": (
                "SELECT SUM(oi.thanh_tien) FROM data_analytics.order_items oi "
                "JOIN data_analytics.customers c ON c.id = oi.id "
                "WHERE COALESCE(c.khong_phan_tich, FALSE) = TRUE"
            ),
            "parameters": [],
            "clarification": "",
            "explanation": "SQL sai chiều để kiểm thử.",
        }
    )

    with pytest.raises(ValueError, match="Sai chiều cờ"):
        _validate_khong_phan_tich_direction(
            "Tính doanh thu, loại trừ khách không phân tích.",
            plan,
        )


def test_khong_phan_tich_exclusion_understands_unaccented_question() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": (
                "SELECT COUNT(*) FROM data_analytics.customers c "
                "WHERE COALESCE(c.khong_phan_tich, FALSE) = TRUE"
            ),
            "parameters": [],
            "clarification": "",
            "explanation": "SQL sai chiều để kiểm thử câu không dấu.",
        }
    )

    with pytest.raises(ValueError, match="Sai chiều cờ"):
        _validate_khong_phan_tich_direction(
            "Tinh doanh thu va loai khach khong phan tich.",
            plan,
        )


def test_khong_phan_tich_exclusion_rejects_mixed_period_directions() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": (
                "WITH y2024 AS (SELECT c.id FROM data_analytics.customers c "
                "WHERE COALESCE(c.khong_phan_tich, FALSE) = FALSE), "
                "y2025 AS (SELECT c.id FROM data_analytics.customers c "
                "WHERE COALESCE(c.khong_phan_tich, FALSE) = TRUE) "
                "SELECT COUNT(*) FROM y2024 JOIN y2025 USING (id)"
            ),
            "parameters": [],
            "clarification": "",
            "explanation": "Hai kỳ đang lọc khác chiều.",
        }
    )

    with pytest.raises(ValueError, match="Sai chiều cờ"):
        _validate_khong_phan_tich_direction(
            "So sánh hai năm và loại khách không phân tích.",
            plan,
        )


def test_khong_phan_tich_explicit_inclusion_requires_true() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": (
                "SELECT COUNT(DISTINCT c.id) FROM data_analytics.customers c "
                "WHERE c.khong_phan_tich IS TRUE"
            ),
            "parameters": [],
            "clarification": "",
            "explanation": "Chỉ lấy nhóm bị loại.",
        }
    )

    _validate_khong_phan_tich_direction(
        "Chỉ lấy nhóm khách không phân tích.",
        plan,
    )


def test_month_without_year_can_use_conversation_history() -> None:
    client = FakeGeminiClient(
        {
            "status": "clarify",
            "sql": "",
            "parameters": [],
            "clarification": "Câu hỏi kiểm thử.",
            "explanation": "Gemini đã được gọi.",
        }
    )

    plan_sql(
        "Doanh thu tháng 10 là bao nhiêu?",
        conversation_history=[
            {
                "role": "user",
                "content": "Phân tích dữ liệu năm 2025",
                "status": None,
            }
        ],
        ai_client=client,
    )

    assert client.models.request is not None


def test_missing_year_is_clarified_before_gemini() -> None:
    client = FakeGeminiClient({})

    plan = plan_sql(
        "Doanh thu tháng 10 là bao nhiêu?",
        ai_client=client,
    )

    assert plan.status == "clarify"
    assert plan.sql == ""
    assert plan.parameters == []
    assert "năm nào" in plan.clarification
    assert client.models.request is None


@pytest.mark.parametrize(
    "question",
    [
        "Doanh thu tháng 10/2026 là bao nhiêu?",
        "Doanh thu tháng 10 năm 2026 là bao nhiêu?",
        "Doanh thu tháng 10 năm nay là bao nhiêu?",
        "Doanh thu tháng 10 năm ngoái là bao nhiêu?",
    ],
)
def test_explicit_or_relative_year_does_not_require_clarification(
    question: str,
) -> None:
    assert not _needs_year_clarification(question)


def test_duplicate_parameter_names_are_rejected() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": "SELECT id FROM analytics.orders WHERE state = :state",
            "parameters": [
                {"name": "state", "value": "paid", "data_type": "string"},
                {"name": "state", "value": "paid", "data_type": "string"},
            ],
            "clarification": "",
            "explanation": "Test",
        }
    )

    with pytest.raises(ValueError, match="trùng"):
        _validate_plan_consistency(plan)


def test_invalid_question_is_rejected_before_api_call() -> None:
    client = FakeGeminiClient({})

    with pytest.raises(ValueError, match="3 đến 2000"):
        plan_sql("x", ai_client=client)


def test_incomplete_gemini_response_is_rejected() -> None:
    client = FakeGeminiClient({}, empty=True)

    with pytest.raises(RuntimeError, match="không trả về"):
        plan_sql("Có bao nhiêu đơn hàng?", ai_client=client)


def _comparison_plan(previous_start: str, current_start: str) -> SQLPlan:
    return SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": "SELECT SUM(amount_total) FROM analytics.orders",
            "parameters": [
                {
                    "name": "previous_start",
                    "value": previous_start,
                    "data_type": "datetime",
                },
                {
                    "name": "current_start",
                    "value": current_start,
                    "data_type": "datetime",
                },
            ],
            "clarification": "",
            "explanation": "So sánh doanh thu hai tháng.",
        }
    )


def test_explicit_comparison_months_are_accepted_when_both_are_covered() -> None:
    plan = _comparison_plan(
        "2026-09-01T00:00:00+07:00",
        "2026-10-01T00:00:00+07:00",
    )

    _validate_explicit_month_coverage(
        "So sánh doanh thu tháng 9 với tháng 10 năm 2026",
        plan,
    )


def test_explicit_comparison_months_reject_an_invented_adjacent_month() -> None:
    plan = _comparison_plan(
        "2026-08-01T00:00:00+07:00",
        "2026-09-01T00:00:00+07:00",
    )

    with pytest.raises(ValueError, match="tháng 10/2026"):
        _validate_explicit_month_coverage(
            "So sánh doanh thu tháng 9 với tháng 10 năm 2026",
            plan,
        )


def test_single_explicit_month_does_not_trigger_comparison_check() -> None:
    plan = _comparison_plan(
        "2026-09-01T00:00:00+07:00",
        "2026-10-01T00:00:00+07:00",
    )

    _validate_explicit_month_coverage("Doanh thu tháng 10/2026", plan)


def test_calendar_timestamp_bucket_is_rejected() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": """
                SELECT
                    TIMESTAMP_TRUNC(
                        oi.ngay_gio_don,
                        MONTH,
                        'Asia/Ho_Chi_Minh'
                    ) AS period_month,
                    COUNT(*) AS row_count
                FROM analytics.order_items AS oi
                GROUP BY period_month
            """,
            "parameters": [],
            "clarification": "",
            "explanation": "Nhóm theo tháng.",
        }
    )

    with pytest.raises(ValueError, match="DATE_TRUNC"):
        _validate_calendar_bucket_types(plan)


def test_calendar_date_bucket_is_accepted() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": """
                SELECT
                    DATE_TRUNC(
                        DATE(oi.ngay_gio_don, 'Asia/Ho_Chi_Minh'),
                        MONTH
                    ) AS period_month,
                    COUNT(*) AS row_count
                FROM analytics.order_items AS oi
                GROUP BY period_month
            """,
            "parameters": [],
            "clarification": "",
            "explanation": "Nhóm theo tháng.",
        }
    )

    _validate_calendar_bucket_types(plan)


def _rfm_policy() -> dict:
    return {
        "suggested_scoring": {
            "tie_strategy": "cume_dist",
            "require_transaction_in_period": True,
            "recency_direction": "lower_is_better",
            "frequency_direction": "higher_is_better",
            "monetary_direction": "higher_is_better",
        }
    }


def test_rfm_scoring_rejects_ntile_and_reversed_scores() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": """
                WITH raw_rfm AS (
                    SELECT
                        oi.id AS customer_id,
                        DATE_DIFF(
                            @as_of_date,
                            DATE(MAX(IF(
                                oi.ngay_gio_don < @end_date,
                                oi.ngay_gio_don,
                                NULL
                            )), 'Asia/Ho_Chi_Minh'),
                            DAY
                        ) AS recency_days,
                        COUNT(DISTINCT IF(
                            oi.ngay_gio_don >= @start_date
                            AND oi.ngay_gio_don < @end_date,
                            oi.ma_don,
                            NULL
                        )) AS frequency,
                        SUM(IF(
                            oi.ngay_gio_don >= @start_date
                            AND oi.ngay_gio_don < @end_date,
                            oi.thanh_tien,
                            0
                        )) AS monetary
                    FROM data_analytics.order_items AS oi
                    GROUP BY oi.id
                )
                SELECT
                    customer_id,
                    NTILE(5) OVER (ORDER BY recency_days ASC) AS r_score,
                    NTILE(5) OVER (ORDER BY frequency DESC) AS f_score,
                    NTILE(5) OVER (ORDER BY monetary DESC) AS m_score
                FROM raw_rfm
            """,
            "parameters": [
                {"name": "start_date", "value": "2025-01-01T00:00:00+07:00", "data_type": "timestamp"},
                {"name": "end_date", "value": "2026-01-01T00:00:00+07:00", "data_type": "timestamp"},
                {"name": "as_of_date", "value": "2025-12-31", "data_type": "date"},
            ],
            "clarification": "",
            "explanation": "Chấm điểm RFM.",
        }
    )

    with pytest.raises(ValueError, match="CUME_DIST"):
        _validate_rfm_sql_policy(
            "Tự đề xuất và chấm điểm RFM năm 2025",
            plan,
            _rfm_policy(),
        )


def test_rfm_scoring_accepts_catalog_driven_cume_dist() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": """
                WITH eligible_sales AS (
                    SELECT oi.id, oi.ma_don, oi.ngay_gio_don, oi.thanh_tien
                    FROM data_analytics.order_items AS oi
                    WHERE oi.loai_don = 'Bán'
                      AND oi.ngay_gio_don >= @start_date
                      AND oi.ngay_gio_don < @end_date
                ), raw_rfm AS (
                    SELECT
                        id AS customer_id,
                        DATE_DIFF(
                            @as_of_date,
                            DATE(MAX(ngay_gio_don), 'Asia/Ho_Chi_Minh'),
                            DAY
                        ) AS recency_days,
                        COUNT(DISTINCT ma_don) AS frequency,
                        SUM(thanh_tien) AS monetary
                    FROM eligible_sales
                    GROUP BY id
                )
                SELECT
                    customer_id,
                    CAST(CEIL(5 * CUME_DIST() OVER (
                        ORDER BY recency_days DESC
                    )) AS INT64) AS r_score,
                    CAST(CEIL(5 * CUME_DIST() OVER (
                        ORDER BY frequency ASC
                    )) AS INT64) AS f_score,
                    CAST(CEIL(5 * CUME_DIST() OVER (
                        ORDER BY monetary ASC
                    )) AS INT64) AS m_score
                FROM raw_rfm
            """,
            "parameters": [
                {"name": "start_date", "value": "2025-01-01T00:00:00+07:00", "data_type": "timestamp"},
                {"name": "end_date", "value": "2026-01-01T00:00:00+07:00", "data_type": "timestamp"},
                {"name": "as_of_date", "value": "2025-12-31", "data_type": "date"},
            ],
            "clarification": "",
            "explanation": "Chấm điểm RFM theo chính sách catalog.",
        }
    )

    _validate_rfm_sql_policy(
        "Tự đề xuất và chấm điểm RFM năm 2025",
        plan,
        _rfm_policy(),
    )


def test_rfm_scoring_rejects_double_inverted_recency() -> None:
    plan = SQLPlan.model_validate(
        {
            "status": "sql",
            "sql": """
                WITH raw_rfm AS (
                    SELECT
                        oi.id AS customer_id,
                        DATE_DIFF(
                            @as_of_date,
                            DATE(MAX(oi.ngay_gio_don), 'Asia/Ho_Chi_Minh'),
                            DAY
                        ) AS recency_days,
                        COUNT(DISTINCT oi.ma_don) AS frequency,
                        SUM(oi.thanh_tien) AS monetary
                    FROM data_analytics.order_items AS oi
                    WHERE oi.loai_don = 'Bán'
                      AND oi.ngay_gio_don >= @start_date
                      AND oi.ngay_gio_don < @end_date
                    GROUP BY oi.id
                )
                SELECT
                    customer_id,
                    6 - CEIL(5 * CUME_DIST() OVER (
                        ORDER BY recency_days DESC
                    )) AS r_score,
                    CEIL(5 * CUME_DIST() OVER (
                        ORDER BY frequency ASC
                    )) AS f_score,
                    CEIL(5 * CUME_DIST() OVER (
                        ORDER BY monetary ASC
                    )) AS m_score
                FROM raw_rfm
            """,
            "parameters": [
                {"name": "start_date", "value": "2025-01-01T00:00:00+07:00", "data_type": "timestamp"},
                {"name": "end_date", "value": "2026-01-01T00:00:00+07:00", "data_type": "timestamp"},
                {"name": "as_of_date", "value": "2025-12-31", "data_type": "date"},
            ],
            "clarification": "",
            "explanation": "R đang bị đảo hai lần.",
        }
    )

    with pytest.raises(ValueError, match="phép đảo"):
        _validate_rfm_sql_policy(
            "Tự đề xuất và chấm điểm RFM năm 2025",
            plan,
            _rfm_policy(),
        )

