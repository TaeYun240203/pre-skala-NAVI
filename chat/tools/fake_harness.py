from itertools import count

import uvicorn
from fastapi import FastAPI, Request

app = FastAPI()
_trigger_numbers = count(1)


@app.post("/harness/v1/triggers", status_code=202)
async def receive_trigger(request: Request):
    body = (await request.body()).decode("utf-8")
    print(request.headers.get("x-user-id"), body, flush=True)
    return {"trigger_id": f"t_{next(_trigger_numbers)}", "duplicate": False}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8001)
