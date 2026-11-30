from starlette.testclient import TestClient

from analytics_client_ui.backend.app import main


def test_health() -> None:
    with TestClient(main.app) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["service"] == "analytics-client-ui"


def test_chat_proxies_mcp(monkeypatch) -> None:
    async def fake_ask(question: str) -> dict:
        return {
            "status": "ok",
            "answer": "Kết quả kiểm thử",
            "question": question,
        }

    monkeypatch.setattr(main.analytics_client, "ask", fake_ask)

    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat",
            json={"query": "Doanh thu tháng 10/2026?"},
        )

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["question"] == "Doanh thu tháng 10/2026?"


def test_chat_rejects_short_question() -> None:
    with TestClient(main.app) as client:
        response = client.post("/api/chat", json={"query": "x"})

    assert response.status_code == 422
