import asyncio
import os
import sys

import psycopg
import pytest

from aom import db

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
