from starlette.testclient import TestClient

from analytics_client_ui.backend.app import main


def test_health() -> None:
    with TestClient(main.app) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["service"] == "analytics-client-ui"


def test_chat_proxies_mcp(monkeypatch) -> None:
    async def fake_ask(
        question: str,
        conversation_id: str,
    ) -> dict:
        return {
            "status": "ok",
            "answer": "Kết quả kiểm thử",
            "question": question,
            "conversation_id": conversation_id,
        }

    monkeypatch.setattr(main.analytics_client, "ask", fake_ask)

    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat",
            json={
                "query": "Doanh thu tháng 10/2026?",
                "conversation_id": "chat-test-001",
            },
        )

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["question"] == "Doanh thu tháng 10/2026?"
    assert response.json()["conversation_id"] == "chat-test-001"


def test_chat_rejects_short_question() -> None:
    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat",
            json={
                "query": "x",
                "conversation_id": "chat-test-001",
            },
        )

    assert response.status_code == 422


def test_chat_rejects_invalid_conversation_id() -> None:
    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat",
            json={
                "query": "Doanh thu năm 2025?",
                "conversation_id": "invalid id",
            },
        )

    assert response.status_code == 422


def test_delete_conversation_proxies_mcp(monkeypatch) -> None:
    async def fake_clear(conversation_id: str) -> dict:
        return {
            "conversation_id": conversation_id,
            "cleared": True,
        }

    monkeypatch.setattr(
        main.analytics_client,
        "clear_conversation",
        fake_clear,
    )

    with TestClient(main.app) as client:
        response = client.delete(
            "/api/conversations/chat-test-001"
        )

    assert response.status_code == 200
    assert response.json() == {
        "conversation_id": "chat-test-001",
        "cleared": True,
    }


def test_delete_conversation_rejects_invalid_id() -> None:
    with TestClient(main.app) as client:
        response = client.delete(
            "/api/conversations/invalid%20id"
        )

    assert response.status_code == 422
