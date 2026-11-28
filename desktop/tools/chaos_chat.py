# /// script
# requires-python = ">=3.11"
# dependencies = ["fastapi", "uvicorn[standard]"]
# ///

import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import os
import random

from fastapi import FastAPI, Header, HTTPException, Query, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
import uvicorn


class ChatPeer:
    def __init__(self, seed):
        self.random = random.Random(seed)
        self.messages = defaultdict(list)
        self.sockets = defaultdict(set)
        self.step = 0
        self.started = False
        self.done = False

    def append(self, user, text, role="agent", reply_to=None):
        rows = self.messages[user]
        message = {
            "id": len(rows) + 1, "role": role, "kind": "reply" if role == "agent" else None,
            "source": None if role == "agent" else ("button" if reply_to else "typed"),
            "reply_to": reply_to, "text": text, "buttons": [], "notify": "silent" if role == "agent" else None,
            "at": datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="milliseconds"),
        }
        rows.append(message)
        return message

    @staticmethod
    def frame(message):
        return {"type": "message", "message": message}

    async def broadcast(self, user, message):
        for socket in tuple(self.sockets[user]):
            try:
                await socket.send_json(self.frame(message))
            except (WebSocketDisconnect, RuntimeError, OSError):
                self.sockets[user].discard(socket)

    def http_fault(self):
        return self.started and not self.done and self.random.random() < 0.30

    async def step_socket(self, socket, user):
        await asyncio.sleep(self.random.uniform(0.05, 0.5))
        self.step += 1
        number = self.random.choices(range(1, 12), weights=[2] * 10 + [1])[0]
        print(f"[chaos-chat] step {self.step} kind {number}", flush=True)
        rows = self.messages[user]
        if number == 1:
            last_id = len(rows)
            await socket.send_json({"type": "ready", "last_id": self.random.choice([0, last_id, last_id + 3])})
        elif number == 2:
            await socket.send_json(self.frame(self.append(user, "A new entry")))
        elif number == 3:
            for _ in range(self.random.randint(2, 5) - 1):
                self.append(user, "An entry available in history")
            await socket.send_json(self.frame(self.append(user, "An entry after a gap")))
        elif number == 4:
            if rows:
                await socket.send_json(self.frame(self.random.choice(rows)))
        elif number == 5:
            older = self.append(user, "Earlier entry")
            newer = self.append(user, "Later entry")
            await socket.send_json(self.frame(newer))
            await socket.send_json(self.frame(older))
        elif number == 6:
            base = dict(rows[-1]) if rows else {"id": 1, "role": "agent", "text": "test", "at": "now"}
            field = self.random.choice(["id", "text", "buttons"])
            if field == "text":
                base.pop("text", None)
            else:
                base[field] = "bad field"
            await socket.send_json(self.frame(base))
        elif number == 7:
            await socket.send_text("unterminated {")
        elif number == 8:
            await socket.send_bytes(self.random.randbytes(self.random.randint(1, 64)))
        elif number == 9:
            await socket.send_text("x" * 2_000_000)
        elif number == 10:
            await socket.send_json({"type": "new_frame"})
        else:
            await socket.close(code=self.random.choice([1000, 1001, 1011]))
            return False
        return True


def create_app(seed):
    app = FastAPI()
    peer = ChatPeer(seed)

    @app.get("/chat/v1/messages")
    async def history(x_user_id: str | None = Header(None), limit: int = Query(50, ge=1, le=100),
                      before: int | None = None, after: int | None = None):
        if not x_user_id:
            raise HTTPException(400, "Missing X-User-Id")
        if before is not None and after is not None:
            raise HTTPException(422, "Use one history cursor")
        rows = peer.messages[x_user_id]
        if after is not None:
            page = [row for row in rows if row["id"] > after][:limit]
        elif before is not None:
            page = [row for row in rows if row["id"] < before][-limit:]
        else:
            page = rows[-limit:]
        if peer.http_fault():
            fault = peer.random.randint(12, 14)
            if fault == 12:
                raise HTTPException(500, "History temporarily unavailable")
            if fault == 13:
                return Response('{"messages":[', media_type="application/json")
            page = list(reversed(page))
            page = page + page[:2]
        return {"messages": page}

    @app.post("/chat/v1/messages", status_code=201)
    async def post(body: dict, x_user_id: str | None = Header(None)):
        if not x_user_id:
            raise HTTPException(400, "Missing X-User-Id")
        if peer.http_fault():
            fault = peer.random.choice([500, 409, 422, None])
            if fault is not None:
                raise HTTPException(fault, "Test response")
            await asyncio.sleep(12)
        text = body.get("text")
        if not isinstance(text, str):
            raise HTTPException(422, "text must be a string")
        message = peer.append(x_user_id, text, "user", body.get("reply_to"))
        await peer.broadcast(x_user_id, message)
        return JSONResponse({"message": message}, status_code=201)

    @app.websocket("/chat/v1/stream")
    async def stream(socket: WebSocket):
        user = socket.headers.get("x-user-id")
        if not user:
            await socket.close(code=1008)
            return
        await socket.accept()
        peer.sockets[user].add(socket)
        try:
            await socket.send_json({"type": "ready", "last_id": len(peer.messages[user])})
            peer.started = True
            if not peer.done:
                while peer.step < 60:
                    if not await peer.step_socket(socket, user):
                        return
                peer.done = True
                message = peer.append(user, "The connection recovered")
                await peer.broadcast(user, message)
                print(f"[chaos-chat] done last_id={message['id']}", flush=True)
            while (await socket.receive())["type"] != "websocket.disconnect":
                pass
        except (WebSocketDisconnect, RuntimeError, OSError):
            pass
        finally:
            peer.sockets[user].discard(socket)

    return app


if __name__ == "__main__":
    seed = os.environ.get("CHAOS_SEED")
    try:
        seed = int(seed) if seed is not None else None
    except ValueError:
        seed = None
    if seed is None:
        raise SystemExit("Usage: CHAOS_SEED=1 uv run tools/chaos_chat.py")
    uvicorn.run(create_app(seed), host="127.0.0.1", port=8010, log_level="warning", access_log=False)
