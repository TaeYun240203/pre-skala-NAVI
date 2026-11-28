"""가짜 하네스: POST /harness/v1/triggers 를 하네스 계약 3.2대로 흉내 낸다.

python tools/aom/fake_harness.py [--port 9000] [--mode ok|503|hang|lost] [--times N]
ok: 처음 보는 event_id면 202, 또 오면 200 duplicate. 503/hang: 처음 N번(없으면 계속)만 503/무응답, 그 뒤는 ok.
lost: 처음 N번은 받아 두고 답을 안 한다(응답을 잃은 경우) → 다시 오면 200 duplicate.
"""
import argparse
import asyncio
import time

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

app = FastAPI()
state = {}


def reset(mode="ok", times=None):
    state.update(mode=mode, left=times, seen={}, t0=time.monotonic())


reset()


def answer(what, status, content):
    print(f"{time.monotonic() - state['t0']:7.2f}s {what}", flush=True)
    return JSONResponse(content, status_code=status)


@app.post("/harness/v1/triggers")
async def triggers(request: Request, x_user_id: str | None = Header(None)):
    body = await request.json()
    if state["mode"] != "ok" and state["left"] != 0:
        if state["left"]:
            state["left"] -= 1
        if state["mode"] in ("hang", "lost"):
            if state["mode"] == "lost":
                state["seen"].setdefault(body.get("event_id"), f"t_{len(state['seen']) + 1}")
            print(f"{time.monotonic() - state['t0']:7.2f}s 무응답({state['mode']}) {body.get('event_id')}", flush=True)
            await asyncio.sleep(60)
        return answer(f"503 {body.get('event_id')}", 503, {"detail": "하네스가 일을 받을 수 없다"})
    if x_user_id is None:
        return answer("400", 400, {"detail": "X-User-Id 헤더가 없다"})
    if body.get("type") != "aom" or "event_id" not in body:
        return answer("422", 422, {"detail": "본문 형식이 틀렸다"})
    seen, key = state["seen"], body["event_id"]
    if key in seen:
        return answer(f"200 duplicate {key} {seen[key]}", 200, {"trigger_id": seen[key], "duplicate": True})
    seen[key] = f"t_{len(seen) + 1}"
    return answer(f"202 {key} {seen[key]} user={x_user_id} {body}", 202, {"trigger_id": seen[key], "duplicate": False})


if __name__ == "__main__":
    import uvicorn

    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=9000)
    p.add_argument("--mode", choices=["ok", "503", "hang", "lost"], default="ok")
    p.add_argument("--times", type=int)
    a = p.parse_args()
    reset(a.mode, a.times)
    uvicorn.run(app, host="0.0.0.0", port=a.port, log_level="warning")
