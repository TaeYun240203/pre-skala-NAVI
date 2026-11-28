# /// script
# requires-python = ">=3.14"
# dependencies = ["fastapi", "uvicorn[standard]"]
# ///
import asyncio
import json
import os
import random
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID

import uvicorn
from fastapi import (
    BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response,
    WebSocket, WebSocketDisconnect,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field


KST = timezone(timedelta(hours=9))
TOKEN = os.environ.get("FAKE_BACKEND_TOKEN", "fake-backend-test-token")
APP_TOKEN = os.environ.get("APP_TOKEN")
seed = os.environ.get("CHAOS_SEED")
rng = random.Random(int(seed)) if seed is not None else None
chaos_deadline = 0.0
step_number = 0


@asynccontextmanager
async def lifespan(_app):
    global chaos_deadline
    if rng is None:
        yield
        return
    seconds = max(0, int(os.environ.get("CHAOS_SECONDS", "180")))
    chaos_deadline = time.monotonic() + seconds
    recovery = asyncio.create_task(finish_chaos(seconds))
    try:
        yield
    finally:
        recovery.cancel()
        await asyncio.gather(recovery, return_exceptions=True)


app = FastAPI(openapi_url=None, lifespan=lifespan)
user = {
    "user_id": "u_1",
    "name": "시험 사용자",
    "email": "user@example.com",
    "picture": None,
    "plan": "free",
    "profile": {"age": None, "phone": None, "occupation": None},
}
google = {"connected": True, "email": user["email"], "services": ["calendar", "gmail"]}
schedules = {
    "s_12": {
        "schedule_id": "s_12", "title": "모닝콜", "repeat": "once",
        "next_at": "2026-11-29T07:00:00.000+09:00", "enabled": True,
        "created_at": "2026-11-28T12:41:40.000+09:00",
    },
    "s_7": {
        "schedule_id": "s_7", "title": "아침 뉴스 요약", "repeat": "daily",
        "next_at": "2026-11-29T09:00:00.000+09:00", "enabled": False,
        "created_at": "2026-11-27T22:10:00.000+09:00",
    },
}


def timestamp(delta=timedelta()):
    return (datetime.now(KST) + delta).isoformat(timespec="milliseconds")


class Body(BaseModel):
    model_config = ConfigDict(strict=True)


class DevLogin(Body):
    name: str


class GoogleLogin(Body):
    id_token: str


class Profile(Body):
    age: int | None = None
    phone: str | None = None
    occupation: str | None = None


class GoogleLink(Body):
    code: str
    service: Literal["calendar", "gmail"]


class SchedulePatch(Body):
    enabled: bool


@app.exception_handler(RequestValidationError)
async def invalid_request(_request, _error):
    return JSONResponse({"detail": "요청 형식을 확인해 주세요."}, status_code=422)


def authorize(request: Request):
    if request.headers.get("authorization") != f"Bearer {TOKEN}":
        raise HTTPException(401, "다시 로그인해 주세요.")


def login(name):
    user["name"] = name
    return {"access_token": TOKEN, "expires_at": timestamp(timedelta(days=7)), "user": user}


@app.post("/api/auth/dev")
async def auth_dev(body: DevLogin):
    return login(body.name)


@app.post("/api/auth/google")
async def auth_google(_body: GoogleLogin):
    return login("google-tester")


@app.get("/api/me", dependencies=[Depends(authorize)])
async def get_me():
    return user


@app.patch("/api/me", dependencies=[Depends(authorize)])
async def patch_me(body: Profile):
    user["profile"].update(body.model_dump(exclude_unset=True))
    return user


@app.post("/api/auth/logout", dependencies=[Depends(authorize)], status_code=204)
async def logout():
    return Response(status_code=204)


@app.get("/api/integrations", dependencies=[Depends(authorize)])
async def integrations():
    return {"google": google}


@app.post("/api/integrations/google", dependencies=[Depends(authorize)])
async def connect_google(body: GoogleLink):
    if body.service not in google["services"]:
        google["services"].append(body.service)
    google.update(connected=True, email=user["email"])
    return {"google": google}


@app.post("/api/integrations/google/disconnect", dependencies=[Depends(authorize)])
async def disconnect_google():
    google.update(connected=False, email="", services=[])
    return {"google": google}


@app.get("/harness/v1/schedules")
async def get_schedules():
    return {"schedules": list(schedules.values())}


@app.patch("/harness/v1/schedules/{schedule_id}")
async def patch_schedule(schedule_id: str, body: SchedulePatch):
    if schedule_id not in schedules:
        raise HTTPException(404, "예약을 찾을 수 없어요.")
    schedules[schedule_id]["enabled"] = body.enabled
    return schedules[schedule_id]


@app.delete("/harness/v1/schedules/{schedule_id}", status_code=204)
async def delete_schedule(schedule_id: str):
    if schedules.pop(schedule_id, None) is None:
        raise HTTPException(404, "예약을 찾을 수 없어요.")
    return Response(status_code=204)



async def race(*coroutines):
    tasks = [asyncio.create_task(coroutine) for coroutine in coroutines]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class AOMStart(Body):
    type: Literal["start"]
    v: Literal[1]
    token: str
    user_id: str
    user_name: str | None = None
    device_id: str
    session_id: str
    started_at: str
    audio: dict


class AOMLocation(Body):
    type: Literal["location"]
    at: str
    lat: Annotated[float, Field(ge=-90, le=90)]
    lng: Annotated[float, Field(ge=-180, le=180)]
    accuracy_m: Annotated[float, Field(allow_inf_nan=False)] | None = None
    speed_mps: Annotated[float, Field(allow_inf_nan=False)] | None = None


AOM_FORMAT = {"encoding": "pcm_s16le", "sample_rate": 16000, "channels": 1}


async def reject_aom(socket, error, code, message):
    print(f"[aom] reject {error} {code}", flush=True)
    await socket.send_json({"type": "error", "code": error, "message": message})
    await socket.close(code=code)


async def aom_feed(socket, start, ready):
    async def send_ready():
        await socket.send_json({"type": "ready", "session_id": start.session_id})
        ready.set()

    if chaos_active():
        if not await aom_chaos(socket, send_ready):
            return
    else:
        await send_ready()
    while True:
        await asyncio.sleep(10)
        await socket.send_json({"type": "state", "at": timestamp(), "summary": "시험 음성을 듣고 있어요"})


async def aom_bytes(byte_count):
    while True:
        await asyncio.sleep(1)
        print(f"[aom] bytes {byte_count[0]}", flush=True)


async def aom_receive(socket, byte_count, ready):
    while True:
        frame = await socket.receive()
        if frame["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(frame["code"])
        audio = frame.get("bytes")
        if audio is not None:
            if not ready.is_set():
                continue
            if not 640 <= len(audio) <= 16000 or len(audio) % 2:
                await reject_aom(socket, "invalid_message", 1003, "음성 프레임 길이를 확인해 주세요.")
                return
            byte_count[0] += len(audio)
            continue
        try:
            if len(frame["text"].encode()) > 4096:
                raise ValueError
            message = json.loads(frame["text"])
            if isinstance(message, dict) and message.get("type") == "stop":
                print(f"[aom] stop bytes={byte_count[0]} code=1000", flush=True)
                await socket.close(code=1000)
                return
            location = AOMLocation.model_validate(message)
            print(f"[aom] location {location.model_dump_json(exclude_none=True)}", flush=True)
        except ValueError:
            await reject_aom(socket, "invalid_message", 1003, "메시지 형식을 확인해 주세요.")
            return


@app.websocket("/aom/v1/stream")
async def aom_stream(socket: WebSocket):
    await socket.accept()
    try:
        try:
            async with asyncio.timeout(5):
                frame = await socket.receive()
                if frame["type"] == "websocket.disconnect":
                    raise WebSocketDisconnect(frame["code"])
                if frame.get("text") is None or len(frame["text"].encode()) > 4096:
                    raise ValueError
                start = AOMStart.model_validate_json(frame["text"])
        except (TimeoutError, ValueError):
            await reject_aom(socket, "bad_start", 1008, "시작 프레임을 확인해 주세요.")
            return

        if APP_TOKEN is not None and start.token != APP_TOKEN:
            await reject_aom(socket, "unauthorized", 1008, "앱 토큰을 확인해 주세요.")
            return
        if any(start.audio.get(key) != value or type(start.audio[key]) is not type(value)
               for key, value in AOM_FORMAT.items()):
            await reject_aom(socket, "unsupported_audio", 1003, "음성 형식을 확인해 주세요.")
            return

        summary = start.model_dump(exclude={"token", "audio"}, exclude_none=True)
        summary.update(token="[redacted]", audio=AOM_FORMAT)
        print("[aom] start " + json.dumps(summary, ensure_ascii=True), flush=True)
        byte_count = [0]
        ready = asyncio.Event()
        await race(aom_feed(socket, start, ready), aom_receive(socket, byte_count, ready), aom_bytes(byte_count))
    except WebSocketDisconnect as error:
        print(f"[aom] client closed {error.code}", flush=True)


async def drain(socket):
    while (await socket.receive())["type"] != "websocket.disconnect":
        pass


messages = []
sent = {}
listeners = set()
recovery_id = None


class ChatPost(Body):
    text: str
    client_id: str
    reply_to: Annotated[int, Field(gt=0)] | None = None


def save_chat(text, *, agent=False, reply_to=None, buttons=(), kind="reply"):
    message = {
        "id": len(messages) + 1,
        "role": "agent" if agent else "user",
        "kind": kind if agent else None,
        "source": None if agent else ("button" if reply_to is not None else "typed"),
        "reply_to": reply_to,
        "text": text,
        "buttons": list(buttons),
        "notify": "alert" if agent else None,
        "at": timestamp(),
    }
    messages.append(message)
    return message


def broadcast(*items, skip=None):
    for listener in listeners:
        if listener is not skip:
            for item in items:
                listener.put_nowait(item)


def chat_log_range(items):
    if items:
        return f"{items[0]['id']}..{items[-1]['id']}"
    return "-"


@app.get("/chat/v1/messages")
async def read_chat(
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before: Annotated[int, Query(ge=1)] | None = None,
    after: Annotated[int, Query(ge=0)] | None = None,
):
    if before is not None and after is not None:
        raise HTTPException(422, "before와 after를 함께 쓸 수 없어요.")
    if after is not None:
        items = messages[after:after + limit]
    else:
        end = len(messages) if before is None else min(before - 1, len(messages))
        items = messages[max(0, end - limit):end]
    print(f"[chat] read limit={limit} before={before} after={after} ids={chat_log_range(items)}", flush=True)
    if any(item["id"] == recovery_id for item in items):
        print(f"[chat] 혼돈 뒤 메시지 전달 read id={recovery_id}", flush=True)
    return {"messages": items}


async def send_reply():
    await asyncio.sleep(1)
    reply = save_chat("메시지를 받았어요.", agent=True, buttons=("더 알려줘", "괜찮아요"))
    print(f"[chat] saved reply id={reply['id']}", flush=True)
    broadcast(reply)


@app.post("/chat/v1/messages", status_code=201)
async def send_chat(body: ChatPost, response: Response, background: BackgroundTasks):
    try:
        if str(UUID(body.client_id)) != body.client_id:
            raise ValueError
    except ValueError:
        raise HTTPException(422, "client_id 형식을 확인해 주세요.") from None
    if not body.text.strip() or len(body.text) > 2000:
        raise HTTPException(422, "메시지는 공백만으로 보낼 수 없으며 최대 2,000자예요.")

    message = sent.get(body.client_id)
    if message is not None:
        response.status_code = 200
        print(f"[chat] repeat id={message['id']}", flush=True)
        return {"message": message}

    message = save_chat(body.text, reply_to=body.reply_to)
    sent[body.client_id] = message
    print(f"[chat] saved user id={message['id']}", flush=True)
    broadcast(message)
    background.add_task(send_reply)
    return {"message": message}


async def chat_ready(socket):
    await socket.send_json({"type": "ready", "last_id": len(messages)})
    print(f"[chat] ready last_id={len(messages)}", flush=True)


async def send_message_frame(socket, message):
    await socket.send_json({"type": "message", "message": message})
    print(f"[chat] frame message id={message['id']}", flush=True)
    if message["id"] == recovery_id:
        print(f"[chat] 혼돈 뒤 메시지 전달 websocket id={recovery_id}", flush=True)


async def chat_feed(socket, listener):
    if chaos_active():
        if not await chat_chaos(socket, listener):
            return
    await chat_ready(socket)
    while True:
        await send_message_frame(socket, await listener.get())


@app.websocket("/chat/v1/stream")
async def chat_stream(socket: WebSocket):
    await socket.accept()
    print("[chat] open", flush=True)
    listener = asyncio.Queue()
    listeners.add(listener)
    try:
        await race(drain(socket), chat_feed(socket, listener))
    except WebSocketDisconnect:
        pass
    finally:
        listeners.remove(listener)
        print("[chat] closed", flush=True)


HTTP_STEPS = ("500", "truncated", "missing", "wrong_type", "delayed")
CHAT_STEPS = (
    "ready", "next", "duplicate", "reversed", "truncated", "binary", "no_type",
    "unknown", "wrong_ready", "wrong_message", "large", "delay", "close", "abrupt",
)
AOM_STEPS = ("truncated", "unknown", "binary", "wrong_error", "delay", "close", "abrupt")


def chaos_active():
    return rng is not None and time.monotonic() < chaos_deadline


def choose_step(peer, steps, weights=None):
    global step_number
    step_number += 1
    step = rng.choice(steps) if weights is None else rng.choices(steps, weights, k=1)[0]
    print(f"[chaos] {peer} {step_number} {step}", flush=True)
    return step


async def finish_chaos(seconds):
    global recovery_id
    await asyncio.sleep(seconds)
    message = save_chat("시험 응답이 정상으로 돌아왔어요.", agent=True, kind="proactive")
    recovery_id = message["id"]
    print(f"[chat] 혼돈 뒤 메시지 저장 id={recovery_id}", flush=True)
    broadcast(message)


def change_shape(payload, step):
    if not isinstance(payload, dict) or not payload:
        return {"id": "wrong"} if step == "wrong_type" else {}
    for key in ("message", "user", "google"):
        if key in payload:
            payload[key] = change_shape(payload[key], step)
            return payload
    for key in ("messages", "schedules"):
        if key in payload:
            items = payload[key]
            if step == "duplicate" and items:
                items.insert(0, items[0].copy())
            elif step == "reversed":
                items.reverse()
            elif step == "missing" and items:
                items[0] = change_shape(items[0], step)
            elif step == "missing":
                payload.pop(key)
            elif step == "wrong_type":
                payload[key] = 42
            return payload
    if step == "missing":
        payload.pop("title" if "title" in payload else next(iter(payload)))
    elif step == "wrong_type":
        for key, value in payload.items():
            if type(value) is int:
                payload[key] = "wrong"
                break
            if isinstance(value, list):
                payload[key] = 42
                break
        else:
            key = next(iter(payload))
            payload[key] = [42]
    return payload


@app.middleware("http")
async def chaos_http(request, call_next):
    if not chaos_active():
        return await call_next(request)
    prefix = request.url.path.split("/")[1]
    peer = {"api": "backend", "harness": "harness", "chat": "chat-http"}.get(prefix)
    if peer is None or rng.random() >= 0.3:
        return await call_next(request)
    steps = HTTP_STEPS
    if request.method == "GET" and request.url.path == "/chat/v1/messages":
        steps += ("duplicate", "reversed")
    step = choose_step(peer, steps)
    if step == "500":
        return JSONResponse({"detail": "가짜 상대의 시험 오류예요."}, status_code=500)
    if step == "delayed":
        await asyncio.sleep(12)
    response = await call_next(request)
    if step == "delayed" or response.status_code >= 400:
        return response

    chunks = [chunk async for chunk in response.body_iterator]
    data = b"".join(chunks) or b"{}"
    if step == "truncated":
        return Response(data[:max(1, len(data) // 2)], media_type="application/json")
    return JSONResponse(change_shape(json.loads(data), step))


async def abrupt_or_close(socket, step):
    if step == "abrupt":
        raise RuntimeError("Intentional test disconnect")
    await socket.close(code=rng.choice((1000, 1011)))


async def chat_chaos(socket, listener):
    last_sent = None
    for _ in range(60):
        await asyncio.sleep(rng.uniform(0.05, 0.5))
        if not chaos_active():
            break
        step = choose_step("chat-ws", CHAT_STEPS, (2,) * 12 + (1, 1))
        if step == "ready":
            await chat_ready(socket)
        elif step == "next":
            last_sent = save_chat("시험 메시지", agent=True)
            broadcast(last_sent, skip=listener)
            await send_message_frame(socket, last_sent)
        elif step == "duplicate":
            if last_sent is None:
                last_sent = save_chat("시험 중복 메시지", agent=True)
                broadcast(last_sent, skip=listener)
                await send_message_frame(socket, last_sent)
            await send_message_frame(socket, last_sent)
        elif step == "reversed":
            first = save_chat("앞 번호", agent=True)
            last_sent = save_chat("뒤 번호", agent=True)
            broadcast(last_sent, first, skip=listener)
            await send_message_frame(socket, last_sent)
            await send_message_frame(socket, first)
        elif step == "truncated":
            await socket.send_text('{"type":')
        elif step == "binary":
            await socket.send_bytes(rng.randbytes(rng.randint(1, 64)))
        elif step == "no_type":
            await socket.send_json({"last_id": len(messages)})
        elif step == "unknown":
            await socket.send_json({"type": "test_unknown"})
        elif step == "wrong_ready":
            await socket.send_json({"type": "ready", "last_id": "wrong"})
        elif step == "wrong_message":
            malformed = dict(messages[-1]) if messages else {
                "id": 1, "role": "agent", "text": "시험 메시지", "at": timestamp(), "buttons": [],
            }
            key = rng.choice(("id", "buttons"))
            malformed[key] = "wrong" if key == "id" else 42
            await socket.send_json({"type": "message", "message": malformed})
        elif step == "large":
            await socket.send_text("x" * 300_000)
        elif step == "delay":
            await asyncio.sleep(rng.random())
        else:
            await abrupt_or_close(socket, step)
            return False
        while not listener.empty():
            last_sent = listener.get_nowait()
            await send_message_frame(socket, last_sent)
    return True


async def aom_chaos(socket, send_ready):
    for index in range(40):
        if not chaos_active():
            if index == 0:
                await send_ready()
            return True
        step = choose_step("aom", AOM_STEPS)
        if index == 0 and step != "delay":
            await send_ready()
        if step == "truncated":
            await socket.send_text('{"type":')
        elif step == "unknown":
            await socket.send_json({"type": "test_unknown"})
        elif step == "binary":
            await socket.send_bytes(rng.randbytes(rng.randint(1, 64)))
        elif step == "wrong_error":
            await socket.send_json({"type": "error", "code": 42, "message": []})
        elif step == "delay":
            await asyncio.sleep(5.5)
            if index == 0:
                await send_ready()
        else:
            await abrupt_or_close(socket, step)
            return False
        await asyncio.sleep(rng.uniform(0.05, 0.5))
    return True


if __name__ == "__main__":
    uvicorn.run(
        app, host="0.0.0.0", port=int(os.environ.get("FAKE_PEERS_PORT", "8002")),
        access_log=False, log_level="warning", ws_ping_interval=20, ws_ping_timeout=40,
    )
