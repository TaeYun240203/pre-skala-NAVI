import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from aom import db

T0 = datetime.fromisoformat("2026-11-28T12:40:00.000+09:00")


def run(coro):
    return asyncio.run(coro)


def test_ping(db_url):
    run(db.ping())


def test_session_roundtrip(query):
    sid = uuid.uuid4()
    run(db.insert_session(sid, "u_1", "iphone-1", T0, datetime.now(timezone.utc)))
    run(db.end_session(sid, T0 + timedelta(seconds=2.5), "stop"))
    [(started, ended, reason, received)] = query(
        "select started_at, ended_at, end_reason, received_at from aom.sessions where session_id = %s", sid
    )
    assert ended - started == timedelta(seconds=2.5)
    assert reason == "stop"
    assert received is not None


def test_location_insert(query):
    sid = uuid.uuid4()
    run(db.insert_session(sid, "u_1", "iphone-1", T0, datetime.now(timezone.utc)))
    run(db.insert_location("u_1", sid, T0, 37.4021, 127.1086, None, None))
    rows = query("select lat, lng, accuracy_m from aom.locations where session_id = %s", sid)
    assert rows == [(37.4021, 127.1086, None)]
