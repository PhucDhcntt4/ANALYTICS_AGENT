from src.conversation_store import ConversationStore


class FakeClock:
    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


def test_stores_conversation_turns() -> None:
    store = ConversationStore()

    store.append(
        "chat-001",
        role="user",
        content="Doanh thu năm 2025",
    )

    store.append(
        "chat-001",
        role="assistant",
        content="Doanh thu là 100 triệu.",
        status="ok",
    )

    assert store.get_history("chat-001") == [
        {
            "role": "user",
            "content": "Doanh thu năm 2025",
            "status": None,
        },
        {
            "role": "assistant",
            "content": "Doanh thu là 100 triệu.",
            "status": "ok",
        },
    ]


def test_limits_number_of_turns() -> None:
    store = ConversationStore(
        max_turns=3,
    )

    for index in range(5):
        store.append(
            "chat-001",
            role="user",
            content=f"Câu hỏi {index}",
        )

    history = store.get_history("chat-001")

    assert len(history) == 3
    assert history[0]["content"] == "Câu hỏi 2"
    assert history[-1]["content"] == "Câu hỏi 4"


def test_conversation_expires() -> None:
    clock = FakeClock()

    store = ConversationStore(
        ttl_seconds=60,
        clock=clock,
    )

    store.append(
        "chat-001",
        role="user",
        content="Doanh thu năm 2025",
    )

    clock.advance(61)

    assert store.get_history("chat-001") == []
    assert store.count() == 0


def test_clear_conversation() -> None:
    store = ConversationStore()

    store.append(
        "chat-001",
        role="user",
        content="Doanh thu năm 2025",
    )

    assert store.clear("chat-001") is True
    assert store.get_history("chat-001") == []
    assert store.clear("chat-001") is False


def test_evicts_oldest_conversation() -> None:
    store = ConversationStore(
        max_conversations=2,
    )

    store.append(
        "chat-001",
        role="user",
        content="Câu hỏi 1",
    )

    store.append(
        "chat-002",
        role="user",
        content="Câu hỏi 2",
    )

    store.append(
        "chat-003",
        role="user",
        content="Câu hỏi 3",
    )

    assert store.get_history("chat-001") == []
    assert store.count() == 2