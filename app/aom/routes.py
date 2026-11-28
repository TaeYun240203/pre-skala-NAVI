import asyncio
import hmac
import json
import logging
import os
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from aom import db
from aom.session import BYTES_PER_SECOND, device_time

log = logging.getLogger("aom")
router = APIRouter()

START_TIMEOUT_S = 5
IDLE_TIMEOUT_S = 60  # 음성도 메시지도 없을 때. pong 검사는 uvicorn ping(20초)이 한다
MAX_TEXT_BYTES = 4096
MAX_BINARY_BYTES = 65536
START_FIELDS = ("v", "token", "user_id", "device_id", "session_id", "started_at", "audio")
AUDIO_V1 = {"encoding": "pcm_s16le", "sample_rate": 16000, "channels": 1}
FRAME_MIN, FRAME_MAX = BYTES_PER_SECOND // 50, BYTES_PER_SECOND // 2  # 0.02~0.5초


@router.get("/aom/health")
async def health():
    try:
        await db.ping()
    except Exception:
        log.exception("health: DB 접속 실패")
        return JSONResponse({"status": "db_error"}, status_code=503)
    return {"status": "ok"}


class Close(Exception):
    """연결을 닫는다. error가 있으면 error 메시지를 먼저 보낸다."""

    def __init__(self, code, error=None, message="", end_reason="error"):
        self.code, self.error, self.message, self.end_reason = code, error, message, end_reason


def parse_time(value) -> datetime:
    t = datetime.fromisoformat(value)
    if t.tzinfo is None:
        raise ValueError("시간대 없음")
    return t


async def receive(ws: WebSocket, timeout: float):
    """(text, bytes) 하나를 받는다. 끊기면 WebSocketDisconnect, 시간 초과면 TimeoutError."""
    msg = await asyncio.wait_for(ws.receive(), timeout)
    if msg["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(msg.get("code", 1000))
    text, data = msg.get("text"), msg.get("bytes")
    # ponytail: 크기 초과 닫는 코드 1009는 앱 담당과 맞출 때까지의 기본값
    if text is not None and len(text.encode()) > MAX_TEXT_BYTES:
        raise Close(1009)
    if data is not None and len(data) > MAX_BINARY_BYTES:
        raise Close(1009)
    return text, data


async def open_session(ws: WebSocket):
    """start를 검사하고 sessions에 넣은 뒤 ready를 보낸다. (session_id, user_id, started_at)"""
    try:
        text, _ = await receive(ws, START_TIMEOUT_S)
    except TimeoutError:
        raise Close(1008, "bad_start", "5초 안에 start가 오지 않았다")
    try:
        msg = json.loads(text)
        if msg.get("type") != "start" or any(f not in msg for f in START_FIELDS):
            raise ValueError
        session_id = uuid.UUID(msg["session_id"])
        started_at = parse_time(msg["started_at"])
    except (TypeError, ValueError, AttributeError):
        raise Close(1008, "bad_start", "첫 메시지가 start가 아니거나 필수 칸이 없다")

    expected = os.environ.get("AOM_WS_TOKEN")
    token = msg["token"]
    if not expected or not isinstance(token, str) or not hmac.compare_digest(token.encode(), expected.encode()):
        raise Close(1008, "unauthorized", "token이 맞지 않는다")

    audio = msg["audio"]
    if not isinstance(audio, dict) or {k: audio.get(k) for k in AUDIO_V1} != AUDIO_V1:
        raise Close(1003, "unsupported_audio", "v1은 pcm_s16le 16000Hz 1채널만 받는다")

    try:
        await db.insert_session(
            session_id, msg["user_id"], msg["device_id"], started_at, datetime.now(timezone.utc)
        )
    except Exception:
        log.exception("sessions 저장 실패")
        raise Close(1011, "internal", "세션을 저장하지 못했다")

    await ws.send_json({"type": "ready", "session_id": str(session_id)})
    return session_id, msg["user_id"], started_at


async def save_location(user_id, session_id, msg: dict) -> None:
    try:
        at = parse_time(msg["at"])
        lat, lng = float(msg["lat"]), float(msg["lng"])
        accuracy_m, speed_mps = msg.get("accuracy_m"), msg.get("speed_mps")
    except (KeyError, TypeError, ValueError):
        raise Close(1003, "invalid_message", "location에 at·lat·lng가 없다")
    try:
        await db.insert_location(user_id, session_id, at, lat, lng, accuracy_m, speed_mps)
    except Exception:
        log.exception("locations 저장 실패")  # 흐름은 이어 간다 (A-8 6.5)


async def close(ws: WebSocket, c: Close) -> None:
    if c.error:
        await ws.send_json({"type": "error", "code": c.error, "message": c.message})
    await ws.close(c.code)


@router.websocket("/aom/v1/stream")
async def stream(ws: WebSocket):
    await ws.accept()
    try:
        session_id, user_id, started_at = await open_session(ws)
    except Close as c:
        await close(ws, c)
        return
    except WebSocketDisconnect:
        return

    nbytes = 0
    ending = None  # 닫을 Close. None이면 앱이 먼저 끊었다
    try:
        while True:
            try:
                text, data = await receive(ws, IDLE_TIMEOUT_S)
            except TimeoutError:
                # ponytail: 닫는 코드 1001은 앱 담당과 맞출 때까지의 기본값
                ending = Close(1001, end_reason="timeout")
                break
            if data is not None:
                if len(data) % 2 or not FRAME_MIN <= len(data) <= FRAME_MAX:
                    log.warning("비정상 프레임 %d바이트 (session %s)", len(data), session_id)
                nbytes += len(data)
                continue
            try:
                msg = json.loads(text)
                kind = msg.get("type")
            except (ValueError, AttributeError):
                kind = None
            if kind == "stop":
                ending = Close(1000, end_reason="stop")
                break
            if kind == "location":
                await save_location(user_id, session_id, msg)
                continue
            raise Close(1003, "invalid_message", "JSON이 아니거나 모르는 type이다")
    except Close as c:
        ending = c
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("세션 처리 오류 (session %s)", session_id)
        ending = Close(1011, "internal", "AOM 쪽 오류")
    finally:
        # 닫기 전에 저장한다: 앱이 닫힘을 받은 뒤엔 세션이 이미 끝나 있다
        try:
            await db.end_session(
                session_id, device_time(started_at, nbytes), ending.end_reason if ending else "error"
            )
        except Exception:
            log.exception("sessions 종료 저장 실패 (session %s)", session_id)

    if ending:
        await close(ws, ending)
