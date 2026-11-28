import asyncio
import codecs
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import anyio
from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect

from app import state
from app.auth import AuthError, user_for_token
from app.connect import reject
from app.seats import SeatError

router = APIRouter()
STREAM_WAIT_S = 10
TICKET_SECONDS = 30
CHUNK_SIZE = 16_000
RECENT_LIMIT = 64_000
KST = timezone(timedelta(hours=9))
SOCKET_CLOSED = (WebSocketDisconnect, RuntimeError, anyio.ClosedResourceError, anyio.BrokenResourceError)


def _expires_at():
    return (datetime.now(KST) + timedelta(seconds=TICKET_SECONDS)).isoformat(timespec="milliseconds")


def _chunks(text):
    for offset in range(0, len(text), CHUNK_SIZE):
        yield text[offset:offset + CHUNK_SIZE]


@dataclass
class PendingStream:
    user_id: str
    socket: asyncio.Future
    finished: asyncio.Event


class Viewer:
    def __init__(self):
        self._tickets = {}
        self._feeds = {}
        self.streams = {}

    def issue(self, user_id, purpose):
        now = time.monotonic()
        self._tickets = {key: value for key, value in self._tickets.items() if value[2] > now}
        ticket = secrets.token_urlsafe(32)
        self._tickets[ticket] = (user_id, purpose, now + TICKET_SECONDS)
        return {"ticket": ticket, "expires_at": _expires_at()}

    def take(self, ticket, purpose):
        entry = self._tickets.pop(ticket, None)
        if entry is None:
            return None
        user_id, issued_for, expires = entry
        if issued_for == purpose and time.monotonic() < expires:
            return user_id
        return None

    def feed(self, user_id):
        if user_id not in self._feeds:
            self._feeds[user_id] = TerminalFeed()
        return self._feeds[user_id]


class TerminalFeed:
    def __init__(self):
        self._recent = ""
        self._subscribers = set()

    def command(self, command):
        self.write(f"$ {command}\n")

    def result(self, result):
        parts = []
        for field in ("stdout", "stderr"):
            text = result[field]
            if text:
                parts.append(text if text.endswith("\n") else text + "\n")
        if result["timed_out"]:
            parts.append("[timeout]\n")
        elif result["exit_code"]:
            parts.append(f"[exit {result['exit_code']}]\n")
        self.write("".join(parts))

    def error(self, code):
        self.write(f"[error {code}]\n")

    def write(self, text):
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
        self._recent = (self._recent + text)[-RECENT_LIMIT:]
        for part in _chunks(text):
            for queue in self._subscribers:
                queue.put_nowait(part)

    def replay(self):
        return list(_chunks(self._recent))

    def subscribe(self):
        queue = asyncio.Queue()
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue):
        self._subscribers.discard(queue)


async def _confirmed_user(request):
    user_id = request.headers.get("X-User-Id", "")
    if not user_id.strip():
        raise HTTPException(400, "X-User-Id 헤더를 보내 주세요.")
    app_token = state.settings.app_token
    if app_token and not hmac.compare_digest(
        app_token.encode(), request.headers.get("X-App-Token", "").encode()
    ):
        raise HTTPException(401, "앱 인증 토큰이 올바르지 않습니다.")
    try:
        confirmed_user = await user_for_token(request.headers.get("Authorization"))
    except AuthError as exc:
        if exc.code == "unauthorized":
            raise HTTPException(401, "로그인 토큰이 올바르지 않습니다.") from exc
        raise HTTPException(503, "현재 로그인 정보를 확인할 수 없습니다.") from exc
    if confirmed_user != user_id:
        raise HTTPException(401, "로그인한 사용자와 요청한 사용자가 일치하지 않습니다.")
    authorization = request.headers["Authorization"]
    state.seats.remember(user_id, authorization)
    return user_id, authorization


@router.post("/workspace/v1/seat")
async def request_seat(request: Request):
    user_id, authorization = await _confirmed_user(request)
    if state.hub.get(user_id, "workspace") is not None:
        return {"status": "connected"}
    try:
        return {"status": await state.seats.provision(user_id, authorization)}
    except SeatError as exc:
        raise HTTPException(503, exc.code) from exc


@router.get("/workspace/v1/status")
async def computer_status(request: Request):
    """앱의 연동 화면이 내 컴퓨터(local)와 클라우드 컴퓨터(workspace) 실행기가 붙어 있는지 본다."""
    user_id, _ = await _confirmed_user(request)
    return {target: {"connected": value["connected"]} for target, value in state.hub.status(user_id).items()}


@router.post("/workspace/v1/tickets")
async def issue_ticket(request: Request):
    user_id, authorization = await _confirmed_user(request)
    try:
        body = await request.json()
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, "표 요청의 JSON 본문을 읽을 수 없습니다.") from exc
    purpose = body.get("for") if isinstance(body, dict) else None
    if purpose not in ("screen", "terminal", "terminal_input"):
        raise HTTPException(422, "지원하지 않는 스트림 종류입니다.")
    if state.hub.get(user_id, "workspace") is None:
        if not state.seats.can_start():
            raise HTTPException(404, "이 사용자의 워크스페이스가 연결되어 있지 않습니다.")
        try:
            connected = await state.seats.ensure(user_id, authorization)
        except SeatError as exc:
            raise HTTPException(503, exc.code) from exc
        if not connected:
            raise HTTPException(503, "workspace_starting")
    if purpose == "terminal_input":
        conn = state.hub.get(user_id, "workspace")
        if not conn or not conn.terminal_input:
            raise HTTPException(422, "이 실행기는 터미널 입력을 지원하지 않습니다.")
    return state.viewer.issue(user_id, purpose)


def _take_ticket(websocket, purpose):
    ticket = websocket.query_params.get("ticket")
    # Uvicorn logs the handshake URI when accept or close runs.
    websocket.scope["query_string"] = b""
    return state.viewer.take(ticket, purpose)


async def _close(websocket, code=1000):
    try:
        await websocket.close(code)
    except SOCKET_CLOSED:
        pass


async def _read_frames(source, destination=None):
    while True:
        frame = await source.receive()
        if frame["type"] == "websocket.disconnect":
            return
        data = frame.get("bytes")
        if destination is not None and data is not None:
            await destination.send_bytes(data)


async def _join_directions(first, second):
    tasks = [asyncio.create_task(first), asyncio.create_task(second)]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except SOCKET_CLOSED:
        pass
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        with anyio.CancelScope(shield=True):
            await asyncio.gather(*tasks, return_exceptions=True)


@router.websocket("/workspace/v1/screen")
async def screen(websocket: WebSocket):
    user_id = _take_ticket(websocket, "screen")
    if user_id is None:
        await _close(websocket, 1008)
        return
    subprotocol = "binary" if "binary" in websocket.scope["subprotocols"] else None
    await websocket.accept(subprotocol=subprotocol)
    await _bridge_stream(websocket, user_id, "screen", _screen_io)


async def _screen_io(panel, remote):
    await _join_directions(_read_frames(panel, remote), _read_frames(remote, panel))


async def _bridge_stream(websocket, user_id, kind, transfer):
    conn = state.hub.get(user_id, "workspace")
    if conn is None or (kind == "terminal" and not conn.terminal_input):
        await _close(websocket, 1011)
        return

    viewer = state.viewer
    stream_id = "st_" + secrets.token_urlsafe(24)
    pending = PendingStream(user_id, asyncio.get_running_loop().create_future(), asyncio.Event())
    viewer.streams[stream_id] = pending
    code = 1011
    try:
        async with asyncio.timeout(STREAM_WAIT_S):
            await conn.send({"type": "stream", "id": stream_id, "kind": kind})
            remote = await pending.socket
        code = 1000
        await transfer(websocket, remote)
    except (TimeoutError, *SOCKET_CLOSED):
        pass
    finally:
        viewer.streams.pop(stream_id, None)
        try:
            with anyio.move_on_after(1, shield=True):
                if pending.socket.done() and not pending.socket.cancelled():
                    await asyncio.gather(_close(websocket, code), _close(pending.socket.result()))
                else:
                    pending.socket.cancel()
                    await _close(websocket, code)
        finally:
            pending.finished.set()


@router.websocket("/computer/v1/stream")
async def stream(websocket: WebSocket):
    await websocket.accept()
    try:
        user_id = await user_for_token(websocket.headers.get("Authorization"))
    except AuthError as exc:
        await reject(websocket, exc.code)
        return
    pending = state.viewer.streams.get(websocket.query_params.get("id"))
    if pending is None or pending.user_id != user_id or pending.socket.done():
        await reject(websocket, "bad_stream", user_id)
        return
    pending.socket.set_result(websocket)
    with anyio.CancelScope(shield=True):
        await pending.finished.wait()


async def _send_output(websocket, chunk):
    await websocket.send_json({"type": "output", "data": chunk})


@router.websocket("/workspace/v1/terminal")
async def terminal(websocket: WebSocket):
    interactive = websocket.query_params.get("interactive") == "1"
    user_id = _take_ticket(websocket, "terminal_input" if interactive else "terminal")
    if user_id is None:
        await _close(websocket, 1008)
        return
    await websocket.accept()
    if interactive:
        async def transfer(panel, remote):
            await _interactive_io(panel, remote, state.viewer.feed(user_id))
        await _bridge_stream(websocket, user_id, "terminal", transfer)
        return
    feed = state.viewer.feed(user_id)
    queue = feed.subscribe()
    recent = feed.replay()

    async def send_output():
        for part in recent:
            await _send_output(websocket, part)
        while True:
            await _send_output(websocket, await queue.get())

    try:
        await _join_directions(_read_frames(websocket), send_output())
    finally:
        feed.unsubscribe(queue)

async def _interactive_io(panel, remote, feed):
    # The bridge acknowledges only after it has created the user's PTY.
    async with asyncio.timeout(STREAM_WAIT_S):
        frame = await remote.receive()
        if frame.get("text") != "ready":
            return
    queue = feed.subscribe()
    try:
        for part in feed.replay():
            await _send_output(panel, part)
        await panel.send_json({"type": "ready", "input": True})

        async def input_to_seat():
            while True:
                frame = await panel.receive()
                if frame["type"] == "websocket.disconnect":
                    return
                raw = frame.get("text")
                if not isinstance(raw, str) or len(raw) > 100_000:
                    await _close(panel, 1009)
                    return
                try:
                    msg = json.loads(raw)
                    if isinstance(msg, dict):
                        kind = msg.get("type")
                        if kind == "input" and isinstance(msg.get("data"), str):
                            data = msg["data"].encode("utf-8")
                            if len(data) > 16_384:
                                await _close(panel, 1009)
                                return
                            await remote.send_bytes(data)
                            continue
                        if kind == "resize" and all(type(msg.get(k)) is int and 1 <= msg[k] <= 500 for k in ("cols", "rows")):
                            await remote.send_text(f"{msg['cols']} {msg['rows']}")
                            continue
                except (ValueError, RecursionError):
                    pass
                await _close(panel, 1008)
                return

        async def pty_to_panel():
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            while True:
                frame = await remote.receive()
                if frame["type"] == "websocket.disconnect":
                    return
                data = frame.get("bytes")
                if not isinstance(data, bytes) or len(data) > 65_536:
                    return
                if text := decoder.decode(data):
                    await _send_output(panel, text)

        async def agent_to_panel():
            while True:
                await _send_output(panel, await queue.get())

        await _join_directions(input_to_seat(), _join_directions(pty_to_panel(), agent_to_panel()))
    finally:
        feed.unsubscribe(queue)
