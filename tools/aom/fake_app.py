"""가짜 앱: 16kHz 모노 16비트 WAV를 0.1초씩 AOM 웹소켓으로 보낸다.

python tools/aom/fake_app.py a.wav --url ws://localhost:8080/aom/v1/stream [--speed 4] [--partial] [--user-name 김민수] [--user-id u_1]
token은 환경변수 AOM_WS_TOKEN.
"""
import argparse
import asyncio
import json
import os
import sys
import time
import uuid
import wave
from datetime import datetime, timezone

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

FRAME = 3200  # 0.1초


async def printer(ws, started_at, sent0, speed):
    """transcript마다 lag = 받은 시각 - 문장 끝 바이트를 보낸 시각 (실제 속도에서만 의미)."""
    try:
        async for msg in ws:
            m = json.loads(msg)
            if m.get("type") == "transcript":
                end = (datetime.fromisoformat(m["end"]) - started_at).total_seconds()
                print(f"<- lag {time.monotonic() - sent0 - end / speed:.2f}s", msg)
            else:
                print("<-", msg)
    except ConnectionClosed:
        pass


async def main(path, url, speed, partial, user_name=None, user_id="u_fake"):
    with wave.open(path, "rb") as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
            sys.exit("16kHz 모노 16비트 WAV만 보낸다")
        pcm = w.readframes(w.getnframes())

    now = datetime.now(timezone.utc).astimezone()
    start = {
        "type": "start",
        "v": 1,
        "token": os.environ.get("AOM_WS_TOKEN", ""),
        "user_id": user_id,
        "device_id": "fake-app",
        "session_id": str(uuid.uuid4()),
        "started_at": now.isoformat(timespec="milliseconds"),
        "audio": {"encoding": "pcm_s16le", "sample_rate": 16000, "channels": 1},
    }
    if partial:
        start["partial"] = True  # 미확정 전사도 받는다
    if user_name:
        start["user_name"] = user_name
    async with connect(url) as ws:
        await ws.send(json.dumps(start))
        ready = json.loads(await ws.recv())
        print("<-", ready)
        if ready.get("type") != "ready":
            return
        sent0 = time.monotonic()
        listen = asyncio.create_task(printer(ws, now, sent0, speed))
        await ws.send(json.dumps({"type": "location", "at": start["started_at"], "lat": 37.4021, "lng": 127.1086}))
        for i in range(0, len(pcm), FRAME):
            await ws.send(pcm[i : i + FRAME])
            # 절대 시각에 맞춰 보낸다. sleep(0.1)을 쌓으면 Windows에서 실제 속도보다 늦어진다
            await asyncio.sleep(max(0, sent0 + (i + FRAME) / 32000 / speed - time.monotonic()))
        await ws.send(json.dumps({"type": "stop"}))
        await listen
        print("session", start["session_id"], "close", ws.close_code, f"wav {len(pcm) / 32000:.3f}s")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("wav")
    p.add_argument("--url", default="ws://localhost:8080/aom/v1/stream")
    p.add_argument("--speed", type=float, default=1.0)
    p.add_argument("--partial", action="store_true")
    p.add_argument("--user-name")
    p.add_argument("--user-id", default="u_fake")  # 같은 유저로 이어 보내면 30분 안 같은 일은 다시 부르지 않는다
    a = p.parse_args()
    asyncio.run(main(a.wav, a.url, a.speed, a.partial, a.user_name, a.user_id))
