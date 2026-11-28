# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx==0.28.1", "websockets>=15,<16"]
# ///
"""uv run tools/live_check.py --base https://hack2026-team14.pre-skala.com

Health의 llm은 설정 확인일 뿐이다. ready를 받은 뒤 질문을 주입하고 고유 확인번호가 든
새 agent 메시지를 받아야 PASS다. 전용 시험 계정에서 실행한다.
"""

import argparse
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

import httpx
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect


def check(base: str, headers: dict[str, str], *, user_id: str, aom_token: str, timeout: float = 90,
          health_url: str | None = None) -> str:
    deadline = time.monotonic() + timeout
    with httpx.Client(timeout=timeout) as http:
        health = http.get(health_url or base + "/harness/health")
        if health.status_code != 200:
            return f"FAIL health HTTP {health.status_code}"
        if health.json().get("llm") not in {"openai", "anthropic"}:
            return "FAIL health llm is not openai or anthropic"
        url = urlsplit(base + "/chat/v1/stream")
        stream = urlunsplit(url._replace(scheme="wss" if url.scheme == "https" else "ws"))
        with connect(stream, additional_headers=headers, open_timeout=max(0.001, deadline - time.monotonic()),
                     close_timeout=1) as socket:
            ready = json.loads(socket.recv(timeout=max(0.001, deadline - time.monotonic())))
            if ready.get("type") != "ready":
                return "FAIL stream did not send ready"
            nonce = uuid.uuid4().hex[:12]
            at = datetime.now(timezone.utc).isoformat()
            response = http.post(base + "/aom/v1/inject", headers={"X-Aom-Token": aom_token}, json={
                "user_id": user_id, "user_name": "시험 사용자",
                "sentences": [{"speaker": "1", "text": f"내가 방금 말한 확인번호 {nonce}가 뭐였지? 확인번호를 그대로 알려줘.",
                               "start": at, "end": at}],
            }, timeout=max(0.001, deadline - time.monotonic()))
            if response.status_code != 200:
                return f"FAIL inject HTTP {response.status_code}"
            if response.json().get("failures", 0):
                return "FAIL inject detector failures"
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return "FAIL timed out awaiting agent response"
                event = json.loads(socket.recv(timeout=remaining))
                message = event.get("message", {})
                if (event.get("type") == "message" and message.get("role") == "agent"
                        and message.get("id", 0) > ready["last_id"] and nonce in message.get("text", "")):
                    return "PASS"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="https://hack2026-team14.pre-skala.com")
    parser.add_argument("--timeout", type=float, default=90)
    parser.add_argument("--health-url", help="공용 인그레스는 /harness/health를 열지 않으므로 배포 서버는 kubectl port-forward 주소를 준다")
    parser.add_argument("--local-auth", action="store_true", help="계정 backend 없는 로컬 chat만 X-User-Id 사용")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be > 0")
    required = ["AOM_WS_TOKEN", "LIVE_CHECK_USER_ID"]
    if not args.local_auth:
        required.append("CHAT_ACCESS_TOKEN")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        print("SKIP missing " + ", ".join(missing))
        return 0
    user_id = os.environ["LIVE_CHECK_USER_ID"]
    if not re.fullmatch(r"u_[1-9][0-9]{0,18}", user_id):
        print("FAIL LIVE_CHECK_USER_ID must be u_<positive integer>")
        return 1
    headers = {"X-User-Id": user_id} if args.local_auth else {
        "Authorization": "Bearer " + os.environ["CHAT_ACCESS_TOKEN"]}
    if os.environ.get("APP_TOKEN"):
        headers["X-App-Token"] = os.environ["APP_TOKEN"]
    try:
        result = check(args.base.rstrip("/"), headers, user_id=user_id,
                       aom_token=os.environ["AOM_WS_TOKEN"], timeout=args.timeout, health_url=args.health_url)
    except TimeoutError:
        result = "FAIL timed out awaiting agent response"
    except (httpx.HTTPError, WebSocketException, OSError, ValueError, KeyError) as error:
        result = f"FAIL {type(error).__name__}"
    print(result)
    return 0 if result == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
