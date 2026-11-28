"""Application lifecycle and database readiness endpoint."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal, TypedDict

import asyncpg
from fastapi import FastAPI, HTTPException

from harness.config import Settings
from harness.store import migrate


class Health(TypedDict):
    status: Literal["ok"]


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build an application; load environment settings during its lifespan."""
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.settings = settings or Settings.from_env()
        application.state.pool = None
        application.state.recovery_complete = False
        application.state.startup_error = "Startup recovery incomplete"
        try:
            application.state.pool = await asyncpg.create_pool(
                application.state.settings.database_url,
                min_size=1, max_size=10, timeout=5, command_timeout=5,
            )
            async with application.state.pool.acquire(timeout=5) as connection:
                await migrate(connection)
        except (OSError, asyncpg.PostgresError, TimeoutError):
            # Keep the readiness endpoint available when Postgres is down.
            application.state.startup_error = "Database connection failed"
        else:
            application.state.recovery_complete = True
        try:
            yield
        finally:
            application.state.recovery_complete = False
            if application.state.pool is not None:
                await application.state.pool.close()

    application = FastAPI(lifespan=lifespan)

    @application.get("/harness/health")
    async def health() -> Health:
        if not application.state.recovery_complete:
            raise HTTPException(503, application.state.startup_error)
        try:
            async with application.state.pool.acquire(timeout=5) as connection:
                await connection.fetchval("SELECT 1", timeout=5)
        except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError) as error:
            raise HTTPException(503, "Database query failed") from error
        return {"status": "ok"}

    return application


app = create_app()
