import json
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.requests import ClientDisconnect
from starlette.responses import Response

from . import items, state
from .auth import app_user
from .errors import VaultError

router = APIRouter(prefix="/vault")
_BODY_LIMIT = 65_536


@router.get("/health")
async def health() -> dict[str, bool]:
    return {"ok": True}


def _bad_body() -> VaultError:
    return VaultError(
        "bad_body", 422, "요청 본문은 64 KiB 이내의 JSON 객체여야 합니다."
    )


def _reject_constant(_value: str) -> None:
    raise ValueError


async def _read_body(request: Request) -> dict:
    raw = bytearray()
    try:
        async for chunk in request.stream():
            if len(raw) + len(chunk) > _BODY_LIMIT:
                raise _bad_body()
            raw.extend(chunk)
        # 모르는 칸의 큰 정수도 JSON으로 읽은 뒤 무시할 수 있어야 한다.
        body = json.loads(
            raw.decode("utf-8"), parse_constant=_reject_constant, parse_int=Decimal
        )
    except ValueError, RecursionError, ClientDisconnect:
        raise _bad_body() from None
    if not isinstance(body, dict):
        raise _bad_body()
    return body


@router.get("/v1/items")
async def list_items(user_id: Annotated[str, Depends(app_user)]) -> dict:
    rows = await items.list_items(state.pool, user_id)
    return {"items": [items.to_public(row) for row in rows]}


@router.put("/v1/items")
async def put_item(
    request: Request, user_id: Annotated[str, Depends(app_user)]
) -> dict:
    body = await _read_body(request)
    row = await items.put_item(state.pool, state.settings.vault_key, user_id, body)
    return items.to_public(row)


@router.put("/v1/profile/{field}", status_code=204)
async def put_profile(
    field: str, request: Request, user_id: Annotated[str, Depends(app_user)]
) -> Response:
    body = await _read_body(request)
    await items.put_profile(
        state.pool, state.settings.vault_key, user_id, field, body.get("value")
    )
    return Response(status_code=204)


@router.delete("/v1/items/{id}", status_code=204)
async def delete_item(id: str, user_id: Annotated[str, Depends(app_user)]) -> Response:
    await items.delete_item(state.pool, user_id, id)
    return Response(status_code=204)
