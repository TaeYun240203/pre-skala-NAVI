import os

import uvicorn
from fastapi import FastAPI, HTTPException, Request

app = FastAPI()


@app.get("/api/me")
async def get_me(request: Request) -> dict[str, str | None]:
    if request.headers.get("Authorization") != "Bearer dev-token":
        raise HTTPException(status_code=401, detail="시연용 로그인 토큰을 확인해 주세요.")
    return {
        "user_id": "u_1",
        "name": "볼트 시연 사용자",
        "email": "vault-demo@example.com",
        "picture": None,
        "plan": "free",
        "profile": None,
    }


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("FAKE_BACKEND_PORT", "8005")))
