"""Application lifecycle and database readiness endpoint."""

import asyncio
import importlib
import logging
import os
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Literal, TypedDict

import asyncpg
from fastapi import FastAPI, HTTPException

from harness import recovery, scheduler, watch
from harness.adapters.mcp import McpServer, ToolResult
from harness.api import router as trigger_router
from harness.backend_tools import backend_server
from harness.config import Settings
from harness.domain import TurnContext
from harness.llm_factory import build_llm
from harness.queue import RunTurn, UserQueues
from harness.schedule_api import router as schedule_router
from harness.store import migrate
from harness.tools import ToolRegistry, ToolSpec
from harness.turn import CHAT_SERVER, make_run_turn, now_kst

log = logging.getLogger("harness.app")

# In-process tool modules: each may expose `register(registry, *, pool, settings, clock)`.
TOOL_MODULES = ("harness.scheduler", "harness.adapters.aom", "harness.memory_tools", "harness.adapters.maps",
                "harness.stock_tools", "harness.hospital_tools")
TEST_BLOCK_TOOL = "test_block"


class Health(TypedDict):
    status: Literal["ok"]
    llm: Literal["openai", "anthropic", "scripted", "unconfigured"]


def llm_state(settings: Settings) -> Literal["openai", "anthropic", "scripted", "unconfigured"]:
    return "unconfigured" if settings.llm_provider == "none" else settings.llm_provider


async def enqueue_nothing(user_id: str, trigger_id: str) -> None:
    """Default `app.state.enqueue` until the per-user queue is wired in."""


async def run_turn_silent(ctx: TurnContext) -> Literal["silent"]:
    """A turn that never calls the model; tests pass it as `run_turn=`."""
    return "silent"


def wake_nothing() -> None:
    """Default `app.state.wake_scheduler` until the schedule clock runs."""


def mcp_servers(settings: Settings) -> list[McpServer]:
    token = {"X-Internal-Token": settings.internal_token} if settings.internal_token else {}
    servers = [McpServer(CHAT_SERVER, settings.chat_mcp_url, extra_headers=token)] if settings.chat_mcp_url else []
    if settings.backend_mcp_url:
        servers.append(backend_server(settings.backend_mcp_url, settings.internal_token))
    try:
        from harness.optional_servers import optional_servers
    except ModuleNotFoundError as error:
        if error.name != "harness.optional_servers":
            raise
        return servers
    return servers + optional_servers(settings)


def load_tool_modules(
    registry: ToolRegistry, *, pool: asyncpg.Pool, settings: Settings | None,
    clock: Callable[[], datetime], names: Sequence[str] | None = None,
) -> list[str]:
    """Call each present module's `register`; an absent module or one without it is skipped.

    A `register` that raises (or an import error inside a present module) propagates and
    aborts startup.
    """
    loaded = []
    for name in TOOL_MODULES if names is None else names:
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as error:
            if error.name != name:
                raise
            log.info("tool module %s is not present; skipped", name)
            continue
        register = getattr(module, "register", None)
        if register is None:
            log.info("tool module %s has no register(); skipped", name)
            continue
        register(registry, pool=pool, settings=settings, clock=clock)
        loaded.append(name)
    return loaded


def blocking_test_tool() -> ToolSpec:
    """QA only (`HARNESS_TEST_BLOCK=1`): a tool that never returns, to kill the process mid-turn."""
    async def handler(ctx: Any, args: dict, *, conn: Any = None) -> ToolResult:
        log.warning("test_block entered run_id=%s; blocking until the process is killed", ctx.run_id)
        await asyncio.Event().wait()
        raise AssertionError("unreachable")
    return ToolSpec(TEST_BLOCK_TOOL, "Test only: blocks forever.", {"type": "object", "properties": {}}, handler)


def create_app(
    settings: Settings | None = None, *, run_turn: RunTurn | None = None, clock: Callable[[], datetime] = now_kst,
) -> FastAPI:
    """Build an application; load environment settings during its lifespan.

    `run_turn=None` composes the real turn (LLM by provider, MCP servers from settings).
    `app.state.clock` (default `clock`) and `app.state.wake_scheduler` may be replaced before startup.
    """
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.settings = settings or Settings.from_env()
        if application.state.settings.llm_provider == "none":
            log.warning(
                "no LLM provider: neither OPENAI_API_KEY nor ANTHROPIC_API_KEY is set; "
                "every turn ends in error until a key is set and the service restarts"
            )
        application.state.llm = None if run_turn is not None else build_llm(application.state.settings)
        application.state.pool = None
        application.state.queues = None
        application.state.schedule_clock = None
        application.state.watch_clock = None
        application.state.recovery_complete = False
        application.state.startup_error = "Startup recovery incomplete"
        app_clock = application.state.clock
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
            registry = application.state.registry = scheduler.WakingRegistry(
                pool=application.state.pool, wake=lambda: application.state.wake_scheduler(),
            )
            if run_turn is None:
                try:
                    load_tool_modules(
                        registry, pool=application.state.pool, settings=application.state.settings, clock=app_clock,
                    )
                except Exception:
                    await application.state.pool.close()
                    raise
                if os.environ.get("HARNESS_TEST_BLOCK") == "1":
                    registry.add(blocking_test_tool())
            turn = run_turn or make_run_turn(
                pool=application.state.pool, registry=registry, llm=application.state.llm,
                servers=mcp_servers(application.state.settings), settings=application.state.settings, clock=app_clock,
            )
            application.state.queues = UserQueues(
                application.state.pool, scheduler.with_schedule_tasks(application.state.pool, turn),
                on_run_finished=scheduler.run_finished_hook(application.state.pool),
            )
            if application.state.enqueue is enqueue_nothing:
                application.state.enqueue = application.state.queues.enqueue
            try:
                await recovery.recover(application.state.pool, application.state.queues)
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError):
                log.exception("startup recovery failed")
                application.state.startup_error = "Startup recovery failed"
            else:
                application.state.schedule_clock = scheduler.ScheduleClock(
                    application.state.pool, lambda user_id, trigger_id: application.state.enqueue(user_id, trigger_id),
                    clock=app_clock,
                )
                application.state.schedule_clock.start()
                if run_turn is None and application.state.settings.watch_every_s > 0 and application.state.settings.backend_mcp_url:
                    application.state.watch_clock = watch.WatchClock(
                        application.state.pool,
                        backend_server(application.state.settings.backend_mcp_url, application.state.settings.internal_token),
                        lambda user_id, trigger_id: application.state.enqueue(user_id, trigger_id),
                        clock=app_clock, every_s=application.state.settings.watch_every_s,
                    )
                    application.state.watch_clock.start()
                if application.state.wake_scheduler is wake_nothing:
                    application.state.wake_scheduler = application.state.schedule_clock.wake
                application.state.recovery_complete = True
        try:
            yield
        finally:
            application.state.recovery_complete = False
            if application.state.watch_clock is not None:
                await application.state.watch_clock.stop()
            if application.state.schedule_clock is not None:
                await application.state.schedule_clock.stop()
                if application.state.wake_scheduler == application.state.schedule_clock.wake:
                    application.state.wake_scheduler = wake_nothing
            if application.state.queues is not None:
                await application.state.queues.close()
                if application.state.enqueue == application.state.queues.enqueue:
                    application.state.enqueue = enqueue_nothing
            if application.state.pool is not None:
                await application.state.pool.close()

    application = FastAPI(lifespan=lifespan)
    application.state.enqueue = enqueue_nothing
    application.state.clock = clock
    application.state.wake_scheduler = wake_nothing
    application.include_router(trigger_router)
    application.include_router(schedule_router)
    if os.environ.get("HARNESS_DEV_ROUTES") == "1":
        from harness.dev_routes import router as dev_router
        application.include_router(dev_router)

    @application.get("/harness/health")
    async def health() -> Health:
        if not application.state.recovery_complete:
            raise HTTPException(503, application.state.startup_error)
        try:
            async with application.state.pool.acquire(timeout=5) as connection:
                await connection.fetchval("SELECT 1", timeout=5)
        except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError) as error:
            raise HTTPException(503, "Database query failed") from error
        return {"status": "ok", "llm": llm_state(application.state.settings)}

    return application


app = create_app()
