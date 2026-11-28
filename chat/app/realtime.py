import asyncio
import time
from typing import Literal

from pydantic import BaseModel
from starlette.websockets import WebSocketDisconnect

from app import state
from app.messages import to_app_json

NaviState = Literal["idle", "listening", "thinking", "weighing", "working", "waiting", "success", "needs_input", "error"]
SUCCESS_SECONDS = 5.0


class NaviSnapshot(BaseModel):
    state: NaviState
    revision: int


class Hub:
    def __init__(self):
        self._connections: dict[str, set] = {}
        self._revision = time.time_ns() // 1_000_000
        self._initial = NaviSnapshot(state="idle", revision=self._revision)
        self._navi: dict[str, NaviSnapshot] = {}

    def navi(self, user_id: str) -> NaviSnapshot:
        return self._navi.get(user_id, self._initial)

    async def set_navi(self, user_id: str, value: NaviState) -> NaviSnapshot:
        current = self.navi(user_id)
        if current.state == value:
            return current
        self._revision = max(self._revision + 1, time.time_ns() // 1_000_000)
        snapshot = NaviSnapshot(state=value, revision=self._revision)
        self._navi[user_id] = snapshot
        if value == "success":
            asyncio.get_running_loop().call_later(SUCCESS_SECONDS, self._expire_success, user_id, snapshot.revision)
        await self.broadcast(user_id, {"type": "navi_state", **snapshot.model_dump()})
        return snapshot

    def _expire_success(self, user_id: str, revision: int) -> None:
        async def expire():
            if self.navi(user_id).revision == revision:
                await self.set_navi(user_id, "idle")
        asyncio.create_task(expire())

    def add(self, user_id: str, websocket) -> None:
        self._connections.setdefault(user_id, set()).add(websocket)

    def remove(self, user_id: str, websocket) -> None:
        sockets = self._connections.get(user_id)
        if sockets is None:
            return
        sockets.discard(websocket)
        if not sockets:
            del self._connections[user_id]

    async def broadcast(self, user_id: str, payload: dict) -> None:
        for websocket in list(self._connections.get(user_id, ())):
            try:
                await websocket.send_json(payload)
            except (WebSocketDisconnect, RuntimeError):
                self.remove(user_id, websocket)


async def deliver(user_id: str, row: dict) -> None:
    await state.hub.broadcast(user_id, {"type": "message", "message": to_app_json(row)})
