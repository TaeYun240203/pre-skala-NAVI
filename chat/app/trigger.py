import asyncio
import logging

import httpx

from app import state
from app.timeutil import format_at

logger = logging.getLogger(__name__)

RETRY_DELAYS = (1, 2, 4)
TIMEOUT_SECONDS = 5
_tasks: set[asyncio.Task] = set()


def _body(row: dict) -> dict:
    body = {
        "type": "chat",
        "message_id": row["id"],
        "text": row["text"],
        "at": format_at(row["at"]),
        "source": row["source"],
    }
    if row.get("reply_to") is not None:
        body["reply_to"] = row["reply_to"]
    return body


async def _post(
    client: httpx.AsyncClient, url: str, user_id: str, row: dict, internal_token: str | None
) -> bool:
    body = _body(row)
    headers = {"X-User-Id": user_id}
    if internal_token:
        headers["X-Internal-Token"] = internal_token
    last_error = None
    for attempt in range(len(RETRY_DELAYS) + 1):
        if attempt:
            await asyncio.sleep(RETRY_DELAYS[attempt - 1])
        try:
            async with client.stream(
                "POST", url, json=body, headers=headers, timeout=TIMEOUT_SECONDS
            ) as response:
                status = response.status_code
        except httpx.TransportError as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            continue
        if status in (200, 202):
            logger.info("트리거 전달: user=%s message=%s status=%s", user_id, row["id"], status)
            return True
        if status == 503:
            last_error = str(status)
            continue
        logger.warning("트리거 거절됨: user=%s message=%s status=%s", user_id, row["id"], status)
        return False
    logger.warning(
        "트리거 포기: user=%s message=%s last_error=%s", user_id, row["id"], last_error
    )
    return False


async def send_chat_trigger(
    url: str,
    user_id: str,
    row: dict,
    client: httpx.AsyncClient | None = None,
    internal_token: str | None = None,
) -> bool:
    if client is not None:
        return await _post(client, url, user_id, row, internal_token)
    async with httpx.AsyncClient() as own_client:
        return await _post(own_client, url, user_id, row, internal_token)


def schedule_trigger(user_id: str, row: dict) -> None:
    url = state.settings.harness_trigger_url
    if not url:
        logger.info("트리거 주소가 없어 건너뜀: user=%s message=%s", user_id, row["id"])
        return
    task = asyncio.create_task(
        send_chat_trigger(url, user_id, row, internal_token=state.settings.internal_token)
    )
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
