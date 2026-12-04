"""In bản tóm tắt Semantic Catalog để người phát triển kiểm tra."""

from src.semantic import catalog


def main() -> None:
    data = catalog()
    business = data["business"]
    print(f"Schema: {data['schema']}")
    print(f"Currency: {business['currency']}")
    print(f"Timezone: {business['timezone']}")
    print(f"KPIs verified: {business['kpis_verified']}")
    states = business.get("valid_order_states", [])
    if states:
        print(f"Valid order states: {', '.join(states)}")
    else:
        print(f"Paid-only source: {business.get('paid_only_source', False)}")
    print(f"Tables: {', '.join(sorted(data['tables']))}")
    print(f"Entities: {', '.join(sorted(data.get('entities', {})))}")
    print(f"Dimensions: {', '.join(sorted(data.get('dimensions', {})))}")
    print(f"Metrics: {', '.join(sorted(data['metrics']))}")
    print(f"Filter rules: {len(data.get('filter_rules', {}))}")
    print(
        "Business concepts: "
        f"{', '.join(sorted(data.get('business_concepts', {})))}"
    )
    print(f"Relationships: {len(data['relationships'])}")
    print("Semantic Catalog OK")


if __name__ == "__main__":
    main()

