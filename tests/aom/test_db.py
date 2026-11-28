import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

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


def event(**over):
    out = {"kind": "event", "category": "schedule", "when_start": T0, "when_end": T0 + timedelta(seconds=2),
           "who": "교수", "where": "강의실", "what": "12월 3일(목) 휴강", "how": "", "why": "학회", "detail": "",
           "current_state": "강의를 듣는 중", "called": True, "reason": "일정 변경", "prompt": "메모",
           "stage_ms": {"stt": 700, "detect": 1500, "gate": 0}}
    out.update(over)
    return out


def new_session(user_id="u_1"):
    sid = uuid.uuid4()
    run(db.insert_session(sid, user_id, "iphone-1", T0, datetime.now(timezone.utc)))
    return sid


def test_event_roundtrip(query):
    sid = new_session()
    models = {"stt": "soniox/stt-rt-v6", "detect": "gpt-6-luna"}
    e1 = run(db.insert_event("u_1", sid, event(), models))
    e2 = run(db.insert_event("u_1", sid, event(kind="state", category="other", called=False, prompt=""), models))
    assert e1.startswith("e_") and e2.startswith("e_") and e1 != e2
    run(db.finish_event(e1, {"stt": 700, "detect": 1500, "gate": 0, "save": 12}))
    [(ctx, stage, mods, status, tid, called)] = query(
        "select context, stage_ms, models, trigger_status, trigger_id, called from aom.events where event_id = %s", e1)
    assert ctx == {"who": "교수", "where": "강의실", "what": "12월 3일(목) 휴강", "how": "", "why": "학회", "detail": ""}
    assert stage["save"] == 12 and mods == models
    assert (status, tid, called) == (None, None, True)
    run(db.finish_event(e1, {"save": 12, "trigger": 30}, "sent", "t_8812"))  # UPDATE 하나로 셋 다
    assert query("select stage_ms, trigger_status, trigger_id from aom.events where event_id = %s", e1) == [
        ({"save": 12, "trigger": 30}, "sent", "t_8812")]


@pytest.mark.parametrize("category", ["interest", "care"])
def test_event_new_category_roundtrip(query, category):
    sid = new_session()
    eid = run(db.insert_event("u_1", sid, event(category=category), {}))
    assert query("select category from aom.events where event_id = %s", eid) == [(category,)]


def test_event_check_prompt_len(db_url):
    sid = new_session()
    with pytest.raises(psycopg.errors.CheckViolation):
        run(db.insert_event("u_1", sid, event(prompt="가" * 2001), {}))


def test_existing_category_constraint_upgrades(db_url, query):
    sid = new_session()
    original = run(db.insert_event("u_1", sid, event(), {}))
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute("ALTER TABLE aom.events DROP CONSTRAINT events_category_check")
        conn.execute("ALTER TABLE aom.events ADD CONSTRAINT events_category_check "
                     "CHECK (category IN ('schedule', 'promise', 'person', 'todo', 'other'))")
    db._schema_ready = False
    run(db.ping())
    eid = run(db.insert_event("u_1", sid, event(category="care"), {}))
    assert query("select event_id, category from aom.events order by event_id") == [
        (original, "schedule"), (eid, "care")]


def test_load_context(db_url):
    old, now = new_session(), new_session()
    run(db.insert_event("u_1", old, event(kind="state", category="other", current_state="집에서 쉬는 중",
                                          when_end=T0 - timedelta(hours=3)), {}))
    run(db.insert_event("u_1", old, event(kind="state", category="other", current_state="강의를 듣는 중",
                                          when_end=T0 - timedelta(hours=1)), {}))
    run(db.insert_event("u_1", old, event(what="오래된 일", when_end=T0 - timedelta(hours=2)), {}))
    run(db.insert_event("u_1", now, event(what="새 일", called=False, when_end=T0 - timedelta(minutes=5)), {}))
    run(db.insert_event("u_2", now, event(kind="state", category="other", current_state="남의 상태"), {}))
    state, state_at, recent = run(db.load_context("u_1", T0 - timedelta(minutes=30)))
    assert (state, state_at) == ("강의를 듣는 중", T0 - timedelta(hours=1))
    assert recent == [(T0 - timedelta(minutes=5), "schedule", "새 일", False)]
    assert run(db.load_context("u_9", T0)) == ("", None, [])


def test_connection_reused(db_url):
    """연결 하나를 오래 쓴다 (새 연결은 한 번에 약 47ms, 저장·트리거 예산 0.5초를 먹는다)."""
    async def pids():
        out = []
        for _ in range(2):
            async with db.connect() as conn:
                out.append((await (await conn.execute("select pg_backend_pid()")).fetchone())[0])
        return out

    a, b = run(pids())
    assert a == b


def test_reconnects_after_drop(db_url, query):
    """쉬는 동안 연결이 끊겨 있어도 다음 저장을 잃지 않는다."""
    async def main():
        async with db.connect() as conn:
            pid = (await (await conn.execute("select pg_backend_pid()")).fetchone())[0]
        query("select pg_terminate_backend(%s)", pid)
        await db.ping()
        async with db.connect() as conn:
            return pid, (await (await conn.execute("select pg_backend_pid()")).fetchone())[0]

    old, new = run(main())
    assert old != new
