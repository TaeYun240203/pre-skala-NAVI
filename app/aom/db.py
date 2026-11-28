import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

CONTEXT_KEYS = ("who", "where", "what", "how", "why", "detail")

SCHEMA = """
CREATE SCHEMA IF NOT EXISTS aom;
CREATE TABLE IF NOT EXISTS aom.sessions (
  session_id uuid PRIMARY KEY,
  user_id text NOT NULL,
  device_id text NOT NULL,
  started_at timestamptz NOT NULL,
  received_at timestamptz NOT NULL,
  ended_at timestamptz,
  end_reason text
);
CREATE TABLE IF NOT EXISTS aom.locations (
  id bigserial PRIMARY KEY,
  user_id text NOT NULL,
  session_id uuid NOT NULL REFERENCES aom.sessions,
  at timestamptz NOT NULL,
  lat double precision NOT NULL,
  lng double precision NOT NULL,
  accuracy_m double precision,
  speed_mps double precision
);
CREATE INDEX IF NOT EXISTS locations_user_at ON aom.locations (user_id, at);
CREATE TABLE IF NOT EXISTS aom.transcripts (
  id bigserial PRIMARY KEY,
  user_id text NOT NULL,
  session_id uuid NOT NULL REFERENCES aom.sessions,
  device_id text NOT NULL,
  start timestamptz NOT NULL,
  "end" timestamptz NOT NULL,
  speaker text,
  text text NOT NULL,
  stt text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS transcripts_user_start ON aom.transcripts (user_id, start);
CREATE SEQUENCE IF NOT EXISTS aom.event_no;
CREATE TABLE IF NOT EXISTS aom.events (
  event_id text PRIMARY KEY DEFAULT 'e_' || nextval('aom.event_no'),
  user_id text NOT NULL,
  session_id uuid NOT NULL REFERENCES aom.sessions,
  kind text NOT NULL CHECK (kind IN ('state', 'event')),
  category text NOT NULL CHECK (category IN ('schedule', 'promise', 'person', 'todo', 'other')),
  when_start timestamptz NOT NULL,
  when_end timestamptz NOT NULL,
  context jsonb NOT NULL,
  current_state text NOT NULL,
  called boolean NOT NULL,
  reason text NOT NULL,
  prompt text NOT NULL CHECK (char_length(prompt) <= 2000),
  trigger_status text,
  trigger_id text,
  stage_ms jsonb NOT NULL,
  models jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS events_user_when ON aom.events (user_id, when_start);
CREATE TABLE IF NOT EXISTS aom.config (
  key text PRIMARY KEY,
  value text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
"""

_schema_ready = False
_conn = _loop = _lock = None


# ponytail: 프로세스에 연결 하나, 한 번에 한 질의. 시연 규모(기기 몇 대)면 충분, 줄이 밀리면 세션당 연결로
@asynccontextmanager
async def connect():
    """연결 하나를 오래 쓴다. 새 연결은 한 번에 약 47ms라 저장·트리거 예산(0.5초)을 먹는다."""
    global _schema_ready, _conn, _loop, _lock
    loop = asyncio.get_running_loop()
    if _loop is not loop:  # 테스트는 이벤트 루프가 바뀐다. 앞 루프의 연결은 못 쓴다
        if _conn is not None:
            _conn.pgconn.finish()
        _conn, _loop, _lock = None, loop, asyncio.Lock()
    async with _lock:
        if _conn is not None:
            try:  # 쉬는 동안 끊겼으면 다시 잇는다. 끊긴 연결로 저장을 잃지 않게 쓸 때마다 본다(약 1ms)
                await _conn.execute("SELECT 1")
            except psycopg.Error:
                _conn.pgconn.finish()
                _conn = None
        if _conn is None:
            _conn = await psycopg.AsyncConnection.connect(
                os.environ["DATABASE_URL"], autocommit=True, connect_timeout=5)
        if not _schema_ready:
            await _conn.execute(SCHEMA)
            _schema_ready = True
        yield _conn


async def ping() -> None:
    async with connect() as conn:
        await conn.execute("SELECT 1")


async def insert_session(
    session_id: UUID, user_id: str, device_id: str, started_at: datetime, received_at: datetime
) -> None:
    async with connect() as conn:
        await conn.execute(
            "INSERT INTO aom.sessions (session_id, user_id, device_id, started_at, received_at)"
            " VALUES (%s, %s, %s, %s, %s)",
            (session_id, user_id, device_id, started_at, received_at),
        )


async def end_session(session_id: UUID, ended_at: datetime, end_reason: str) -> None:
    async with connect() as conn:
        await conn.execute(
            "UPDATE aom.sessions SET ended_at = %s, end_reason = %s WHERE session_id = %s",
            (ended_at, end_reason, session_id),
        )


async def insert_location(
    user_id: str,
    session_id: UUID,
    at: datetime,
    lat: float,
    lng: float,
    accuracy_m: float | None,
    speed_mps: float | None,
) -> None:
    async with connect() as conn:
        await conn.execute(
            "INSERT INTO aom.locations (user_id, session_id, at, lat, lng, accuracy_m, speed_mps)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (user_id, session_id, at, lat, lng, accuracy_m, speed_mps),
        )


async def get_config(key: str) -> str | None:
    async with connect() as conn:
        cur = await conn.execute("SELECT value FROM aom.config WHERE key = %s", (key,))
        row = await cur.fetchone()
    return row[0] if row else None


async def set_config(key: str, value: str) -> None:
    async with connect() as conn:
        await conn.execute(
            "INSERT INTO aom.config (key, value) VALUES (%s, %s)"
            " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
            (key, value),
        )


async def insert_transcript(
    user_id: str,
    session_id: UUID,
    device_id: str,
    start: datetime,
    end: datetime,
    speaker: str | None,
    text: str,
    stt: str,
) -> None:
    async with connect() as conn:
        await conn.execute(
            'INSERT INTO aom.transcripts (user_id, session_id, device_id, start, "end", speaker, text, stt)'
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (user_id, session_id, device_id, start, end, speaker, text, stt),
        )


async def insert_event(user_id: str, session_id: UUID, change: dict, models: dict) -> str:
    """⑥ 판단이 끝난 변화 한 줄 (A-1 2.4). trigger_status·trigger_id는 비워 둔다. event_id를 돌려준다."""
    async with connect() as conn:
        cur = await conn.execute(
            "INSERT INTO aom.events (user_id, session_id, kind, category, when_start, when_end, context,"
            " current_state, called, reason, prompt, stage_ms, models)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING event_id",
            (user_id, session_id, change["kind"], change["category"], change["when_start"], change["when_end"],
             Jsonb({k: change[k] for k in CONTEXT_KEYS}), change["current_state"], change["called"],
             change["reason"], change["prompt"], Jsonb(change["stage_ms"]), Jsonb(models)),
        )
        return (await cur.fetchone())[0]


async def finish_event(event_id: str, stage_ms: dict, trigger_status: str | None = None,
                       trigger_id: str | None = None, filled: dict | None = None) -> None:
    """저장 뒤에 아는 값(save·trigger 시간, 트리거 결과, 뒤에 채운 칸)을 한 번에 고친다 (A-2 3.1)."""
    f = filled or {}
    async with connect() as conn:
        await conn.execute(
            "UPDATE aom.events SET stage_ms = %s, trigger_status = %s, trigger_id = %s,"
            " context = COALESCE(%s, context), current_state = COALESCE(%s, current_state),"
            " reason = COALESCE(%s, reason) WHERE event_id = %s",
            (Jsonb(stage_ms), trigger_status, trigger_id, Jsonb({k: f[k] for k in CONTEXT_KEYS}) if f else None,
             f.get("current_state"), f.get("reason"), event_id))


async def load_context(user_id: str, since: datetime) -> tuple[str, datetime | None, list]:
    """직전 상태(가장 최근 state, 세션 무관)와 since 뒤 사건들 (A-8 2.5)."""
    async with connect() as conn:
        cur = await conn.execute(
            "SELECT current_state, when_end FROM aom.events WHERE user_id = %s AND kind = 'state'"
            " ORDER BY when_end DESC LIMIT 1", (user_id,))
        state = await cur.fetchone()
        cur = await conn.execute(
            "SELECT when_end, category, context->>'what', called FROM aom.events"
            " WHERE user_id = %s AND kind = 'event' AND when_end >= %s ORDER BY when_end", (user_id, since))
        recent = [tuple(r) for r in await cur.fetchall()]
    text, at = state or ("", None)
    return text, at, recent
