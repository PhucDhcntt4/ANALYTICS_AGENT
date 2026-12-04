"""Gemini planner: câu hỏi tự nhiên -> SQL plan có cấu trúc, chưa thực thi."""

from __future__ import annotations

import copy
import json
import re
import unicodedata
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import sqlglot
from sqlglot import exp

from .ai_provider import (
    close_ai_client,
    create_ai_client,
    generate_structured,
)
from .config import load_settings
from .bigquery_runtime import bigquery_dataset_id, check_bigquery_sql
from .prompt_loader import render_prompt
from .semantic import catalog
from .sql_plan import (
    SQLParameter,
    SQLPlan,
    sql_parameter_names as _sql_parameter_names,
    validate_sql_plan_contract,
)
from .tools import (
    get_business_metrics,
    get_distinct_values,
    get_relationships,
)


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


_DEFAULT_DIMENSION_VALUES: dict[str, Any] = {
    "order_items.order_source": {
        "values": ["pos", "sale"],
        "truncated": False,
    },
    "order_items.kenh": {
        "values": [
            "Offline",
            "Online",
            "Ecom",
            "S2D",
            "TTTM",
        ],
        "truncated": False,
    },
    "order_items.loai_don": {
        "values": [
            "Bán",
            "Đổi",
            "Nhận Sửa",
            "Trả sửa",
            "Trả đặt",
            "Nhận Đặt",
            "Trả",
            "Đơn K",
            "Hoàn tiền nhận sửa",
            "Hoàn tiền nhận đặt",
        ],
        "truncated": False,
    },
    "order_items.is_ban_si": {
        "values": [True, False, None],
        "truncated": False,
    },
    "customers.khong_phan_tich": {
        "values": [True, False, None],
        "truncated": False,
    },
}


def load_dimension_value_cache() -> dict[str, Any]:
    """Nạp cache dimension BigQuery; giữ fallback khi chưa refresh."""

    values = copy.deepcopy(_DEFAULT_DIMENSION_VALUES)
    cache_path = load_settings().semantic_path.with_name(
        "dimension_values.json"
    )

    if not cache_path.is_file():
        return values

    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return values

    cached_values = payload.get("dimension_values", {})
    if not isinstance(cached_values, dict):
        return values

    for reference, spec in cached_values.items():
        if (
            isinstance(reference, str)
            and isinstance(spec, dict)
            and isinstance(spec.get("values"), list)
            and isinstance(spec.get("truncated"), bool)
        ):
            values[reference] = spec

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
        "query_policy": semantic_catalog["business"].get(
            "query_policy",
            {},
        ),
        "rfm_policy": semantic_catalog["business"].get(
            "rfm_policy",
            {},
        ),
        "dimension_values": load_dimension_value_cache(),
        "dimension_aliases": semantic_catalog["business"].get(
            "dimension_aliases",
            {},
        ),
    }


def _validate_plan_consistency(plan: SQLPlan) -> None:
    """Kiểm tra quy tắc chéo mà JSON Schema không biểu diễn đầy đủ."""
    validate_sql_plan_contract(plan)


def _validate_readonly_sql_policy(plan: SQLPlan) -> None:
    """Kiểm tra Guard ngay trong vòng retry, trước khi tới executor."""

    if plan.status != "sql":
        return

    try:
        check_bigquery_sql(plan.sql)
    except Exception as exc:
        raise ValueError(f"SQL vi phạm chính sách chỉ đọc: {exc}") from exc


def _rfm_sql_is_scored(question: str, plan: SQLPlan) -> bool:
    """Nhận diện RFM có chấm điểm mà không phụ thuộc một SQL mẫu."""

    if plan.status != "sql":
        return False
    normalized_question = unicodedata.normalize("NFKD", question).casefold()
    normalized_question = "".join(
        char for char in normalized_question if not unicodedata.combining(char)
    )
    sql = plan.sql.casefold()
    asks_for_scoring = (
        "rfm" in normalized_question
        and any(
            phrase in normalized_question
            for phrase in (
                "cham diem",
                "xep hang",
                "phan khuc",
                "tu de xuat",
                "ap dung de xuat",
            )
        )
    )
    emits_scores = all(
        re.search(rf"\b{alias}\b", sql)
        for alias in ("r_score", "f_score", "m_score")
    )
    return asks_for_scoring or emits_scores


def _window_output_alias(window: exp.Window) -> str:
    """Tìm alias bao ngoài của một window expression."""

    node: exp.Expression | None = window
    while node is not None:
        if isinstance(node, exp.Alias):
            return node.alias.lower()
        node = node.parent
    return ""


def _rfm_metric_for_window(window: exp.Window) -> str:
    """Suy ra R/F/M từ alias hoặc cột ORDER BY của window."""

    alias = _window_output_alias(window)
    if alias in {"r_score", "r_raw_score", "recency_score"}:
        return "recency"
    if alias in {"f_score", "f_raw_score", "frequency_score"}:
        return "frequency"
    if alias in {"m_score", "m_raw_score", "monetary_score"}:
        return "monetary"

    order = window.args.get("order")
    if order is None:
        return ""
    names = {
        column.name.casefold()
        for column in order.find_all(exp.Column)
    }
    for metric, candidates in (
        ("recency", {"recency", "recency_days"}),
        ("frequency", {"frequency", "order_count"}),
        ("monetary", {"monetary", "revenue", "sales_amount"}),
    ):
        if names & candidates:
            return metric
    return ""


def _rfm_window_is_inverted(window: exp.Window) -> bool:
    """Phát hiện score bị đảo bởi `constant - window_score`.

    Ví dụ `6 - CEIL(CUME_DIST() OVER (...) * 5)` đảo chiều điểm
    một lần. Việc này phải được tính cùng chiều ORDER BY thay vì
    chỉ kiểm tra riêng window function.
    """

    node: exp.Expression = window
    inverted = False
    while node.parent is not None and not isinstance(node.parent, exp.Alias):
        parent = node.parent
        if isinstance(parent, exp.Sub) and parent.args.get("expression") is node:
            inverted = not inverted
        if isinstance(parent, exp.Neg):
            inverted = not inverted
        node = parent
    return inverted


def _validate_rfm_sql_policy(
    question: str,
    plan: SQLPlan,
    rfm_policy: dict[str, Any] | None = None,
) -> None:
    """Kiểm tra bất biến RFM, không so khớp một câu SQL cứng."""

    if not _rfm_sql_is_scored(question, plan):
        return

    policy = rfm_policy
    if policy is None:
        policy = catalog()["business"].get("rfm_policy", {})
    scoring = policy.get("suggested_scoring", {})

    try:
        tree = sqlglot.parse_one(plan.sql, read="bigquery")
    except sqlglot.errors.ParseError as exc:
        raise ValueError("Không phân tích được SQL RFM") from exc

    windows = [
        window
        for window in tree.find_all(exp.Window)
        if _rfm_metric_for_window(window)
    ]
    if not windows:
        raise ValueError(
            "RFM có chấm điểm nhưng SQL không có window chấm R/F/M"
        )

    tie_strategy = str(scoring.get("tie_strategy", "")).casefold()
    expected_directions = {
        "recency": str(
            scoring.get("recency_direction", "lower_is_better")
        ).casefold(),
        "frequency": str(
            scoring.get("frequency_direction", "higher_is_better")
        ).casefold(),
        "monetary": str(
            scoring.get("monetary_direction", "higher_is_better")
        ).casefold(),
    }
    seen_metrics: set[str] = set()

    for window in windows:
        metric = _rfm_metric_for_window(window)
        seen_metrics.add(metric)
        function_name = (
            window.this.sql_name().upper()
            if isinstance(window.this, exp.Func)
            else type(window.this).__name__.upper()
        )
        if tie_strategy == "cume_dist" and function_name != "CUME_DIST":
            raise ValueError(
                "RFM phải dùng CUME_DIST theo rfm_policy để các giá trị "
                "bằng nhau nhận cùng điểm; không dùng NTILE"
            )

        order = window.args.get("order")
        ordered = list(order.expressions) if order is not None else []
        if not ordered:
            raise ValueError(f"Điểm {metric} thiếu ORDER BY trong window")
        if tie_strategy == "cume_dist" and len(ordered) != 1:
            raise ValueError(
                f"Điểm {metric} không được thêm tie-breaker; "
                "các giá trị bằng nhau phải cùng điểm"
            )

        # CUME_DIST tăng theo thứ tự ORDER BY. Nếu biểu thức ngoài
        # dùng `6 - score` thì chiều điểm bị đảo thêm một lần.
        expected_desc = expected_directions[metric] == "lower_is_better"
        inverted = _rfm_window_is_inverted(window)
        if inverted:
            expected_desc = not expected_desc
        actual_desc = bool(ordered[0].args.get("desc"))
        if actual_desc != expected_desc:
            expected = "DESC" if expected_desc else "ASC"
            inversion_note = (
                " Biểu thức hiện có phép đảo `hằng_số - score`; "
                "hãy bỏ phép đảo hoặc đổi chiều ORDER BY."
                if inverted
                else ""
            )
            raise ValueError(
                f"Sai chiều chấm điểm RFM cho {metric}: "
                f"rfm_policy yêu cầu ORDER BY {expected}."
                f"{inversion_note}"
            )

    missing = {"recency", "frequency", "monetary"} - seen_metrics
    if missing:
        raise ValueError(
            "SQL chưa chấm đủ ba thành phần RFM: "
            f"thiếu {sorted(missing)}"
        )

    aliases = {
        alias.alias.casefold(): alias.this.sql(dialect="bigquery").casefold()
        for alias in tree.find_all(exp.Alias)
        if alias.alias
    }
    for metric_alias in ("recency_days", "frequency", "monetary"):
        expression_sql = aliases.get(metric_alias, "")
        if not expression_sql:
            continue
        has_start = "@start_date" in expression_sql
        has_end = "@end_date" in expression_sql
        if has_start != has_end:
            raise ValueError(
                f"{metric_alias} chỉ dùng một biên thời gian; "
                "R, F và M phải cùng phạm vi phân tích"
            )

    if bool(scoring.get("require_transaction_in_period", False)):
        sql = tree.sql(dialect="bigquery").casefold()
        has_left_join = "left join" in sql and "order_items" in sql
        removes_zero_frequency = bool(
            re.search(r"\bfrequency\s*>\s*0\b", sql)
            or re.search(r"\bhaving\s+count\s*\(", sql)
        )
        if has_left_join and not removes_zero_frequency:
            raise ValueError(
                "Cohort chấm điểm RFM đang chứa khách không có giao dịch "
                "trong kỳ; hãy lọc frequency > 0 hoặc dùng tập giao dịch "
                "hợp lệ làm cohort"
            )


def _sql_repair_guidance(error: ValueError) -> str:
    """Trả hướng dẫn sửa cụ thể cho lỗi SQL thường gặp."""

    message = str(error)
    if "correlated subquery" not in message.casefold():
        return ""

    return """
HƯỚNG DẪN SỬA CORRELATED SUBQUERY (BẮT BUỘC):
- Không đặt EXISTS/NOT EXISTS/IN/scalar subquery có điều kiện
  oi.id = c.id bên trong WHERE của truy vấn customers.
- Hãy quét order_items trong một CTE độc lập, đổi oi.id thành
  customer_id và GROUP BY oi.id. Tính tất cả cờ tồn tại bằng
  LOGICAL_OR hoặc COUNTIF, cùng MAX(ngay_gio_don),
  COUNT(DISTINCT ma_don) và SUM(thanh_tien) trong CTE này.
- Sau đó JOIN CTE với customers c ON flags.customer_id = c.id và
  lọc cờ trong SELECT cuối.
- Ví dụ hình dạng hợp lệ:
  WITH customer_order_flags AS (
    SELECT oi.id AS customer_id,
           LOGICAL_OR(<điều_kiện_chọn>) AS is_selected,
           LOGICAL_OR(<điều_kiện_loại>) AS is_excluded,
           MAX(oi.ngay_gio_don) AS last_purchase_at,
           COUNT(DISTINCT oi.ma_don) AS total_orders,
           SUM(oi.thanh_tien) AS total_revenue
    FROM data_analytics.order_items AS oi
    WHERE oi.loai_don = 'Bán'
    GROUP BY oi.id
  )
  SELECT c.id, c.phone, c.tinh_thanh_moi,
         f.last_purchase_at, f.total_orders, f.total_revenue
  FROM data_analytics.customers AS c
  JOIN customer_order_flags AS f ON f.customer_id = c.id
  WHERE f.is_selected AND NOT f.is_excluded;
- Không sao chép nguyên placeholder trong ví dụ; phải dùng parameter
  thời gian phù hợp với câu hỏi hiện tại.
""".strip()


_EXPLICIT_MONTH_PATTERN = re.compile(
    r"\btháng\s*(1[0-2]|[1-9])(?:\s*(?:/|năm\s+)\s*(20\d{2}))?",
    re.IGNORECASE,
)
_YEAR_PATTERN = re.compile(r"\b(20\d{2})\b")
_RELATIVE_YEAR_PATTERN = re.compile(
    r"\b(năm\s+nay|năm\s+ngoái|năm\s+trước)\b",
    re.IGNORECASE,
)


_MONTHLY_ECOMMERCE_REQUIRED_ALIASES = {
    "period_month",
    "total_customers",
    "customers_with_phone",
    "new_customers",
    "returning_customers",
    "returning_with_phone",
    "returning_with_phone_latest_offline",
    "returning_with_phone_latest_online",
    "returning_with_phone_latest_ecommerce",
    "returning_with_phone_latest_s2d",
    "returning_with_phone_latest_tttm",
    "new_with_phone",
    "customers_without_phone",
    "returning_without_phone",
    "new_without_phone",
    "bought_other_source_before_month",
    "customers_hcm",
    "customers_hanoi",
    "customers_dong_nai",
}


def _recognized_report_context(
    question: str,
) -> dict[str, Any] | None:
    """Resolve reports whose business definition is already approved."""

    normalized = question.casefold()
    is_ecommerce = any(
        token in normalized
        for token in (
            "tmđt",
            "thương mại điện tử",
            "e-commerce",
            "ecommerce",
        )
    )
    if not (is_ecommerce and "tháng" in normalized):
        return None

    return {
        "name": "monthly_ecommerce_customer_report",
        "authoritative": True,
        "scope": (
            "Mỗi tháng, cohort DISTINCT customer_id có loai_don='Bán', "
            "order_source='sale' và kenh='Ecom'."
        ),
        "definitions": {
            "new_customer": (
                "Đơn Bán hợp lệ đầu tiên toàn lịch sử nằm trong "
                "tháng và chính đơn đó thuộc cohort TMĐT."
            ),
            "returning_customer": "Khách trong cohort không phải khách mới.",
            "phone": "customers.phone không NULL và TRIM(phone) không rỗng.",
            "latest_source": (
                "nhóm suy ra từ order_source + kenh của đơn Bán hợp "
                "lệ gần nhất, chia Offline/Online/E-commerce/S2D/TTTM."
            ),
            "other_source_history": (
                "Có ít nhất một đơn Bán hợp lệ trước đầu tháng "
                "không thuộc sale/Ecom."
            ),
        },
        "required_output_aliases": sorted(
            _MONTHLY_ECOMMERCE_REQUIRED_ALIASES
        ),
        "instruction": (
            "Các định nghĩa đã đủ và được phê duyệt. Không hỏi "
            "làm rõ; phải tạo SQL và trả một dòng mỗi tháng."
        ),
    }


def _validate_recognized_report(
    plan: SQLPlan,
    report_context: dict[str, Any] | None,
) -> None:
    if report_context is None:
        return
    if plan.status == "clarify":
        raise ValueError(
            "Báo cáo monthly_ecommerce_customer_report đã có đủ "
            "định nghĩa nghiệp vụ; phải trả status=sql, không clarify."
        )

    sql_lower = plan.sql.casefold()
    missing = sorted(
        alias
        for alias in _MONTHLY_ECOMMERCE_REQUIRED_ALIASES
        if not re.search(rf"\b{re.escape(alias)}\b", sql_lower)
    )
    if missing:
        raise ValueError(
            "Báo cáo TMĐT theo tháng thiếu cột kết quả chuẩn: "
            f"{missing}"
        )


_QUESTION_SCOPED_FILTERS = {
    "khong_phan_tich": (
        "không phân tích",
        "khong phan tich",
        "khong_phan_tich",
    ),
    "la_qua_tang": (
        "quà tặng",
        "qua tang",
        "la_qua_tang",
    ),
    "la_dich_vu": (
        "dịch vụ",
        "dich vu",
        "la_dich_vu",
    ),
    "is_ban_si": (
        "bán sỉ",
        "khách sỉ",
        "ban si",
        "khach si",
        "is_ban_si",
    ),
}


def _validate_question_scoped_filters(
    question: str,
    plan: SQLPlan,
) -> None:
    """Không cho Planner tự thêm các cờ loại trừ ngoài câu hỏi."""

    if plan.status != "sql":
        return
    normalized_question = question.casefold()
    normalized_sql = plan.sql.casefold()
    unauthorized = [
        column
        for column, question_tokens in _QUESTION_SCOPED_FILTERS.items()
        if re.search(rf"\b{re.escape(column)}\b", normalized_sql)
        and not any(
            token in normalized_question
            for token in question_tokens
        )
    ]
    if unauthorized:
        raise ValueError(
            "SQL tự thêm điều kiện/cột phân loại không có trong câu hỏi: "
            f"{unauthorized}. Hãy bỏ các cột và bộ lọc này; mặc định dùng "
            "toàn bộ dữ liệu thuộc phạm vi câu hỏi."
        )


_KHONG_PHAN_TICH_EXCLUSION_PATTERNS = (
    "loại khách không phân tích",
    "loại khách hàng không phân tích",
    "loại trừ khách không phân tích",
    "loại trừ khách hàng không phân tích",
    "bỏ khách không phân tích",
    "không lấy khách không phân tích",
    "không thuộc nhóm không phân tích",
    "chỉ lấy khách được phân tích",
)

_KHONG_PHAN_TICH_INCLUSION_PATTERNS = (
    "chỉ lấy khách không phân tích",
    "chỉ lấy nhóm khách không phân tích",
    "lấy riêng khách không phân tích",
    "riêng nhóm khách không phân tích",
    "khách có cờ không phân tích",
)


def _khong_phan_tich_intent(question: str) -> str | None:
    """Xác định chiều lọc cờ loại trừ từ yêu cầu người dùng."""

    normalized = " ".join(question.casefold().split())
    folded = "".join(
        character
        for character in unicodedata.normalize("NFD", normalized)
        if unicodedata.category(character) != "Mn"
    ).replace("đ", "d")

    def matches(patterns: tuple[str, ...]) -> bool:
        return any(
            pattern in normalized
            or "".join(
                character
                for character in unicodedata.normalize("NFD", pattern)
                if unicodedata.category(character) != "Mn"
            ).replace("đ", "d") in folded
            for pattern in patterns
        )

    if matches(_KHONG_PHAN_TICH_INCLUSION_PATTERNS):
        return "include_excluded"
    if matches(_KHONG_PHAN_TICH_EXCLUSION_PATTERNS):
        return "exclude"
    return None


def _normalized_sql_boolean_parameters(plan: SQLPlan) -> str:
    """Chuẩn hóa SQL để kiểm tra predicate boolean bất biến."""

    sql = plan.sql.casefold()
    sql = re.sub(r"\$\$([a-z_][a-z0-9_]*)", r"@\1", sql)
    sql = re.sub(r"(?<!\$)\$([a-z_][a-z0-9_]*)", r"@\1", sql)
    sql = re.sub(
        r"(?<![:a-z0-9_]):([a-z_][a-z0-9_]*)",
        r"@\1",
        sql,
    )
    for parameter in plan.parameters:
        if parameter.data_type != "boolean":
            continue
        value = str(parameter.value).strip().casefold()
        if value in {"true", "false"}:
            sql = re.sub(
                rf"@{re.escape(parameter.name.casefold())}\b",
                value,
                sql,
            )
    return re.sub(r"[\s`]", "", sql)


def _validate_khong_phan_tich_direction(
    question: str,
    plan: SQLPlan,
) -> None:
    """Chặn SQL đảo chiều cờ customers.khong_phan_tich."""

    if plan.status != "sql":
        return
    intent = _khong_phan_tich_intent(question)
    if intent is None:
        return

    normalized_sql = _normalized_sql_boolean_parameters(plan)
    alias = r"(?:[a-z_][a-z0-9_]*\.)?"
    column = rf"{alias}khong_phan_tich"
    coalesced = rf"coalesce\({column},false\)"

    excludes_flagged = bool(
        re.search(
            rf"(?:not\(?{coalesced}\)?|{coalesced}(?:=false|isfalse))",
            normalized_sql,
        )
        or re.search(rf"false={coalesced}", normalized_sql)
    )
    selects_flagged = bool(
        re.search(rf"{coalesced}(?:=true|istrue)", normalized_sql)
        or re.search(rf"true={coalesced}", normalized_sql)
        or re.search(rf"{column}(?:=true|istrue)", normalized_sql)
        or re.search(rf"true={column}", normalized_sql)
    )

    if intent == "exclude" and (selects_flagged or not excludes_flagged):
        detail = (
            "SQL đang chọn nhóm TRUE"
            if selects_flagged
            else "SQL chưa có predicate loại trừ đúng"
        )
        raise ValueError(
            "Sai chiều cờ customers.khong_phan_tich: "
            f"{detail}. Câu hỏi yêu cầu loại khách không phân tích, "
            "bắt buộc dùng COALESCE(c.khong_phan_tich, FALSE) = FALSE "
            "để FALSE và NULL được giữ lại."
        )

    if intent == "include_excluded" and (
        excludes_flagged or not selects_flagged
    ):
        raise ValueError(
            "Sai chiều cờ customers.khong_phan_tich: câu hỏi yêu cầu "
            "lấy riêng nhóm không phân tích. Bắt buộc lọc "
            "customers.khong_phan_tich = TRUE; không được dùng = FALSE."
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


def _validate_calendar_bucket_types(plan: SQLPlan) -> None:
    """Buộc bucket lịch trả DATE để không hiển thị lệch ngày/tháng do UTC."""
    if plan.status != "sql":
        return

    if re.search(
        r"\bTIMESTAMP_TRUNC\s*\([^;]+?,\s*(?:DAY|WEEK|MONTH|QUARTER|YEAR)\b",
        plan.sql,
        re.IGNORECASE,
    ):
        raise ValueError(
            "Bucket lịch không được trả bằng TIMESTAMP_TRUNC vì có thể "
            "hiển thị sang ngày hoặc tháng UTC trước đó. Hãy dùng "
            "DATE_TRUNC(DATE(cột_thời_gian, 'Asia/Ho_Chi_Minh'), kỳ)."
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
    correction_context: str | None = None,
    ai_client: Any | None = None,
) -> SQLPlan:
    """Tạo kế hoạch SQL bằng AI nhưng tuyệt đối chưa chạy SQL."""
    if not isinstance(question, str):
        raise ValueError("Câu hỏi phải là chuỗi")
    question = question.strip()
    if not 3 <= len(question) <= 2000:
        raise ValueError("Câu hỏi phải có từ 3 đến 2000 ký tự")

    normalized_history = _normalize_conversation_history(
        conversation_history
    )
    recognized_report = _recognized_report_context(question)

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
    metadata = build_planner_metadata()
    ai_handle = create_ai_client(
        settings,
        injected_client=ai_client,
    )

    try:
        instructions = _planner_instructions(metadata)
        planner_input = {
            "conversation_history": normalized_history,
            "current_question": question,
        }
        if recognized_report is not None:
            planner_input["recognized_report"] = recognized_report
        if correction_context:
            planner_input["sql_repair_context"] = str(
                correction_context
            )[:6000]
        contents = json.dumps(
            planner_input,
            ensure_ascii=False,
            indent=2,
        )

        # Lần đầu tạo plan; tối đa hai lần tiếp theo để tự sửa
        # những cấu trúc SQL phức tạp bị Guard từ chối.
        max_attempts = 3
        for attempt in range(max_attempts):
            plan = generate_structured(
                ai_handle,
                instructions=instructions,
                contents=contents,
                output_model=SQLPlan,
            )
            try:
                _validate_plan_consistency(plan)
                _validate_recognized_report(
                    plan,
                    recognized_report,
                )
                _validate_question_scoped_filters(question, plan)
                _validate_khong_phan_tich_direction(question, plan)
                _validate_explicit_month_coverage(question, plan)
                _validate_calendar_bucket_types(plan)
                _validate_rfm_sql_policy(
                    question,
                    plan,
                    metadata.get("rfm_policy", {}),
                )
                _validate_readonly_sql_policy(plan)
                return plan
            except ValueError as exc:
                if attempt == max_attempts - 1:
                    raise
                repair_guidance = _sql_repair_guidance(exc)
                contents = (
                    "Dữ liệu hội thoại và câu hỏi hiện tại:\n"
                    f"{json.dumps(planner_input, ensure_ascii=False, indent=2)}\n\n"
                    "Kế hoạch SQL trước không hợp lệ:\n"
                    f"{plan.model_dump_json(indent=2)}\n\n"
                    f"Lỗi kiểm tra: {exc}\n"
                    + (
                        f"\n{repair_guidance}\n"
                        if repair_guidance
                        else ""
                    )
                    +
                    "Hãy tạo lại toàn bộ SQLPlan. Mọi parameter khai báo "
                    "phải xuất hiện trong SQL dưới dạng $$parameter_name và "
                    "SQL không được dùng placeholder thiếu parameter."
                )

        raise RuntimeError("Planner không tạo được SQL plan hợp lệ")
    finally:
        close_ai_client(ai_handle)

