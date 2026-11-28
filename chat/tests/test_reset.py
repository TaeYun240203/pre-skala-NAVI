import os
import re
from pathlib import Path

import psycopg
import pytest
from conftest import send

REPO = Path(__file__).resolve().parents[2]
HARNESS_SQL = REPO / "harness/src/harness/migrations/001_init.sql"
AOM_DB = REPO / "app/aom/db.py"


def reset(client, user_id, body=None):
    return client.post(
        "/chat/v1/reset",
        headers={"X-User-Id": user_id},
        json={"confirm": user_id} if body is None else body,
    )


def read(client, user_id):
    return client.get("/chat/v1/messages", headers={"X-User-Id": user_id}).json()["messages"]


def test_reset_clears_only_the_caller_and_keeps_ids_growing(client):
    for n in range(3):
        assert send(client, "u_1", f"글 {n}", f"c{n}").status_code == 201
    assert send(client, "u_2", "남의 글", "c0").status_code == 201

    response = reset(client, "u_1")

    assert response.status_code == 200
    body = response.json()
    assert body["deleted"]["chat.messages"] == 3
    assert (body["message"]["id"], body["message"]["role"]) == (4, "agent")
    assert [message["id"] for message in read(client, "u_1")] == [4]
    assert [message["text"] for message in read(client, "u_2")] == ["남의 글"]
    assert send(client, "u_1", "다시", "c9").json()["message"]["id"] == 5


def test_reset_needs_the_callers_own_id(client):
    assert send(client, "u_1", "글", "c0").status_code == 201
    for body in ({}, {"confirm": "u_2"}, {"confirm": ""}):
        assert reset(client, "u_1", body).status_code == 422
    assert len(read(client, "u_1")) == 1


def test_reset_with_nothing_leaves_no_marker(client):
    body = reset(client, "u_3").json()
    assert body["message"] is None
    assert body["deleted"]["chat.messages"] == 0
    assert read(client, "u_3") == []


def test_clear_removes_only_the_callers_chat_and_leaves_a_clear_marker(client):
    for n in range(3):
        assert send(client, "u_1", f"글 {n}", f"c{n}").status_code == 201
    assert send(client, "u_2", "남의 글", "c0").status_code == 201

    response = client.post("/chat/v1/clear", headers={"X-User-Id": "u_1"})

    assert response.status_code == 200
    body = response.json()
    assert body["deleted"] == 3
    assert (body["message"]["id"], body["message"]["role"], body["message"]["kind"]) == (4, "agent", "clear")
    assert [message["id"] for message in read(client, "u_1")] == [4]
    assert [message["text"] for message in read(client, "u_2")] == ["남의 글"]
    assert send(client, "u_1", "다시", "c9").json()["message"]["id"] == 5


def test_clear_with_nothing_leaves_no_marker(client):
    body = client.post("/chat/v1/clear", headers={"X-User-Id": "u_3"}).json()
    assert body == {"deleted": 0, "message": None}
    assert read(client, "u_3") == []


@pytest.mark.skipif(not (HARNESS_SQL.exists() and AOM_DB.exists()), reason="하네스와 AOM의 표 정의가 옆에 없다")
def test_reset_clears_harness_and_aom_rows_in_the_same_db(client):
    """배포에서는 세 서비스가 한 DB를 쓴다. 두 서비스의 실제 표 정의로 지우는 순서와 칸 이름을 확인한다."""
    aom_sql = re.search(r'SCHEMA = """(.*?)"""', AOM_DB.read_text(encoding="utf-8"), re.DOTALL).group(1)
    counts = (
        "SELECT (SELECT count(*) FROM harness.memory WHERE user_id = %(u)s)"
        " + (SELECT count(*) FROM harness.schedules WHERE user_id = %(u)s)"
        " + (SELECT count(*) FROM harness.runs WHERE user_id = %(u)s)"
        " + (SELECT count(*) FROM harness.run_steps WHERE run_id = %(r)s)"
        " + (SELECT count(*) FROM harness.triggers WHERE user_id = %(u)s)"
        " + (SELECT count(*) FROM aom.events WHERE user_id = %(u)s)"
        " + (SELECT count(*) FROM aom.sessions WHERE user_id = %(u)s)"
    )
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS harness CASCADE")
        conn.execute("DROP SCHEMA IF EXISTS aom CASCADE")
        try:
            conn.execute(HARNESS_SQL.read_text(encoding="utf-8"))
            conn.execute("CREATE TABLE harness.memory (user_id text NOT NULL, text text NOT NULL)")  # 실제 표는 pgvector가 든다
            conn.execute("CREATE SCHEMA aom")
            conn.execute(aom_sql)
            for user, run, session in (("u_1", "r_1", "00000000-0000-0000-0000-000000000001"),
                                       ("u_2", "r_2", "00000000-0000-0000-0000-000000000002")):
                conn.execute("INSERT INTO harness.memory VALUES (%s, '휴강')", (user,))
                conn.execute(
                    "INSERT INTO harness.schedules (user_id, title, task, repeat, next_at)"
                    " VALUES (%s, '알람', '깨운다', 'weekdays', now())", (user,))
                conn.execute("INSERT INTO harness.runs (run_id, user_id, trigger_ids) VALUES (%s, %s, '{}')", (run, user))
                conn.execute("INSERT INTO harness.run_steps (run_id, step, reply) VALUES (%s, 1, '{}')", (run,))
                conn.execute(
                    "INSERT INTO harness.triggers (user_id, type, source_key, body) VALUES (%s, 'aom', 'k', '{}')", (user,))
                conn.execute(
                    "INSERT INTO aom.sessions (session_id, user_id, device_id, started_at, received_at)"
                    " VALUES (%s, %s, 'd', now(), now())", (session, user))
                conn.execute(
                    "INSERT INTO aom.events (user_id, session_id, kind, category, context, current_state,"
                    " when_start, when_end, called, reason, prompt, models, stage_ms)"
                    " VALUES (%s, %s, 'event', 'schedule', '{}', '', now(), now(), true, '', '', '{}', '{}')",
                    (user, session))

            body = reset(client, "u_1").json()

            assert body["deleted"]["harness.memory"] == 1
            assert body["deleted"]["harness.run_steps"] == 1
            assert body["deleted"]["aom.sessions"] == 1
            assert conn.execute(counts, {"u": "u_1", "r": "r_1"}).fetchone()[0] == 0
            assert conn.execute(counts, {"u": "u_2", "r": "r_2"}).fetchone()[0] == 7
        finally:
            conn.execute("DROP SCHEMA IF EXISTS harness CASCADE")
            conn.execute("DROP SCHEMA IF EXISTS aom CASCADE")
