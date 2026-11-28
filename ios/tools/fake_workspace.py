# /// script
# requires-python = ">=3.14"
# dependencies = ["fastapi", "uvicorn[standard]"]
# ///
import asyncio
import json
import os
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request as BackendRequest, build_opener

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidHandshake, WebSocketException


KST = timezone(timedelta(hours=9))
APP_TOKEN = os.environ.get("APP_TOKEN")
FAIL = os.environ.get("FAKE_WORKSPACE_FAIL")
BACKEND_ME = "http://127.0.0.1:8002/api/me"
VNC_URL = "ws://127.0.0.1:7900/"
TICKET_LIFETIME = 30
TICKETS_PATH = "/workspace/v1/tickets"
SEAT_PATH = "/workspace/v1/seat"
PROMPT = "\x1b[32mmrskala ~ >\x1b[0m "
INITIAL_OUTPUT = "\r\n".join((
    PROMPT + "ls ~/Documents",
    "강의자료  과제  사진",
    PROMPT + "cat ~/Documents/과제/README.txt",
    "자료구조 과제 3: 12월 1일까지 제출",
    PROMPT + "open https://portal.example.ac.kr",
    PROMPT,
))
app = FastAPI(openapi_url=None)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


backend = build_opener(ProxyHandler({}), NoRedirect())


def authorize(request: Request):
    user_id = request.headers.get("x-user-id", "")
    if not user_id.strip():
        raise HTTPException(400, "X-User-Id 헤더가 필요해요.")
    if APP_TOKEN is not None and request.headers.get("x-app-token") != APP_TOKEN:
        raise HTTPException(401, "앱 토큰을 확인해 주세요.")

    authorization = request.headers.get("authorization", "")
    try:
        with backend.open(BackendRequest(BACKEND_ME, headers={"Authorization": authorization}), timeout=3) as res:
            account = json.load(res) if res.status == 200 else None
    except HTTPError as error:
        error.close()
        raise HTTPException(401, "로그인을 확인해 주세요.") from None
    except OSError:
        raise HTTPException(503, "계정 서버에 연결할 수 없어요.") from None
    except ValueError:
        account = None
    if not isinstance(account, dict) or account.get("user_id") != user_id:
        raise HTTPException(401, "로그인을 확인해 주세요.")
    request.state.user_id = user_id
    return user_id


class TicketRequest(BaseModel):
    purpose: Literal["screen", "terminal"] = Field(alias="for")


@dataclass
class Ticket:
    user_id: str
    purpose: str
    deadline: float
    used: bool = False


tickets = {}
seats = set()


@app.exception_handler(RequestValidationError)
async def invalid_request(_request, _error):
    return JSONResponse({"detail": "for에는 screen 또는 terminal을 보내 주세요."}, status_code=422)


@app.middleware("http")
async def log_request(request, call_next):
    response = await call_next(request)
    if request.url.path == TICKETS_PATH and request.method == "POST":
        purpose = getattr(request.state, "purpose", "-")
        user_id = getattr(request.state, "user_id", "-")
        prefix = getattr(request.state, "ticket_prefix", "-")
        print(f"[workspace] ticket user={user_id} for={purpose} status={response.status_code} ticket={prefix}", flush=True)
    if request.url.path == SEAT_PATH and request.method == "POST":
        user_id = getattr(request.state, "user_id", "-")
        seat = getattr(request.state, "seat", "-")
        print(f"[workspace] seat user={user_id} status={response.status_code} seat={seat}", flush=True)
    return response


@app.post(SEAT_PATH)
async def request_seat(request: Request, user_id: Annotated[str, Depends(authorize)]):
    if FAIL in ("full", "unavailable"):
        raise HTTPException(503, f"workspace_{FAIL}")
    status = "replaced" if user_id in seats else "created"
    seats.add(user_id)
    request.state.seat = status
    return {"status": status}


@app.post(TICKETS_PATH)
async def issue_ticket(request: Request, body: TicketRequest, user_id: Annotated[str, Depends(authorize)]):
    request.state.purpose = body.purpose
    if FAIL == "401":
        raise HTTPException(401, "로그인을 확인해 주세요.")
    if FAIL == "404":
        raise HTTPException(404, "워크스페이스를 찾을 수 없어요.")
    if FAIL in ("starting", "full", "unavailable"):
        raise HTTPException(503, f"workspace_{FAIL}")

    now = time.monotonic()
    for key in [key for key, ticket in tickets.items() if ticket.deadline <= now]:
        del tickets[key]
    ticket = "t_" + secrets.token_hex(8)
    while ticket in tickets:
        ticket = "t_" + secrets.token_hex(8)
    tickets[ticket] = Ticket(user_id, body.purpose, now + TICKET_LIFETIME)
    request.state.ticket_prefix = ticket[:6]
    expiration = datetime.now(KST) + timedelta(seconds=TICKET_LIFETIME)
    return {"ticket": ticket, "expires_at": expiration.isoformat(timespec="milliseconds")}


async def accept_ticket(socket, purpose, subprotocol=None):
    value = socket.query_params.get("ticket")
    ticket = tickets.get(value)
    if not value:
        reason = "missing"
    elif ticket is None:
        reason = "unknown"
    elif ticket.deadline <= time.monotonic():
        reason = "expired"
    elif ticket.purpose != purpose:
        reason = "wrong_purpose"
    elif ticket.used:
        reason = "used"
    else:
        ticket.used = True
        await socket.accept(subprotocol=subprotocol)
        print(f"[workspace] {purpose} open user={ticket.user_id} ticket={value[:6]}", flush=True)
        return True

    prefix = value[:6] if ticket is not None else "-"
    print(f"[workspace] {purpose} reject reason={reason} ticket={prefix}", flush=True)
    await socket.close()
    return False


async def run_until_closed(*coroutines):
    tasks = [asyncio.create_task(coroutine) for coroutine in coroutines]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        return [task.result() for task in done]
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def vnc_connect(protocols):
    return connect(VNC_URL, subprotocols=protocols, proxy=None, open_timeout=3, close_timeout=2, max_size=None)


async def stream_screen(socket, upstream):
    sent = received = 0

    async def to_client():
        nonlocal received
        async for frame in upstream:
            if isinstance(frame, bytes):
                await socket.send_bytes(frame)
                received += len(frame)
        return "upstream"

    async def to_vnc():
        nonlocal sent
        while True:
            frame = await socket.receive()
            if frame["type"] == "websocket.disconnect":
                return "client"
            data = frame.get("bytes")
            if data is not None:
                await upstream.send(data)
                sent += len(data)

    async def totals():
        while True:
            await asyncio.sleep(10)
            print(f"[workspace] screen bytes to_client={received} to_vnc={sent}", flush=True)

    result = await run_until_closed(to_client(), to_vnc(), totals())
    if "client" not in result:
        await socket.close(code=1000)


@app.websocket("/workspace/v1/screen")
async def screen(socket: WebSocket):
    protocol = "binary" if "binary" in socket.scope["subprotocols"] else None
    if not await accept_ticket(socket, "screen", protocol):
        return

    try:
        try:
            upstream = await vnc_connect(["binary"])
        except InvalidHandshake:
            upstream = await vnc_connect(None)
        try:
            await stream_screen(socket, upstream)
        finally:
            await upstream.close()
    except WebSocketDisconnect:
        pass
    except (OSError, TimeoutError, WebSocketException):
        print("[workspace] screen upstream error", flush=True)
        try:
            await socket.close(code=1011)
        except WebSocketDisconnect:
            pass
    finally:
        print("[workspace] screen closed", flush=True)


async def discard_input(socket):
    while (await socket.receive())["type"] != "websocket.disconnect":
        pass


async def terminal_output(socket):
    await socket.send_json({"type": "output", "data": INITIAL_OUTPUT})
    tick = 0
    while True:
        await asyncio.sleep(2)
        tick += 1
        if tick == 100:
            await socket.send_json({"type": "reset"})
            tick = 0
        else:
            await socket.send_json({"type": "output", "data": f"\r\n{PROMPT}echo {tick}\r\n{tick}"})


@app.websocket("/workspace/v1/terminal")
async def terminal(socket: WebSocket):
    if not await accept_ticket(socket, "terminal"):
        return
    try:
        await run_until_closed(discard_input(socket), terminal_output(socket))
    except WebSocketDisconnect:
        pass
    finally:
        print("[workspace] terminal closed", flush=True)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8004, access_log=False, log_level="warning", ws_ping_interval=20)
