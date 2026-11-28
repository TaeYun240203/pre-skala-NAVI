import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Header, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from aom import db, detect, geo, stt, trigger, wake
from aom.session import BYTES_PER_SECOND, device_time, received_at

log = logging.getLogger("aom")
_warm_task = None


async def start_warm():
    global _warm_task
    _warm_task = asyncio.create_task(detect.warm())  # 뜨는 것을 막지 않는다


# ponytail: on_startup는 Starlette 1.0에서 빠진다. 고정 버전이라 그대로, 올리면 main.py lifespan과 맞출 것
router = APIRouter(on_startup=[start_warm])

START_TIMEOUT_S = 5
IDLE_TIMEOUT_S = 60  # 음성도 메시지도 없을 때. pong 검사는 uvicorn ping(20초)이 한다
STT_DRAIN_S = 10  # 끝낼 때 STT 남은 문장을 기다리는 한도
TRIGGER_DRAIN_S = 30  # 끝낼 때 남은 트리거를 기다리는 한도 (5초 × 4번 + 1·2·4초 = 27초)
MAX_TEXT_BYTES = 4096
MAX_BINARY_BYTES = 65536
START_FIELDS = ("v", "token", "user_id", "device_id", "session_id", "started_at", "audio")
AUDIO_V1 = {"encoding": "pcm_s16le", "sample_rate": 16000, "channels": 1}
FRAME_MIN, FRAME_MAX = BYTES_PER_SECOND // 50, BYTES_PER_SECOND // 2  # 0.02~0.5초

# 관리자 비밀번호의 SHA-256 hex. 비어 있으면 관리자 입구는 모두 거절한다 (현장 결정 Q3)
ADMIN_PASSWORD_SHA256 = "9679874d44e15ba701cae9ed2f8c5111a3a59b00b3cc6fd83dfcb4323f9480d1"
CONFIG_KEYS = ("SONIOX_API_KEY", "OPENAI_API_KEY", "NCP_MAPS_KEY_ID", "NCP_MAPS_KEY")


def token_ok(token) -> bool:
    expected = os.environ.get("AOM_WS_TOKEN")
    return bool(expected) and isinstance(token, str) and hmac.compare_digest(token.encode(), expected.encode())


@router.get("/aom/health")
async def health():
    try:
        await db.ping()
    except Exception:
        log.exception("health: DB 접속 실패")
        return JSONResponse({"status": "db_error"}, status_code=503)
    return {"status": "ok"}


class ConfigIn(BaseModel):
    password: str
    key: str
    value: str


@router.post("/aom/admin/config", status_code=204)
async def admin_config(body: ConfigIn):
    digest = hashlib.sha256(body.password.encode()).hexdigest()
    if not ADMIN_PASSWORD_SHA256 or not hmac.compare_digest(digest, ADMIN_PASSWORD_SHA256):
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    if body.key not in CONFIG_KEYS:
        return JSONResponse({"detail": "unknown key"}, status_code=400)
    await db.set_config(body.key, body.value)
    return Response(status_code=204)


class Close(Exception):
    """연결을 닫는다. error가 있으면 error 메시지를 먼저 보낸다."""

    def __init__(self, code, error=None, message="", end_reason="error"):
        self.code, self.error, self.message, self.end_reason = code, error, message, end_reason


@dataclass
class Session:
    session_id: uuid.UUID
    user_id: str
    device_id: str
    started_at: datetime
    stt: object  # stt.SonioxStream 또는 시험용 가짜
    detector: detect.Detector
    # (누적 바이트, 받은 서버 시각). 발화 끝 t0를 짚는다(A-8 5.2). 0.1초 프레임이면 약 5분
    frames: deque = field(default_factory=lambda: deque(maxlen=3000))
    triggers: set = field(default_factory=set)  # 보내는 중인 트리거 task
    listener: wake.Listener = field(default_factory=wake.Listener)
    geo_task: asyncio.Task | None = None
    geo_tried: tuple | None = None  # 마지막으로 주소를 찾아 본 (lat, lng). 100m 안에서는 다시 찾지 않는다


def parse_time(value) -> datetime:
    t = datetime.fromisoformat(value)
    if t.tzinfo is None:
        raise ValueError("시간대 없음")
    return t


def iso(t: datetime) -> str:
    return t.isoformat(timespec="milliseconds")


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


async def open_session(ws: WebSocket) -> Session:
    """start를 검사하고 sessions에 넣고 STT를 연 뒤 ready를 보낸다."""
    try:
        text, _ = await receive(ws, START_TIMEOUT_S)
    except TimeoutError:
        raise Close(1008)  # error 없이 닫는다. 앱은 bad_start면 다시 붙지 않고, 그냥 끊기면 다시 붙는다
    try:
        msg = json.loads(text)
        if msg.get("type") != "start" or any(f not in msg for f in START_FIELDS):
            raise ValueError
        session_id = uuid.UUID(msg["session_id"])
        started_at = parse_time(msg["started_at"])
    except (TypeError, ValueError, AttributeError):
        raise Close(1008, "bad_start", "첫 메시지가 start가 아니거나 필수 칸이 없다")

    if not token_ok(msg["token"]):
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

    try:
        stream = await stt.open_stt()
    except Exception:
        log.exception("STT 열기 실패 (session %s)", session_id)
        try:
            await db.end_session(session_id, started_at, "error")
        except Exception:
            log.exception("sessions 종료 저장 실패 (session %s)", session_id)
        raise Close(1011, "internal", "STT를 열지 못했다")

    user_name = msg.get("user_name") if isinstance(msg.get("user_name"), str) else None  # Q8
    s = Session(session_id, msg["user_id"], msg["device_id"], started_at, stream,
                detect.Detector(user_name, None, *await load_context(msg["user_id"], started_at)))

    async def on_change(change):  # 처리 줄: LLM → ⑥-a → 저장 → 트리거 (A-8 4절)
        await save_event(s.user_id, s.session_id, change, {"stt": stt.STT_NAME, "detect": detect.MODEL})
        if change["called"]:  # 재시도가 처리 줄을 막지 않게 따로 돌린다 (A-8 4절)
            task = asyncio.create_task(finish_event(s.user_id, change))
            s.triggers.add(task)
            task.add_done_callback(s.triggers.discard)
        else:
            await finish_event(s.user_id, change)
        if change["kind"] == "state":
            await ws.send_json({"type": "state", "at": iso(change["when_end"]), "summary": change["current_state"]})

    s.detector.on_change = on_change
    await ws.send_json({"type": "ready", "session_id": str(session_id)})
    return s


async def load_context(user_id: str, started_at: datetime) -> tuple:
    """직전 상태·최근 사건을 aom.events에서. 실패하면 빈 값으로 시작한다."""
    try:
        return await db.load_context(user_id, started_at - timedelta(seconds=detect.RECENT_S))
    except Exception:
        log.exception("events 읽기 실패 (user %s)", user_id)
        return "", None, []


async def save_event(user_id: str, session_id: uuid.UUID, change: dict, models: dict) -> None:
    """⑦ 저장. 실패하면 event_id = None — 트리거를 보내지 않는다 (A-8 6.5)."""
    t = time.perf_counter()
    try:
        change["event_id"] = await db.insert_event(user_id, session_id, change, models)
    except Exception:
        log.exception("events 저장 실패 (session %s)", session_id)
        change["event_id"] = None
        return
    change["stage_ms"]["save"] = round((time.perf_counter() - t) * 1000)


async def finish_event(user_id: str, change: dict) -> None:
    """⑧ 저장된 부른 일이면 트리거를 보내고, save·trigger 시간과 결과를 한 번에 고친다 (A-8 2.8·6.5)."""
    if change["event_id"] is None:
        return
    status = trigger_id = None
    if change["called"]:
        t = time.perf_counter()
        status, trigger_id = await trigger.send(user_id, change)
        change["stage_ms"]["trigger"] = round((time.perf_counter() - t) * 1000)  # 재시도 기다림 포함
        change["trigger_status"], change["trigger_id"] = status, trigger_id
    try:
        await db.finish_event(change["event_id"], change["stage_ms"], status, trigger_id)
    except Exception:
        log.exception("events 고치기 실패 (%s)", change["event_id"])


async def save_location(s: Session, msg: dict) -> None:
    try:
        at = parse_time(msg["at"])
        lat, lng = float(msg["lat"]), float(msg["lng"])
        accuracy_m, speed_mps = msg.get("accuracy_m"), msg.get("speed_mps")
    except (KeyError, TypeError, ValueError):
        raise Close(1003, "invalid_message", "location에 at·lat·lng가 없다")
    try:
        await db.insert_location(s.user_id, s.session_id, at, lat, lng, accuracy_m, speed_mps)
    except Exception:
        log.exception("locations 저장 실패")  # 흐름은 이어 간다 (A-8 6.5)
    if s.detector.moved(at, lat, lng):
        s.detector.poke()
    near_tried = s.geo_tried and detect.distance_m(*s.geo_tried, lat, lng) <= detect.MOVE_M
    if not s.detector.address_at(lat, lng) and not near_tried and (s.geo_task is None or s.geo_task.done()):
        async def resolve():
            try:
                if text := await geo.address(lat, lng):
                    s.detector.address = (lat, lng, text)
            except Exception:
                log.warning("주소 갱신 실패 (session %s)", s.session_id, exc_info=True)

        s.geo_tried = (lat, lng)
        s.geo_task = asyncio.create_task(resolve())


async def read_transcripts(ws: WebSocket, s: Session, stt_offset: int) -> None:
    """STT 확정 문장을 저장하고 앱에 보낸다. 단어 시각은 STT 스트림 시작 기준이다 (A-8 2.2)."""
    base = device_time(s.started_at, stt_offset)
    async for sentence in s.stt.sentences():
        t0 = received_at(s.frames, stt_offset + sentence.end_ms * BYTES_PER_SECOND // 1000)
        stt_ms = round((time.perf_counter() - t0) * 1000) if t0 else None  # A-8 5.2 stt
        start = base + timedelta(milliseconds=sentence.start_ms)
        end = base + timedelta(milliseconds=sentence.end_ms)
        try:
            await db.insert_transcript(
                s.user_id, s.session_id, s.device_id, start, end, sentence.speaker, sentence.text, stt.STT_NAME
            )
        except Exception:
            log.exception("transcripts 저장 실패")  # 흐름은 이어 간다 (A-8 6.5)
        if sentence.text:
            try:
                await ws.send_json({"type": "transcript", "text": sentence.text, "start": iso(start), "end": iso(end)})
            except Exception:
                log.warning("transcript 송신 실패 (session %s)", s.session_id)  # 앱이 먼저 끊었을 수 있다
        used, command = s.listener.hear(start, end, sentence.text)
        if command:
            task = asyncio.create_task(send_command(s.user_id, s.session_id, start, end, sentence.speaker, command))
            s.triggers.add(task)
            task.add_done_callback(s.triggers.discard)
        if used:
            continue
        if detect.passes(sentence.text):  # 저장은 거르개와 무관하게 위에서 했다 (A-8 2.4)
            s.detector.add(start, end, sentence.speaker, sentence.text, stt_ms)
            s.detector.poke()


async def send_command(user_id: str, session_id: uuid.UUID, start: datetime, end: datetime,
                       speaker: str | None, command: str) -> str:
    """호출어 명령을 voice 트리거로 바로 보낸다. 같은 문장은 같은 utterance_id라 하네스가 한 번만 받는다."""
    status, _ = await trigger.send_voice(user_id, f"{session_id}-{iso(start)}", command, end, speaker)
    log.info("voice 명령 %s (session %s)", status, session_id)
    return status


async def close(ws: WebSocket, c: Close) -> None:
    if c.error:
        await ws.send_json({"type": "error", "code": c.error, "message": c.message})
    await ws.close(c.code)


@router.websocket("/aom/v1/stream")
async def stream(ws: WebSocket):
    await ws.accept()
    try:
        s = await open_session(ws)
    except Close as c:
        await close(ws, c)
        return
    except WebSocketDisconnect:
        return

    nbytes = 0
    reader = asyncio.create_task(read_transcripts(ws, s, stt_offset=nbytes))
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
                    log.warning("비정상 프레임 %d바이트 (session %s)", len(data), s.session_id)
                nbytes += len(data)
                s.frames.append((nbytes, time.perf_counter()))
                # ponytail: STT가 끊기면 세션을 닫는다. 1·2·4초 재연결(A-8 6.2)은 7단계 전에
                await s.stt.send(data)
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
                await save_location(s, msg)
                continue
            raise Close(1003, "invalid_message", "JSON이 아니거나 모르는 type이다")
    except Close as c:
        ending = c
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("세션 처리 오류 (session %s)", s.session_id)
        ending = Close(1011, "internal", "AOM 쪽 오류")
    finally:
        if s.geo_task and not s.geo_task.done():
            s.geo_task.cancel()
            await asyncio.gather(s.geo_task, return_exceptions=True)
        # 남은 음성을 확정시키고 마지막 문장까지 받은 뒤 (A-8 2.1 stop), 닫기 전에 세션을 저장한다
        try:
            await s.stt.finish()
            await asyncio.wait_for(reader, STT_DRAIN_S)
        except Exception:
            log.exception("STT 마무리 실패 (session %s)", s.session_id)
            reader.cancel()
        await s.detector.drain(detect.LLM_TIMEOUT_S + 1)
        if s.triggers:
            await asyncio.wait(s.triggers, timeout=TRIGGER_DRAIN_S)
        try:
            await db.end_session(
                s.session_id, device_time(s.started_at, nbytes), ending.end_reason if ending else "error"
            )
        except Exception:
            log.exception("sessions 종료 저장 실패 (session %s)", s.session_id)

    if ending:
        await close(ws, ending)


class InjectSentence(BaseModel):
    speaker: str | None = None
    text: str
    start: datetime
    end: datetime


class InjectLocation(BaseModel):
    at: datetime
    lat: float
    lng: float


class InjectIn(BaseModel):
    user_id: str
    user_name: str | None = None
    location: InjectLocation | None = None
    sentences: list[InjectSentence]


@router.post("/aom/v1/inject")
async def inject(body: InjectIn, x_aom_token: str | None = Header(None)):
    """STT를 건너뛰고 전사문을 ④에 바로 넣는다. 문장마다 한 회차씩 돌려 나온 변화를 돌려준다 (A-8 8.2, Q7).
    스트림처럼 sessions·transcripts·events에 저장한다 — 6~7단계에서 주입으로 트리거·transcript_read를 시험한다."""
    if not token_ok(x_aom_token):
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    times = [s.start for s in body.sentences] + ([body.location.at] if body.location else [])
    if not times:
        return JSONResponse({"detail": "sentences 또는 location이 필요하다"}, status_code=422)
    sid, started_at = uuid.uuid4(), min(times)
    try:
        await db.insert_session(sid, body.user_id, "inject", started_at, datetime.now(timezone.utc))
    except Exception:
        log.exception("주입 세션 저장 실패")
        return JSONResponse({"detail": "db_error"}, status_code=503)
    d = detect.Detector(body.user_name, None, *await load_context(body.user_id, started_at))
    if body.location:
        d.moved(body.location.at, body.location.lat, body.location.lng)
        if text := await geo.address(body.location.lat, body.location.lng):
            d.address = (body.location.lat, body.location.lng, text)
    changes = []
    commands = []
    listener = wake.Listener()
    for i, s in enumerate(body.sentences, 1):
        try:
            await db.insert_transcript(body.user_id, sid, "inject", s.start, s.end, s.speaker, s.text, "inject")
        except Exception:
            log.exception("transcripts 저장 실패")
        used, command = listener.hear(s.start, s.end, s.text)
        if command:
            status = await send_command(body.user_id, sid, s.start, s.end, s.speaker, command)
            commands.append({"after": i, "text": command, "trigger_status": status})
        if used or not detect.passes(s.text):
            continue
        d.add(s.start, s.end, s.speaker, s.text)
        t = time.perf_counter()
        change = await d.round()
        if change:
            ms = round((time.perf_counter() - t) * 1000)
            await save_event(body.user_id, sid, change, {"stt": "inject", "detect": detect.MODEL})
            await finish_event(body.user_id, change)
            changes.append(change | {"after": i, "ms": ms})
    try:
        await db.end_session(sid, max([s.end for s in body.sentences] + times), "stop")
    except Exception:
        log.exception("주입 세션 종료 저장 실패")
    return {"changes": changes, "commands": commands, "failures": d.failures}
