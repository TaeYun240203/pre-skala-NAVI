import asyncio
import math
import os
import sys

import uvicorn
from fastapi import FastAPI, Request

app = FastAPI()
app.state.delay_seconds = 0.0


@app.post("/computer/browse")
async def browse(request: Request) -> dict[str, bool | str]:
    user_id = request.headers.get("X-User-Id", "")
    token_state = "present" if request.headers.getlist("X-Internal-Token") else "absent"
    body = (await request.body()).decode("utf-8", errors="replace")
    print(user_id, f"X-Internal-Token={token_state}", body, flush=True)
    if app.state.delay_seconds:
        await asyncio.sleep(app.state.delay_seconds)
    return {"ok": True, "result": "가짜 결과"}


if __name__ == "__main__":
    try:
        delay_seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 0.0
        if not math.isfinite(delay_seconds) or delay_seconds < 0:
            raise ValueError
    except ValueError:
        sys.exit("응답 지연은 0 이상의 유한한 초 단위 숫자로 입력해 주세요.")

    app.state.delay_seconds = delay_seconds
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("FAKE_RELAY_PORT", "8006")))
