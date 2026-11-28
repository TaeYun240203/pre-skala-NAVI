import json
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from . import access, state
from .auth import token_user
from .errors import VaultError

router = APIRouter(prefix="/vault")
_BODY_LIMIT = 65_536


async def _resolve_user(request: Request) -> str:
    status = 500
    try:
        user_id = await token_user(request)
        status = 200
        return user_id
    except VaultError as error:
        status = error.status_code
        raise
    finally:
        if status != 200:
            access.log_resolve(None, None, None, status)


def _reject_constant(_constant: str) -> None:
    raise ValueError


async def _read_body(request: Request) -> dict:
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > _BODY_LIMIT:
                raise ValueError
            body.extend(chunk)
        parsed = json.loads(body.decode("utf-8"), parse_constant=_reject_constant)
        if isinstance(parsed, dict):
            return parsed
    except ValueError, RecursionError:
        pass
    raise VaultError(
        "bad_argument", 422, "요청 본문을 64KiB 이내의 JSON 객체로 보내 주세요."
    )


@router.post("/v1/resolve")
async def resolve(
    request: Request, user_id: Annotated[str, Depends(_resolve_user)]
) -> JSONResponse:
    origin = placeholders = None
    status = 500
    try:
        body = await _read_body(request)
        origin, placeholders = body.get("origin"), body.get("placeholders")
        values = await access.resolve(
            state.pool, user_id, origin, placeholders, datetime.now(UTC)
        )
        response = JSONResponse({"values": values})
        status = 200
        return response
    except VaultError as error:
        status = error.status_code
        raise
    finally:
        access.log_resolve(user_id, origin, placeholders, status)
