import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app import api, connect, state, viewer
from app.config import load_settings
from app.hub import Hub
from app.mcp_tools import build_mcp_app, mcp
from app.seats import Seats

logger = logging.getLogger(__name__)


def create_app():
    mcp_app = build_mcp_app()
    session_manager = mcp.session_manager

    @asynccontextmanager
    async def lifespan(app):
        state.settings = load_settings()
        if state.settings.app_token is None:
            logger.warning("APP_TOKEN 설정이 비어 있어 앱 토큰 검사를 사용하지 않습니다.")
        state.hub = Hub()
        state.viewer = viewer.Viewer()
        state.seats = Seats()
        async with httpx.AsyncClient(timeout=5) as http, session_manager.run():
            state.http = http
            yield

    app = FastAPI(
        lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None
    )
    app.include_router(api.router)
    app.include_router(connect.router)
    app.include_router(viewer.router)
    app.mount("/computer", mcp_app)
    return app


app = create_app()
