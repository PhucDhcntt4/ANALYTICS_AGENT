"""Starlette backend phục vụ Analytics UI và proxy MCP."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .analytics_client import AnalyticsMCPClient, AnalyticsServiceError
from .config import get_settings
from .schemas import ChatRequest, ConversationReference


CLIENT_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_ROOT = CLIENT_ROOT / "frontend"
settings = get_settings()
analytics_client = AnalyticsMCPClient(
    settings.analytics_mcp_url,
    settings.analytics_timeout_seconds,
)


async def health(_request: Request) -> JSONResponse:
    return JSONResponse(
        {
            "status": "ok",
            "service": "analytics-client-ui",
            "mcp_url": settings.analytics_mcp_url,
        }
    )


async def chat(request: Request) -> JSONResponse:
    try:
        body = await request.json()
        payload = ChatRequest.model_validate(body)
    except (ValidationError, ValueError, TypeError):
        return JSONResponse(
            {"detail": "Câu hỏi không hợp lệ."},
            status_code=422,
        )

    try:
        result = await analytics_client.ask(
            payload.query,
            payload.conversation_id,
        )
    except AnalyticsServiceError as exc:
        return JSONResponse(
            {"detail": str(exc)},
            status_code=503,
        )

    return JSONResponse(result)


async def delete_conversation(request: Request) -> JSONResponse:
    try:
        payload = ConversationReference.model_validate(
            {"conversation_id": request.path_params["conversation_id"]}
        )
    except (ValidationError, ValueError, TypeError):
        return JSONResponse(
            {"detail": "Mã cuộc hội thoại không hợp lệ."},
            status_code=422,
        )

    try:
        result = await analytics_client.clear_conversation(
            payload.conversation_id,
        )
    except AnalyticsServiceError as exc:
        return JSONResponse(
            {"detail": str(exc)},
            status_code=503,
        )

    return JSONResponse(result)


async def homepage(_request: Request) -> FileResponse:
    return FileResponse(FRONTEND_ROOT / "index.html")


routes = [
    Route("/api/health", health, methods=["GET"]),
    Route("/api/chat", chat, methods=["POST"]),
    Route(
        "/api/conversations/{conversation_id:str}",
        delete_conversation,
        methods=["DELETE"],
    ),
    Mount(
        "/assets",
        app=StaticFiles(directory=FRONTEND_ROOT / "assets"),
        name="assets",
    ),
    Mount(
        "/js",
        app=StaticFiles(directory=FRONTEND_ROOT / "js"),
        name="js",
    ),
    Route("/", homepage, methods=["GET"]),
]

app = Starlette(
    debug=False,
    routes=routes,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:8200", "http://localhost:8200"],
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type"],
)
