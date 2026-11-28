import hmac
import logging
import re

import httpx
from fastapi import HTTPException
from starlette.requests import HTTPConnection

from app import state

logger = logging.getLogger(__name__)

USER_ID = re.compile(r"u_[1-9][0-9]{0,18}")
ACCOUNT_TIMEOUT_SECONDS = 5


def valid_user_id(value: str | None) -> bool:
    return value is not None and USER_ID.fullmatch(value) is not None


def _check_app_token(connection: HTTPConnection) -> None:
    token = state.settings.app_token
    if token is None:
        return
    given = connection.headers.get("x-app-token")
    if given is None or not hmac.compare_digest(given.encode(), token.encode()):
        raise HTTPException(401, "X-App-Token 값이 빠졌거나 맞지 않는다")


async def _account_user_id(connection: HTTPConnection, backend_url: str) -> str:
    authorization = connection.headers.getlist("authorization")
    if len(authorization) != 1:
        raise HTTPException(401, "Authorization: Bearer <access_token> 헤더가 있어야 한다")
    scheme, _, token = authorization[0].partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(401, "Authorization: Bearer <access_token> 헤더가 있어야 한다")
    try:
        response = await state.http.get(
            backend_url.rstrip("/") + "/api/me",
            headers={"Authorization": authorization[0]},
            timeout=ACCOUNT_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        logger.warning("계정 서비스 /api/me 연결 실패: %s", type(exc).__name__)
        raise HTTPException(503, "계정 서비스에 닿지 않는다") from None
    if response.status_code == 401:
        raise HTTPException(401, "access_token이 거절됐다")
    if response.status_code != 200:
        logger.warning("계정 서비스 /api/me 응답: %s", response.status_code)
        raise HTTPException(503, "계정 서비스에 닿지 않는다")
    try:
        body = response.json()
    except ValueError:
        raise HTTPException(503, "계정 서비스에 닿지 않는다") from None
    user_id = body.get("user_id") if isinstance(body, dict) else None
    if not isinstance(user_id, str) or not valid_user_id(user_id):
        raise HTTPException(401, "access_token으로 유저를 알 수 없다")
    return user_id


async def current_user_id(connection: HTTPConnection) -> str:
    _check_app_token(connection)
    backend_url = state.settings.backend_url
    if backend_url:
        return await _account_user_id(connection, backend_url)
    user_id = connection.headers.get("x-user-id")
    if not valid_user_id(user_id):
        raise HTTPException(400, "X-User-Id 헤더에 u_1 꼴의 유저 아이디가 있어야 한다")
    return user_id
