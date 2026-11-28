import os
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID

import psycopg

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
CREATE TABLE IF NOT EXISTS aom.config (
  key text PRIMARY KEY,
  value text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
"""

_schema_ready = False


# ponytail: 호출마다 새 연결. 시연 규모(기기 몇 대)면 충분, 느리면 세션당 연결 하나로
@asynccontextmanager
async def connect():
    global _schema_ready
    async with await psycopg.AsyncConnection.connect(
        os.environ["DATABASE_URL"], autocommit=True, connect_timeout=5
    ) as conn:
        if not _schema_ready:
            await conn.execute(SCHEMA)
            _schema_ready = True
        yield conn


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
