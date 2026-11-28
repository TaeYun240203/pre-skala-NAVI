import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app import state
from app.api import router
from app.config import load_settings
from app.db import create_pool, init_schema
from app.mcp_tools import build_mcp_app, mcp
from app.realtime import Hub

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    state.settings = load_settings()
    if state.settings.app_token is None:
        logger.warning("APP_TOKEN이 없다. X-App-Token을 확인하지 않고 뜬다")
    state.pool = create_pool(state.settings.database_url)
    await state.pool.open()
    http = httpx.AsyncClient(trust_env=False)
    state.http = http
    try:
        await init_schema(state.pool)
        state.hub = Hub()
        async with mcp.session_manager.run():
            yield
    finally:
        await http.aclose()
        await state.pool.close()


def create_app() -> FastAPI:
    app = FastAPI(lifespan=lifespan)
    app.include_router(router)
    app.mount("/chat", build_mcp_app())
    return app


app = create_app()
