import asyncio
import json
import logging

import anyio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app import state
from app.auth import AuthError, user_for_token
from app.hub import Conn

router = APIRouter()
logger = logging.getLogger(__name__)
HELLO_TIMEOUT_S = 10
REJECTIONS = {
    "unauthorized": (1008, "유효한 로그인 토큰이 필요합니다."),
    "auth_unavailable": (1011, "백엔드에서 로그인 정보를 확인할 수 없습니다."),
    "bad_hello": (1008, "실행기의 첫 메시지를 확인할 수 없습니다."),
    "already_connected": (1008, "같은 대상의 실행기가 이미 연결되어 있습니다."),
    "bad_stream": (1008, "요청한 화면 연결을 찾을 수 없습니다."),
}


def json_object(frame):
    raw = frame.get("text")
    if not isinstance(raw, str):
        return None
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def valid_hello(message):
    if not message or message.get("type") != "hello" or message.get("target") not in ("local", "workspace"):
        return False
    screen = message.get("screen")
    return isinstance(screen, dict) and all(
        type(screen.get(axis)) is int and 1 <= screen[axis] <= 10_000
        for axis in ("width", "height")
    )


async def reject(websocket, code, user_id=None, target=None):
    logger.warning("rejected user=%s target=%s code=%s", user_id, target, code)
    close_code, message = REJECTIONS[code]
    try:
        await websocket.send_json({"type": "error", "code": code, "message": message})
        await websocket.close(close_code)
    except (WebSocketDisconnect, RuntimeError, anyio.ClosedResourceError, anyio.BrokenResourceError):
        pass


@router.websocket("/computer/v1/connect")
async def connect_executor(websocket: WebSocket):
    await websocket.accept()
    try:
        user_id = await user_for_token(websocket.headers.get("Authorization"))
    except AuthError as exc:
        await reject(websocket, exc.code)
        return

    hub = state.hub
    conn = None
    try:
        try:
            async with asyncio.timeout(HELLO_TIMEOUT_S):
                frame = await websocket.receive()
        except TimeoutError:
            await reject(websocket, "bad_hello", user_id)
            return
        if frame["type"] == "websocket.disconnect":
            return
        hello = json_object(frame)
        if not valid_hello(hello):
            await reject(websocket, "bad_hello", user_id)
            return
        target = hello["target"]
        screen = hello["screen"]
        candidate = Conn(user_id, target, screen["width"], screen["height"], websocket.send_json,
                         terminal_input=target == "workspace" and hello.get("terminal_input") is True)
        if not hub.add(candidate):
            await reject(websocket, "already_connected", user_id, target)
            return
        conn = candidate
        await websocket.send_json({"type": "ready", "user_id": user_id})
        logger.info("connected user=%s target=%s", user_id, target)
        while True:
            frame = await websocket.receive()
            if frame["type"] == "websocket.disconnect":
                break
            message = json_object(frame)
            if message and message.get("type") == "result" and isinstance(message.get("id"), str):
                hub.deliver(conn, message)
    except (WebSocketDisconnect, RuntimeError, anyio.ClosedResourceError, anyio.BrokenResourceError):
        pass
    finally:
        if conn is not None:
            hub.remove(conn)
            logger.info("disconnected user=%s target=%s", conn.user_id, conn.target)
