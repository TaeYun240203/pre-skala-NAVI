import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from . import api, resolve_api, state
from .config import load_settings
from .db import create_pool, init_schema
from .errors import exception_handlers, exception_location
from .mcp_tools import build_mcp_app, mcp

logger = logging.getLogger(__name__)


def _access_without_query(record: logging.LogRecord) -> bool:
    if isinstance(record.args, tuple) and len(record.args) == 5:
        client, method, target, version, status = record.args
        record.args = (client, method, target.partition("?")[0], version, status)
    return True


def _server_error_without_values(record: logging.LogRecord) -> bool:
    if record.exc_info and record.exc_info[1] is not None:
        record.msg = "서버 실행 중 예외가 발생했습니다. %s"
        record.args = (exception_location(record.exc_info[1]),)
        record.exc_info = None
        record.exc_text = None
    return True


logging.getLogger("uvicorn.access").addFilter(_access_without_query)
logging.getLogger("uvicorn.error").addFilter(_server_error_without_values)


def create_app() -> FastAPI:
    mcp_app = build_mcp_app()
    session_manager = mcp.session_manager

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        state.settings = load_settings()
        if state.settings.computer_browse_url is None:
            logger.warning(
                "COMPUTER_BROWSE_URL이 비어 있어 중계 호출을 사용할 수 없습니다."
            )

        pool = create_pool(state.settings.database_url)
        try:
            await pool.open()
            state.pool = pool
            await init_schema(pool)
            async with httpx.AsyncClient() as http:
                state.http = http
                async with session_manager.run():
                    yield
        finally:
            await pool.close()

    server = FastAPI(lifespan=lifespan, openapi_url=None)
    server.include_router(api.router)
    server.include_router(resolve_api.router)
    server.mount("/vault", mcp_app)
    for error_type, handler in exception_handlers.items():
        server.add_exception_handler(error_type, handler)
    return server


app = create_app()
