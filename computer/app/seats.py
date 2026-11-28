import asyncio
import logging

import httpx

from app import state

logger = logging.getLogger(__name__)
SUPERVISOR_TIMEOUT_S = 15


class SeatError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class Seats:
    def __init__(self):
        self._tokens = {}
        self._starting = {}

    def remember(self, user_id, authorization):
        self._tokens[user_id] = authorization

    def remembered(self, user_id):
        return self._tokens.get(user_id)

    async def provision(self, user_id, authorization):
        settings = state.settings
        if settings.workspace_provision_token is None:
            raise SeatError("workspace_unavailable")
        try:
            async with asyncio.timeout(SUPERVISOR_TIMEOUT_S):
                response = await state.http.post(
                    f"{settings.workspace_supervisor_url}/seats",
                    json={"user_id": user_id, "access_token": authorization[7:].strip()},
                    headers={"X-Provision-Token": settings.workspace_provision_token},
                    timeout=SUPERVISOR_TIMEOUT_S,
                )
            body = response.json() if response.content else {}
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValueError, RecursionError) as exc:
            logger.warning("seat user=%s outcome=workspace_unavailable error=%s", user_id, type(exc).__name__)
            raise SeatError("workspace_unavailable") from exc
        detail = body.get("detail") if isinstance(body, dict) else None
        if response.status_code in (200, 201):
            status = body.get("status") if isinstance(body, dict) else None
            if status not in ("created", "replaced"):
                status = "created" if response.status_code == 201 else "replaced"
            logger.info("seat user=%s status=%s", user_id, status)
            return status
        if response.status_code == 401:
            self._tokens.pop(user_id, None)
        code = "workspace_full" if response.status_code == 503 and detail == "workspace_full" else "workspace_unavailable"
        logger.warning("seat user=%s outcome=%s supervisor_status=%d", user_id, code, response.status_code)
        raise SeatError(code)

    def can_start(self):
        return state.settings.workspace_provision_token is not None

    async def ensure(self, user_id, authorization):
        if state.hub.get(user_id, "workspace") is not None:
            return True
        task = self._starting.get(user_id)
        if task is None:
            task = asyncio.create_task(self._start(user_id, authorization))
            self._starting[user_id] = task
            task.add_done_callback(lambda done: self._finished(user_id, done))
        return await asyncio.shield(task)

    def _finished(self, user_id, task):
        if self._starting.get(user_id) is task:
            del self._starting[user_id]
        if not task.cancelled():
            task.exception()

    async def _start(self, user_id, authorization):
        hub = state.hub
        event = hub.watch(user_id, "workspace")
        try:
            if hub.get(user_id, "workspace") is not None:
                return True
            await self.provision(user_id, authorization)
            try:
                async with asyncio.timeout(state.settings.workspace_start_wait_s):
                    await event.wait()
            except TimeoutError:
                logger.warning("seat user=%s outcome=workspace_starting", user_id)
                return False
            return True
        finally:
            hub.unwatch(user_id, "workspace", event)

    async def ensure_remembered(self, user_id):
        authorization = self.remembered(user_id)
        if authorization is None or not self.can_start():
            return False
        try:
            return await self.ensure(user_id, authorization)
        except SeatError:
            return False
