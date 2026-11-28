"""⑧ 트리거 송신 (A-8 2.8·6.5, 하네스 계약 3.1~3.4)."""
import logging
import os
from asyncio import sleep

import httpx

from aom.db import CONTEXT_KEYS

log = logging.getLogger("aom")

DEFAULT_URL = "http://localhost:8080/harness/v1/triggers"
TIMEOUT_S = 5
RETRY_S = (1, 2, 4)
STATUS = {202: "sent", 200: "duplicate"}


def iso(t) -> str:
    return t.isoformat(timespec="milliseconds")


def body(change: dict) -> dict:
    out = {
        "type": "aom", "event_id": change["event_id"], "kind": change["kind"], "category": change["category"],
        "when": {"start": iso(change["when_start"]), "end": iso(change["when_end"])},
        "context": {k: change[k] for k in CONTEXT_KEYS},
        "current_state": change["current_state"], "reason": change["reason"], "prompt": change["prompt"],
    }
    if change.get("moment") not in (None, "", "none"):
        out["moment"] = change["moment"]
    if change.get("location"):
        at, lat, lng = change["location"]
        out["location"] = {"lat": lat, "lng": lng, "at": iso(at)}
        if change.get("address"):
            out["location"]["address"] = change["address"]
    return out


def client() -> httpx.AsyncClient:
    # ponytail: 보낼 때마다 새 연결. localhost라 싸다. trigger가 느리면 detect.client()처럼 하나를 오래 쓴다
    return httpx.AsyncClient(timeout=TIMEOUT_S)


async def send(user_id: str, change: dict) -> tuple[str, str | None]:
    """(trigger_status, trigger_id). 503·무응답이면 1·2·4초 뒤 다시 보낸다. 예외를 내지 않는다."""
    return await post(user_id, body(change), change["event_id"])


def voice_body(utterance_id: str, text: str, at, speaker: str | None) -> dict:
    """하네스 계약 voice 트리거. 호출어 뒤의 말을 유저의 명령으로 보낸다."""
    return {"type": "voice", "utterance_id": utterance_id, "text": text, "at": iso(at), "speaker": speaker}


async def send_voice(user_id: str, utterance_id: str, text: str, at, speaker: str | None) -> tuple[str, str | None]:
    return await post(user_id, voice_body(utterance_id, text, at, speaker), utterance_id)


async def post(user_id: str, payload: dict, label: str) -> tuple[str, str | None]:
    url = os.environ.get("HARNESS_TRIGGER_URL") or DEFAULT_URL
    event_id = label
    headers = {"X-User-Id": user_id}
    if token := os.environ.get("INTERNAL_TOKEN"):
        headers["X-Internal-Token"] = token
    try:
        async with client() as c:
            for wait in (*RETRY_S, None):
                try:
                    r = await c.post(url, json=payload, headers=headers)
                except httpx.HTTPError as e:
                    log.warning("트리거 응답 없음 (%s): %r", event_id, e)
                else:
                    if r.status_code in STATUS:
                        return STATUS[r.status_code], r.json().get("trigger_id")
                    if r.status_code != 503:  # 400·422는 AOM 쪽 버그다. 다시 보내지 않는다 (A-2 3.2)
                        log.warning("트리거 거절 %d (%s): %s", r.status_code, event_id, r.text[:500])
                        return "failed", None
                    log.warning("트리거 503 (%s)", event_id)
                if wait is not None:
                    await sleep(wait)
    except Exception:
        log.exception("트리거 송신 오류 (%s)", event_id)
        return "failed", None
    log.warning("트리거 실패, 다시 보내지 않는다 (%s)", event_id)
    return "failed", None
