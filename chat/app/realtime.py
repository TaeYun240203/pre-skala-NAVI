from starlette.websockets import WebSocketDisconnect

from app import state
from app.messages import to_app_json


class Hub:
    def __init__(self):
        self._connections: dict[str, set] = {}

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
