import asyncio
import os
import sys

import psycopg
import pytest

# psycopg async는 Windows 기본 ProactorEventLoop에서 돌지 않는다
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@pytest.fixture
def db_url():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL 없음")
    with psycopg.connect(url, autocommit=True) as conn:
        if conn.execute("select to_regclass('aom.sessions')").fetchone()[0]:
            conn.execute("truncate aom.locations, aom.sessions")
    return url


@pytest.fixture
def query(db_url):
    def run(sql, *params):
        with psycopg.connect(db_url) as conn:
            return conn.execute(sql, params).fetchall()

    return run
