"""Restart recovery (C §3.6): requeue every admitted trigger that has no outcome yet.

Per user, open runs (no `ended_at`) go first as their frozen batch with the same run_id;
`turn.py` replays their stored steps without asking the model. The remaining pending
triggers follow in `received_at` order. Runs only enqueue; turns proceed in the workers.
"""

import logging

import asyncpg

from harness import store
from harness.queue import UserQueues

log = logging.getLogger("harness.recovery")


async def recover(pool: asyncpg.Pool, queues: UserQueues) -> None:
    runs = triggers = 0
    async with pool.acquire() as connection:
        users = await store.users_with_pending_triggers(connection)
        plans = [(user_id, *await _plan(connection, user_id)) for user_id in users]
    for user_id, open_runs, waiting in plans:
        for run in open_runs:
            await queues.enqueue_run(user_id, run["run_id"], run["trigger_ids"])
        for trigger_id in waiting:
            await queues.enqueue(user_id, trigger_id)
        runs += len(open_runs)
        triggers += len(waiting)
    log.info("recovery queued users=%d open_runs=%d triggers=%d", len(users), runs, triggers)


async def _plan(connection: asyncpg.Connection, user_id: str) -> tuple[list[asyncpg.Record], list[str]]:
    open_runs: dict[str, asyncpg.Record] = {}
    waiting: list[str] = []
    for row in await store.pending_triggers(connection, user_id):
        if row["run_id"] is None:
            waiting.append(row["trigger_id"])
        elif row["run_id"] not in open_runs:
            run = await store.find_open_run(connection, user_id, row["run_id"])
            if run is None:
                log.warning("pending trigger in an ended run user_id=%s trigger_id=%s run_id=%s", user_id, row["trigger_id"], row["run_id"])
            else:
                open_runs[row["run_id"]] = run
    return list(open_runs.values()), waiting
