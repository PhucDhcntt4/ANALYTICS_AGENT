from src.business_dictionary import (
    build_business_dictionary,
    retrieve_business_terms,
)
from src.semantic import catalog


def test_dictionary_is_generated_from_catalog_vocabulary() -> None:
    dictionary = build_business_dictionary(catalog())

    assert dictionary["entities"]["customer"]["base_table"] == "customers"
    assert "khách hàng" in dictionary["entities"]["customer"]["terms"]
    assert "AOV" in dictionary["metrics"]["average_order_value"]["terms"]
    assert dictionary["dimensions"]["period"]["type"] == "time"
    assert dictionary["concepts"]["new_customer"]["type"] == "first_event"


def test_dictionary_deduplicates_terms_case_insensitively() -> None:
    data = catalog()
    data["metrics"]["sales_amount"]["aliases"] = ["SALES_AMOUNT", "doanh thu"]

    terms = build_business_dictionary(data)["metrics"]["sales_amount"]["terms"]

    assert terms == ["sales_amount", "doanh thu"]


def test_retrieval_finds_metric_and_dimension_without_deciding_intent() -> None:
    dictionary = build_business_dictionary(catalog())

    matches = retrieve_business_terms(
        "Phân tích doanh thu theo từng nhóm kênh năm 2025",
        dictionary,
    )

    assert matches["metrics"][0]["name"] == "sales_amount"
    assert any(
        item["name"] == "channel_group"
        for item in matches["dimensions"]
    )
    assert not any(
        item["name"] == "customer_province"
        for item in matches["dimensions"]
    )


def test_retrieval_accepts_unaccented_multiword_aliases() -> None:
    dictionary = build_business_dictionary(catalog())

    matches = retrieve_business_terms(
        "Ty le dong gop doanh thu theo kenh",
        dictionary,
    )

    assert matches["metrics"][0]["name"] == "revenue_contribution_pct"
