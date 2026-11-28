import asyncio
import hmac

import httpx

from app import state

INTERNAL_DENIED = "내부 인증이 필요합니다."


def internal_allowed(headers):
    expected = state.settings.internal_token
    if expected is None:
        return False
    keys = headers.getlist("x-internal-token")
    return len(keys) == 1 and hmac.compare_digest(expected.encode(), keys[0].encode())


class AuthError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


async def user_for_token(authorization):
    if not authorization or not authorization.startswith("Bearer ") or not authorization[7:].strip():
        raise AuthError("unauthorized")
    try:
        async with asyncio.timeout(5):
            response = await state.http.get(
                f"{state.settings.backend_url}/api/me",
                headers={"Authorization": authorization},
            )
        if response.status_code == 401:
            raise AuthError("unauthorized")
        if response.status_code == 200:
            data = response.json()
            user_id = data.get("user_id") if isinstance(data, dict) else None
            if isinstance(user_id, str) and user_id:
                return user_id
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValueError, RecursionError) as exc:
        raise AuthError("auth_unavailable") from exc
    raise AuthError("auth_unavailable")
