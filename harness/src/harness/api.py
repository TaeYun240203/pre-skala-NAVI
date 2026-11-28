"""In-cluster trigger entry `POST /harness/v1/triggers` (C §3.1, §3.2, §3.6)."""

import hmac
import logging
import re
from typing import Annotated

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from harness import scheduler, store
from harness.domain import TRIGGER_BODY, source_key, storable_json

log = logging.getLogger("harness.triggers")
router = APIRouter()
USER_ID = re.compile(r"u_[1-9][0-9]{0,18}")
DB_ERRORS = (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError)


def internal_user_id(request: Request) -> str:
    """Refuse public (CloudFront) requests and any without the one right X-Internal-Token
    (none is right while `INTERNAL_TOKEN` is unset), then trust the X-User-Id header."""
    if "x-amz-cf-id" in request.headers:
        raise HTTPException(404, "Not Found")
    expected = request.app.state.settings.internal_token
    tokens = request.headers.getlist("x-internal-token")
    if not expected or len(tokens) != 1 or not hmac.compare_digest(tokens[0].encode(), expected.encode()):
        raise HTTPException(401, "internal token required")
    user_ids = request.headers.getlist("x-user-id")
    if not user_ids:
        raise HTTPException(400, "X-User-Id header is required")
    if len(user_ids) != 1 or not USER_ID.fullmatch(user_ids[0]):
        raise HTTPException(400, "X-User-Id must be one value like u_1")
    return user_ids[0]


def _describe(error: ValidationError) -> str:
    return "; ".join(
        ".".join(str(part) for part in item["loc"]) + ": " + item["msg"] if item["loc"] else item["msg"]
        for item in error.errors(include_input=False, include_url=False)
    )


@router.post("/harness/v1/triggers")
async def post_trigger(request: Request, user_id: Annotated[str, Depends(internal_user_id)]) -> JSONResponse:
    raw = await request.body()
    try:
        trigger = TRIGGER_BODY.validate_json(raw)
    except ValidationError as error:
        raise HTTPException(422, _describe(error)) from error
    try:
        body = storable_json(raw)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    state = request.app.state
    if not state.recovery_complete:
        raise HTTPException(503, "Harness is not ready")
    try:
        async with state.pool.acquire(timeout=5) as connection:
            trigger_id, duplicate = await store.admit_trigger(
                connection, user_id, trigger.type, source_key(trigger), body
            )
            finished = duplicate and await connection.fetchval(
                "SELECT outcome IS NOT NULL FROM harness.triggers WHERE user_id=$1 AND trigger_id=$2",
                user_id, trigger_id,
            )
            seeded = state.settings.briefings and await scheduler.seed_briefings(connection, user_id, state.clock())
    except asyncpg.DataError as error:
        log.warning("trigger rejected by storage user_id=%s: %s", user_id, type(error).__name__)
        raise HTTPException(422, "Body cannot be stored") from error
    except DB_ERRORS as error:
        log.warning("trigger admission failed user_id=%s: %s", user_id, type(error).__name__)
        raise HTTPException(503, "Database unavailable") from error
    log.info("trigger user_id=%s trigger_id=%s type=%s duplicate=%s", user_id, trigger_id, trigger.type, duplicate)
    if seeded:
        state.wake_scheduler()
    if not finished:
        await state.enqueue(user_id, trigger_id)
    return JSONResponse(
        {"trigger_id": trigger_id, "duplicate": duplicate}, status_code=200 if duplicate else 202
    )
