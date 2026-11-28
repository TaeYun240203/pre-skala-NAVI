"""Public API for the app (schedules, latest route), authenticated with the app's access_token (C §4)."""

import asyncio
import json
import logging
import re
from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import Annotated, Any

import asyncpg
import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from harness import naver_chart, store
from harness.adapters.maps import ROUTE_KEEP
from harness.domain import KST, format_time
from harness.scheduler import next_occurrence, schedule_item
from harness.stock_tools import CHART_URL

log = logging.getLogger("harness.schedules")
USER_ID = re.compile(r"u_[1-9][0-9]{0,18}")
SCHEDULE_ID = re.compile(r"s_[1-9][0-9]{0,18}")
BACKEND_TIMEOUT_S = 5.0
DB_ERRORS = (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError)


class ScheduleApiError(Exception):
    """An error answered as `{"detail": ..., "service": "harness"}`."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class _HarnessRoute(APIRoute):
    """Turn ScheduleApiError (raised by the auth dependency or a handler) into the marked error body."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            try:
                return await handler(request)
            except ScheduleApiError as error:
                headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else None
                return JSONResponse(
                    {"detail": error.detail, "service": "harness"}, status_code=error.status, headers=headers,
                )

        return guarded


router = APIRouter(route_class=_HarnessRoute)


async def app_user_id(request: Request) -> str:
    """Resolve the caller with the backend's `GET /api/me`; `X-User-Id` is never read here."""
    authorization = request.headers.getlist("authorization")
    if len(authorization) != 1:
        raise ScheduleApiError(401, "Authorization: Bearer <access_token> is required")
    scheme, _, token = authorization[0].partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise ScheduleApiError(401, "Authorization: Bearer <access_token> is required")
    settings = request.app.state.settings
    if not settings.backend_url:
        raise ScheduleApiError(503, "Account service is not configured")
    headers = {"Authorization": authorization[0]}
    if settings.internal_token:
        headers["X-Internal-Token"] = settings.internal_token
    try:
        async with asyncio.timeout(BACKEND_TIMEOUT_S):
            async with httpx.AsyncClient(timeout=BACKEND_TIMEOUT_S, trust_env=False) as client:
                response = await client.get(settings.backend_url.rstrip("/") + "/api/me", headers=headers)
    except (httpx.HTTPError, TimeoutError) as error:
        log.warning("account /api/me unreachable: %s", type(error).__name__)
        raise ScheduleApiError(503, "Account service unavailable") from error
    if response.status_code == 401:
        raise ScheduleApiError(401, "access_token was rejected")
    if response.status_code != 200:
        log.warning("account /api/me answered %s", response.status_code)
        raise ScheduleApiError(503, "Account service unavailable")
    try:
        body = response.json()
    except ValueError as error:
        log.warning("account /api/me answered a non-JSON body")
        raise ScheduleApiError(503, "Account service unavailable") from error
    user_id = body.get("user_id") if isinstance(body, dict) else None
    if not isinstance(user_id, str) or not USER_ID.fullmatch(user_id):
        log.warning("account /api/me returned an unusable user_id")
        raise ScheduleApiError(401, "access_token does not identify a user")
    return user_id


AppUser = Annotated[str, Depends(app_user_id)]


def _pool(request: Request) -> asyncpg.Pool:
    pool = getattr(request.app.state, "pool", None)
    if pool is None:
        raise ScheduleApiError(503, "Database unavailable")
    return pool


def _now(request: Request) -> datetime:
    clock = getattr(request.app.state, "clock", None)
    return clock() if clock is not None else datetime.now(KST)


def _wake(request: Request) -> None:
    wake = getattr(request.app.state, "wake_scheduler", None)
    if wake is not None:
        wake()


def _schedule_id(schedule_id: str) -> str:
    if not SCHEDULE_ID.fullmatch(schedule_id):
        raise ScheduleApiError(404, "Schedule not found")
    return schedule_id


@router.get("/harness/v1/schedules")
async def list_schedules(request: Request, user_id: AppUser) -> dict:
    try:
        async with _pool(request).acquire(timeout=5) as connection:
            rows = await store.list_schedules(connection, user_id)
    except DB_ERRORS as error:
        log.warning("schedule list failed user_id=%s: %s", user_id, type(error).__name__)
        raise ScheduleApiError(503, "Database unavailable") from error
    return {"schedules": [schedule_item(row) for row in rows]}


@router.patch("/harness/v1/schedules/{schedule_id}")
async def patch_schedule(request: Request, schedule_id: str, user_id: AppUser) -> dict:
    schedule_id = _schedule_id(schedule_id)
    try:
        body = json.loads(await request.body())
    except ValueError as error:
        raise ScheduleApiError(422, 'Body must be {"enabled": true|false}') from error
    if not isinstance(body, dict) or set(body) != {"enabled"} or not isinstance(body["enabled"], bool):
        raise ScheduleApiError(422, 'Body must be {"enabled": true|false}')
    enabled = body["enabled"]
    now = _now(request)
    try:
        async with _pool(request).acquire(timeout=5) as connection, connection.transaction():
            row = await connection.fetchrow(
                "SELECT * FROM harness.schedules WHERE user_id=$1 AND schedule_id=$2 FOR UPDATE", user_id, schedule_id,
            )
            if row is None:
                raise ScheduleApiError(404, "Schedule not found")
            next_at = None
            if enabled and not row["enabled"] and row["next_at"] < now:
                next_at = next_occurrence(row["repeat"], row["next_at"], now)
            row = await store.update_schedule(connection, user_id, schedule_id, enabled=enabled, next_at=next_at)
    except DB_ERRORS as error:
        log.warning("schedule patch failed user_id=%s: %s", user_id, type(error).__name__)
        raise ScheduleApiError(503, "Database unavailable") from error
    log.info("schedule patched user_id=%s schedule_id=%s enabled=%s", user_id, schedule_id, enabled)
    _wake(request)
    return schedule_item(row)


@router.delete("/harness/v1/schedules/{schedule_id}", status_code=204)
async def delete_schedule(request: Request, schedule_id: str, user_id: AppUser) -> Response:
    schedule_id = _schedule_id(schedule_id)
    try:
        async with _pool(request).acquire(timeout=5) as connection:
            deleted = await store.delete_schedule(connection, user_id, schedule_id)
    except DB_ERRORS as error:
        log.warning("schedule delete failed user_id=%s: %s", user_id, type(error).__name__)
        raise ScheduleApiError(503, "Database unavailable") from error
    if not deleted:
        raise ScheduleApiError(404, "Schedule not found")
    log.info("schedule deleted user_id=%s schedule_id=%s", user_id, schedule_id)
    _wake(request)
    return Response(status_code=204)


@router.get("/harness/v1/route")
async def latest_route(request: Request, user_id: AppUser) -> dict:
    """The last route_options comparison of the past ROUTE_KEEP, with each option's line, for the app's map."""
    try:
        async with _pool(request).acquire(timeout=5) as connection:
            route = await store.latest_route(connection, user_id, since=_now(request) - ROUTE_KEEP)
    except DB_ERRORS as error:
        log.warning("route read failed user_id=%s: %s", user_id, type(error).__name__)
        raise ScheduleApiError(503, "Database unavailable") from error
    if route is None:
        raise ScheduleApiError(404, "No route")
    return route


@router.get("/harness/v1/stock")
async def latest_stock(request: Request, user_id: AppUser) -> dict:
    """The stock the user mentioned most recently, with about three months of daily closes, for the app's stock card."""
    try:
        async with _pool(request).acquire(timeout=5) as connection:
            stock = await store.latest_stock(connection, user_id)
    except DB_ERRORS as error:
        log.warning("stock read failed user_id=%s: %s", user_id, type(error).__name__)
        raise ScheduleApiError(503, "Database unavailable") from error
    if stock is None:
        raise ScheduleApiError(404, "No stock")
    chart = getattr(request.app.state, "stock_chart", naver_chart.daily_closes)
    try:
        points = await chart(stock["code"], _now(request))
    except (httpx.HTTPError, ValueError) as error:
        log.warning("stock chart failed code=%s: %s", stock["code"], type(error).__name__)
        points = []
    return {"code": stock["code"], "name": stock["name"], "chart_url": CHART_URL.format(code=stock["code"]),
            "at": format_time(stock["seen_at"]), "points": points}
