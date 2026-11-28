from asyncio import timeout
from hmac import compare_digest

import httpx
from fastapi import Request

from . import state
from .errors import VaultError


def _unauthorized() -> VaultError:
    return VaultError("unauthorized", 401, "로그인 토큰을 확인해 주세요.")


def _backend_unavailable() -> VaultError:
    return VaultError(
        "backend_unavailable", 503, "백엔드에서 사용자 정보를 확인할 수 없습니다."
    )


async def token_user(request: Request) -> str:
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer "):
        raise _unauthorized()

    try:
        async with timeout(5):
            result = await state.http.get(
                f"{state.settings.backend_url}/api/me",
                headers={b"Authorization": authorization.encode("latin-1")},
                follow_redirects=False,
            )
    except httpx.HTTPError, TimeoutError:
        raise _backend_unavailable() from None

    if result.status_code == 401:
        raise _unauthorized()
    if result.status_code != 200:
        raise _backend_unavailable()
    try:
        body = result.json()
    except ValueError, RecursionError:
        raise _backend_unavailable() from None
    user_id = body.get("user_id") if isinstance(body, dict) else None
    if not isinstance(user_id, str) or not user_id.strip():
        raise _backend_unavailable()
    return user_id


async def app_user(request: Request) -> str:
    user_id = request.headers.get("X-User-Id", "")
    if not user_id.strip():
        raise VaultError("missing_user", 400, "X-User-Id 헤더를 보내 주세요.")
    expected = state.settings.app_token
    if expected is not None and not compare_digest(
        request.headers.get("X-App-Token", "").encode("utf-8"),
        expected.encode("utf-8"),
    ):
        raise VaultError("bad_app_token", 401, "앱 토큰을 확인해 주세요.")
    if user_id != await token_user(request):
        raise VaultError(
            "user_mismatch", 401, "로그인 사용자 정보가 일치하지 않습니다."
        )
    return user_id
