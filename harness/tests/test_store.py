import json
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import asyncpg
import anyio
import pytest
import pytest_asyncio

from harness import store


class SimulatedCrash(RuntimeError):
    pass


@pytest_asyncio.fixture
async def connection(pool: asyncpg.Pool) -> AsyncIterator[asyncpg.Connection]:
    async with pool.acquire() as conn:
        yield conn


async def test_migration_is_idempotent(connection: asyncpg.Connection) -> None:
    # Given a populated schema.
    first = await store.admit_trigger(connection, "u_1", "chat", "1", {"text": "first"})
    # When the migration runs twice more.
    await store.migrate(connection)
    await store.migrate(connection)
    # Then stored data and sequence progress survive.
    assert await store.admit_trigger(connection, "u_1", "chat", "1", {}) == (first[0], True)
    second = await store.admit_trigger(connection, "u_1", "chat", "2", {})
    assert int(second[0][2:]) > int(first[0][2:])


async def test_migration_creates_nothing_outside_harness(connection: asyncpg.Connection) -> None:
    # Given no harness schema, restored by rollback even if an assertion fails.
    transaction = connection.transaction()
    await transaction.start()
    try:
        await connection.execute("DROP SCHEMA harness CASCADE")
        queries = (
            "SELECT * FROM pg_namespace WHERE nspname <> 'harness' ORDER BY oid",
            "SELECT * FROM pg_extension ORDER BY oid",
            """SELECT c.oid, c.relname, c.relkind, c.relnamespace FROM pg_class c
               JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE n.nspname <> 'harness' AND n.nspname NOT LIKE 'pg_toast%'
               ORDER BY c.oid""",
        )
        before = [await connection.fetch(query) for query in queries]
        # When startup creates the schema from scratch.
        await store.migrate(connection)
        # Then no other namespace, extension, or non-TOAST relation is created.
        assert [await connection.fetch(query) for query in queries] == before
        tables = await connection.fetch("SELECT tablename FROM pg_tables WHERE schemaname='harness'")
        memory = {"memory"} if await connection.fetchval("SELECT to_regtype('vector')") is not None else set()
        assert {row["tablename"] for row in tables} == {
            "triggers", "runs", "outbox", "schedules", "tool_effects", "run_steps", "draft_offers", "routes",
            "stock_master", "stock_watches", "stock_alerts", "kis_tokens", "hospital_offers", "briefing_seeds",
        } | memory
    finally:
        await transaction.rollback()


async def test_generated_ids_have_numeric_suffixes(connection: asyncpg.Connection) -> None:
    # Given a user with no rows.
    at = datetime(2026, 11, 29, tzinfo=UTC)
    # When the store allocates trigger, run, and schedule identifiers.
    trigger_id, _ = await store.admit_trigger(connection, "u_1", "chat", "1", {})
    run_id = await store.open_run(connection, "u_1", [trigger_id])
    schedule = await store.create_schedule(connection, "u_1", "title", "task", "once", at)
    # Then all identifiers use the contract's prefix and a positive number.
    for prefix, value in (("t", trigger_id), ("r", run_id), ("s", schedule["schedule_id"])):
        assert re.fullmatch(rf"{prefix}_[1-9][0-9]*", value)


@pytest.mark.parametrize("completed_outcome", ["replied", "silent", "error"])
async def test_users_with_pending_triggers(connection: asyncpg.Connection, completed_outcome: str) -> None:
    # Given duplicate pending users, an unfinished run, and a completed-only user.
    for user_id, source in (("u_2", "1"), ("u_1", "1"), ("u_1", "2"), ("u_3", "1")):
        trigger_id, _ = await store.admit_trigger(connection, user_id, "chat", source, {})
        if user_id in {"u_2", "u_3"}:
            run_id = await store.open_run(connection, user_id, [trigger_id])
            if user_id == "u_3":
                await store.finish_run(connection, user_id, run_id, completed_outcome)
    # When recovery discovers users needing work.
    users = await store.users_with_pending_triggers(connection)
    # Then each pending user appears once, including the unfinished run's owner.
    assert users == ["u_1", "u_2"]


async def test_users_with_pending_triggers_when_empty(connection: asyncpg.Connection) -> None:
    # Given an empty trigger table, when recovery scans it, then no users need work.
    assert await store.users_with_pending_triggers(connection) == []


async def test_type_rejects_unknown_value(connection: asyncpg.Connection) -> None:
    # Given an empty trigger table, when an invalid type is admitted.
    with pytest.raises(asyncpg.CheckViolationError) as caught:
        await store.admit_trigger(connection, "u_1", "unknown", "1", {})
    # Then PostgreSQL rejects it at the type constraint.
    assert caught.value.constraint_name == "triggers_type_check"


async def test_admit_duplicate_returns_first_id(connection: asyncpg.Connection) -> None:
    # Given a trigger with its original body.
    first = await store.admit_trigger(connection, "u_1", "chat", "1", {"text": "original"})
    # When the same source arrives with changed content.
    duplicate = await store.admit_trigger(connection, "u_1", "chat", "1", {"text": "changed"})
    # Then the first id and body win.
    assert first[1] is False
    assert duplicate == (first[0], True)
    rows = await store.pending_triggers(connection, "u_1")
    assert len(rows) == 1
    assert json.loads(rows[0]["body"]) == {"text": "original"}


async def test_same_source_key_other_user_is_new(connection: asyncpg.Connection) -> None:
    # Given another user's source key.
    first = await store.admit_trigger(connection, "u_1", "chat", "1", {})
    # When a second user submits that key.
    second = await store.admit_trigger(connection, "u_2", "chat", "1", {})
    # Then it is a new trigger.
    assert second[1] is False
    assert first[0] != second[0]


async def test_pending_triggers_orders_numeric_ids(connection: asyncpg.Connection) -> None:
    # Given tied timestamps, another user, and a finished trigger.
    await connection.execute("""
        INSERT INTO harness.triggers (trigger_id,user_id,type,source_key,body,received_at,outcome)
        VALUES ('t_10','u_1','chat','10','{}','2026-11-28','replied'),
               ('t_9','u_1','chat','9','{}','2026-11-28',NULL),
               ('t_11','u_1','chat','11','{}','2026-11-28',NULL),
               ('t_12','u_2','chat','12','{}','2026-11-27',NULL),
               ('t_13','u_1','chat','13','{}','2026-11-27',NULL)
    """)
    # When pending work is loaded for one user.
    rows = await store.pending_triggers(connection, "u_1")
    # Then arrival time wins, with numeric ids breaking ties.
    assert [row["trigger_id"] for row in rows] == ["t_13", "t_9", "t_11"]


@pytest.mark.parametrize("outcome", ["replied", "silent", "error"])
async def test_finish_run_sets_all_member_outcomes(connection: asyncpg.Connection, outcome: str) -> None:
    # Given two members and an unrelated user's trigger.
    ids = [(await store.admit_trigger(connection, "u_1", "chat", str(i), {}))[0] for i in range(2)]
    await store.admit_trigger(connection, "u_2", "chat", "0", {})
    run_id = await store.open_run(connection, "u_1", ids, model="scripted")
    assert (await store.find_open_run(connection, "u_1", run_id))["trigger_ids"] == ids
    assert all(row["run_id"] == run_id for row in await store.pending_triggers(connection, "u_1"))
    # When the run finishes.
    assert await store.finish_run(connection, "u_1", run_id, outcome, tokens_in=7, tokens_out=3, error="failure" if outcome == "error" else None)
    # Then every member shares the result and the other user is untouched.
    rows = await connection.fetch("SELECT outcome FROM harness.triggers WHERE user_id='u_1'")
    assert [row["outcome"] for row in rows] == [outcome, outcome]
    assert len(await store.pending_triggers(connection, "u_2")) == 1
    assert await store.find_open_run(connection, "u_1", run_id) is None
    run = await connection.fetchrow("SELECT * FROM harness.runs WHERE user_id='u_1' AND run_id=$1", run_id)
    assert (run["tokens_in"], run["tokens_out"], run["model"]) == (7, 3, "scripted")
    assert run["ended_at"] is not None


async def test_outcome_rejects_unknown_value(connection: asyncpg.Connection) -> None:
    # Given an open run.
    trigger_id, _ = await store.admit_trigger(connection, "u_1", "chat", "1", {})
    run_id = await store.open_run(connection, "u_1", [trigger_id])
    # When an invalid outcome is persisted.
    with pytest.raises(asyncpg.CheckViolationError) as caught:
        await store.finish_run(connection, "u_1", run_id, "done")
    assert caught.value.constraint_name == "triggers_outcome_check"
    # Then the transaction leaves both the run and trigger pending.
    assert await store.find_open_run(connection, "u_1", run_id) is not None
    assert [row["trigger_id"] for row in await store.pending_triggers(connection, "u_1")] == [trigger_id]


async def test_duplicate_source_key_constraint(connection: asyncpg.Connection) -> None:
    # Given an admitted source.
    await store.admit_trigger(connection, "u_1", "chat", "1", {})
    # When a direct insert attempts to bypass admission deduplication.
    with pytest.raises(asyncpg.UniqueViolationError):
        await connection.execute("INSERT INTO harness.triggers VALUES ('t_duplicate','u_1','chat','1','{}',now(),NULL,NULL)")
    # Then the unique constraint has rejected the duplicate.


async def test_recent_proactive_is_per_user(connection: asyncpg.Connection) -> None:
    # Given messages around a fixed 24-hour window.
    now = datetime(2026, 11, 28, 12, tzinfo=UTC)
    for i in range(8):
        await store.add_outbox(connection, "u_1", i, "proactive", "t_1", str(i), now - timedelta(hours=i))
    await store.add_outbox(connection, "u_1", 10, "reply", "t_1", "reply", now)
    await store.add_outbox(connection, "u_1", 11, "proactive", "t_1", "old", now - timedelta(hours=25))
    await store.add_outbox(connection, "u_1", 12, "proactive", "t_1", "future", now + timedelta(hours=1))
    await store.add_outbox(connection, "u_2", 0, "proactive", "t_2", "private", now)
    # When recent proactive messages are requested.
    rows = await store.recent_proactive(connection, "u_1", now=now)
    # Then only the newest five eligible messages of this user are returned.
    assert [row["message_id"] for row in rows] == [0, 1, 2, 3, 4]


async def test_outbox_duplicate_keeps_first_message(connection: asyncpg.Connection) -> None:
    # Given a delivered message.
    at = datetime(2026, 11, 28, tzinfo=UTC)
    await store.add_outbox(connection, "u_1", 1, "proactive", "t_1", "first", at)
    # When delivery is replayed.
    await store.add_outbox(connection, "u_1", 1, "proactive", "t_1", "changed", at)
    # Then the original message remains alone.
    rows = await store.recent_proactive(connection, "u_1", now=at)
    assert [row["text"] for row in rows] == ["first"]


async def test_schedule_crud_is_per_user(connection: asyncpg.Connection) -> None:
    # Given two schedules out of chronological insertion order.
    at = datetime(2026, 11, 29, tzinfo=UTC)
    later = await store.create_schedule(connection, "u_1", "later", "task", "daily", at + timedelta(days=1))
    earlier = await store.create_schedule(connection, "u_1", "earlier", "task", "once", at, created_from=5)
    # When the owning user changes and lists the schedule.
    changed = await store.update_schedule(connection, "u_1", earlier["schedule_id"], enabled=False)
    rows = await store.list_schedules(connection, "u_1")
    # Then schedules are ordered and retain their fields.
    assert changed["enabled"] is False
    assert [row["schedule_id"] for row in rows] == [earlier["schedule_id"], later["schedule_id"]]
    assert earlier["schedule_id"].startswith("s_") and earlier["schedule_id"][2:].isdigit()
    assert (await store.get_schedule(connection, "u_1", earlier["schedule_id"]))["created_from"] == 5


async def test_other_user_cannot_access_schedule(connection: asyncpg.Connection) -> None:
    # Given another user's schedule.
    row = await store.create_schedule(connection, "u_1", "title", "task", "once", datetime(2026, 11, 29, tzinfo=UTC))
    # When the wrong user attempts CRUD operations.
    assert await store.get_schedule(connection, "u_2", row["schedule_id"]) is None
    assert await store.update_schedule(connection, "u_2", row["schedule_id"], enabled=False) is None
    assert await store.delete_schedule(connection, "u_2", row["schedule_id"]) is False
    # Then only the owner can delete it.
    assert await store.list_schedules(connection, "u_2") == []
    assert await store.delete_schedule(connection, "u_1", row["schedule_id"]) is True


async def test_step_and_effect_preserve_first_result(connection: asyncpg.Connection) -> None:
    # Given a run with durable replay data.
    trigger_id, _ = await store.admit_trigger(connection, "u_1", "chat", "1", {})
    run_id = await store.open_run(connection, "u_1", [trigger_id])
    await store.put_step(connection, "u_1", run_id, 1, {"text": "first"})
    await store.put_effect(connection, "u_1", run_id, "schedule_create", 1, {"id": "s_1"})
    # When replay supplies different content at the same positions.
    await store.put_step(connection, "u_1", run_id, 1, {"text": "changed"})
    await store.put_effect(connection, "u_1", run_id, "schedule_create", 1, {"id": "s_2"})
    # Then first results win and another user cannot read or overwrite them.
    assert await store.get_step(connection, "u_1", run_id, 1) == {"text": "first"}
    assert await store.get_effect(connection, "u_1", run_id, "schedule_create", 1) == {"id": "s_1"}
    assert await store.get_step(connection, "u_2", run_id, 1) is None
    assert await store.get_effect(connection, "u_2", run_id, "schedule_create", 1) is None
    assert await store.put_step(connection, "u_2", run_id, 2, {}) is False
    assert await store.put_effect(connection, "u_2", run_id, "schedule_create", 2, {}) is False


async def test_store_writes_join_callers_transaction(connection: asyncpg.Connection) -> None:
    # Given a caller-owned transaction for a schedule and its journal.
    trigger_id, _ = await store.admit_trigger(connection, "u_1", "chat", "1", {})
    run_id = await store.open_run(connection, "u_1", [trigger_id])
    # When the caller aborts after both writes.
    with pytest.raises(SimulatedCrash):
        async with connection.transaction():
            await store.create_schedule(connection, "u_1", "title", "task", "once", datetime(2026, 11, 29, tzinfo=UTC))
            await store.put_effect(connection, "u_1", run_id, "schedule_create", 1, {"ok": True})
            raise SimulatedCrash
    # Then neither the effect nor journal survives.
    assert await store.list_schedules(connection, "u_1") == []
    assert await store.get_effect(connection, "u_1", run_id, "schedule_create", 1) is None


async def test_concurrent_admission_returns_one_id(pool: asyncpg.Pool) -> None:
    # Given two independent connections poised to admit one source.
    ready = [anyio.Event(), anyio.Event()]
    release = anyio.Event()
    results: list[tuple[str, bool]] = []

    async def admit(index: int) -> None:
        async with pool.acquire() as conn:
            ready[index].set()
            await release.wait()
            results.append(await store.admit_trigger(conn, "u_1", "chat", "race", {}))

    # When both requests proceed, bounded by a failure deadline.
    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(admit, 0)
            tasks.start_soon(admit, 1)
            for signal in ready:
                await signal.wait()
            release.set()
    # Then exactly one admission is new and both callers see its id.
    assert len({result[0] for result in results}) == 1
    assert sorted(result[1] for result in results) == [False, True]


async def test_run_operations_are_per_user(connection: asyncpg.Connection) -> None:
    # Given another user's pending trigger.
    trigger_id, _ = await store.admit_trigger(connection, "u_1", "chat", "1", {})
    # When a different user attempts to create a run for it.
    with pytest.raises(store.InvalidRunMembers):
        await store.open_run(connection, "u_2", [trigger_id])
    # Then the owner can still open it, and only the owner can find or finish it.
    run_id = await store.open_run(connection, "u_1", [trigger_id])
    assert await store.find_open_run(connection, "u_2", run_id) is None
    assert await store.finish_run(connection, "u_2", run_id, "replied") is False
    assert await store.find_open_run(connection, "u_1", run_id) is not None
    assert await connection.fetchval("SELECT count(*) FROM harness.runs WHERE user_id='u_2'") == 0


async def test_effect_keys_include_tool_and_sequence(connection: asyncpg.Connection) -> None:
    # Given one journal entry.
    trigger_id, _ = await store.admit_trigger(connection, "u_1", "chat", "1", {})
    run_id = await store.open_run(connection, "u_1", [trigger_id])
    await store.put_effect(connection, "u_1", run_id, "schedule_create", 1, {"id": "s_1"})
    # When another tool or another sequence records a result.
    await store.put_effect(connection, "u_1", run_id, "memory_add", 1, {"id": "m_1"})
    await store.put_effect(connection, "u_1", run_id, "schedule_create", 2, {"id": "s_2"})
    # Then the independent keys return independent results.
    assert await store.get_effect(connection, "u_1", run_id, "memory_add", 1) == {"id": "m_1"}
    assert await store.get_effect(connection, "u_1", run_id, "schedule_create", 2) == {"id": "s_2"}


async def test_same_source_key_other_type_is_new(connection: asyncpg.Connection) -> None:
    # Given a chat source key.
    first = await store.admit_trigger(connection, "u_1", "chat", "1", {})
    # When another trigger type uses the same source key.
    second = await store.admit_trigger(connection, "u_1", "aom", "1", {})
    # Then the type participates in the deduplication key.
    assert second[1] is False
    assert second[0] != first[0]
