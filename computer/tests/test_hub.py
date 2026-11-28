import asyncio

import pytest
from conftest import FakeConn

from app.hub import CallError, Hub

pytestmark = pytest.mark.anyio
ARGS = {"command": "printf ok", "timeout_s": 60}
OK = {"ok": True, "data": {}}


@pytest.fixture
def relay():
    hub = Hub()
    conn = FakeConn(hub)
    assert hub.add(conn)
    return hub, conn


async def call(hub, deadline=2):
    return await hub.call("u_1", "local", "shell", ARGS, deadline)


async def started(conn):
    await asyncio.wait_for(conn.sent_once.wait(), 1)


async def test_h1_result_and_command_ids(relay):
    hub, conn = relay
    conn.answers["shell"] = OK
    for command_id in ("c_1", "c_2"):
        assert await call(hub) == conn.result(command_id, OK)
        assert conn.sent[-1] == {"type": "run", "id": command_id, "tool": "shell", "args": ARGS}


async def test_h2_executor_errors(relay):
    hub, conn = relay
    for received, expected in (("denied", "denied"), ("weird", "failed")):
        conn.answers["shell"] = {"ok": False, "error": received, "message": "실행기 응답"}
        with pytest.raises(CallError) as exc:
            await call(hub)
        assert (exc.value.code, exc.value.message) == (expected, "실행기 응답")


async def test_h3_result_timeout_cancels_run(relay):
    hub, conn = relay
    with pytest.raises(CallError) as exc:
        await call(hub, 0.2)
    assert exc.value.code == "timeout"
    assert conn.sent[-1] == {"type": "cancel", "id": conn.sent[0]["id"]}


async def test_h4_disconnect_finishes_pending_call(relay):
    hub, conn = relay
    task = asyncio.create_task(call(hub))
    await started(conn)
    hub.remove(conn)
    with pytest.raises(CallError) as exc:
        await task
    assert exc.value.code == "executor_lost"
    assert not hub.status("u_1")["local"]["connected"]


async def test_h5_runs_are_serial(relay):
    hub, conn = relay
    first = asyncio.create_task(call(hub))
    await started(conn)
    second = asyncio.create_task(call(hub))
    await asyncio.sleep(0)
    assert conn.lock.locked() and not second.done()
    assert [message["id"] for message in conn.sent] == ["c_1"]
    conn.answers["shell"] = OK
    hub.deliver(conn, conn.result("c_1", OK))
    assert [result["id"] for result in await asyncio.gather(first, second)] == ["c_1", "c_2"]


async def test_h6_late_and_unknown_results_are_ignored(relay):
    hub, conn = relay
    conn.answers["shell"] = OK
    await call(hub)
    for command_id in ("c_1", "c_404"):
        hub.deliver(conn, conn.result(command_id, OK))
    assert not conn.pending


async def test_h7_disconnect_while_waiting_for_lock(relay):
    hub, conn = relay
    first = asyncio.create_task(call(hub))
    await started(conn)
    second = asyncio.create_task(call(hub))
    await asyncio.sleep(0)
    hub.remove(conn)
    for task, code in ((first, "executor_lost"), (second, "not_connected")):
        with pytest.raises(CallError) as exc:
            await task
        assert exc.value.code == code
    assert len(conn.sent) == 1


async def test_h8_cancellation_releases_run_slot(relay):
    hub, conn = relay
    task = asyncio.create_task(call(hub))
    await started(conn)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert conn.sent[-1] == {"type": "cancel", "id": "c_1"}
    assert not conn.pending
    conn.answers["shell"] = OK
    assert (await call(hub, 0.2))["id"] == "c_2"


async def test_h9_send_failure_releases_pending_result(relay):
    hub, conn = relay
    conn.send_error = RuntimeError("전송 연결 종료")
    with pytest.raises(CallError) as exc:
        await call(hub)
    assert exc.value.code == "executor_lost"
    assert not conn.pending


async def test_h10_deadline_includes_lock_wait(relay):
    hub, conn = relay
    first = asyncio.create_task(call(hub))
    try:
        await started(conn)
        loop = asyncio.get_running_loop()
        start = loop.time()
        with pytest.raises(CallError) as exc:
            await call(hub, 0.2)
        assert exc.value.code == "timeout"
        assert 0.15 <= loop.time() - start < 0.6
        assert [(message["type"], message["id"]) for message in conn.sent] == [("run", "c_1")]
    finally:
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
