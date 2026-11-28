import asyncio
import os
import sys

import httpx
import psycopg
import pytest

from aom import db, detect, trigger

# psycopg async는 Windows 기본 ProactorEventLoop에서 돌지 않는다
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@pytest.fixture
def db_url():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL 없음")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop schema if exists aom cascade")
    db._schema_ready = False
    asyncio.run(db.ping())  # 스키마를 새로 만든다
    return url


@pytest.fixture
def query(db_url):
    def run(sql, *params):
        with psycopg.connect(db_url) as conn:
            return conn.execute(sql, params).fetchall()

    return run


FILLED = {"reason": "채운 까닭", "who": "채운 사람", "where": "", "how": "", "why": "", "detail": "",
          "current_state": "채운 상태"}


@pytest.fixture(autouse=True)
def filled(monkeypatch):
    """부른 일의 나머지 칸을 채우는 LLM 호출 대신. 받은 입력은 list에 남는다. 테스트는 ask를 따로 바꿔 끼운다."""
    inputs = []

    async def fake(instructions, schema, user_input, timeout, stop=None, tier=None):
        inputs.append(user_input)
        return dict(FILLED)

    monkeypatch.setattr(detect, "complete", fake, raising=False)
    return inputs


@pytest.fixture(autouse=True)
def harness(monkeypatch):
    """하네스 대신. replies는 (상태 코드, 본문) 또는 예외, 비면 202. 재시도 기다림은 sleeps에 적고 바로 지나간다."""

    class Fake:
        def __init__(self):
            self.requests, self.replies, self.sleeps, self.delay = [], [], [], 0

        async def handle(self, request):
            self.requests.append(request)
            await asyncio.sleep(self.delay)
            reply = self.replies.pop(0) if self.replies else (
                202, {"trigger_id": f"t_{len(self.requests)}", "duplicate": False})
            if isinstance(reply, Exception):
                raise reply
            return httpx.Response(reply[0], json=reply[1])

        async def sleep(self, seconds):
            self.sleeps.append(seconds)

    fake = Fake()
    monkeypatch.setattr(trigger, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)),
                        raising=False)
    monkeypatch.setattr(trigger, "sleep", fake.sleep, raising=False)
    return fake
