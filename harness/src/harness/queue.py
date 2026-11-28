"""Per-user FIFO queues with one long-lived worker per user (C §2, §3.3, §5.2).

The worker bundles a chat head with the chat triggers queued directly behind it,
opens the run before the turn starts and finishes it with the turn's outcome.
No database connection is held while a turn runs.
"""

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal

import asyncpg

from harness import store
from harness.domain import TRIGGER_BODY, TurnContext

log = logging.getLogger("harness.queue")

RunTurn = Callable[[TurnContext], Awaitable[Literal["replied", "silent"]]]
OnRunFinished = Callable[[str, str, tuple[str, ...], str], Awaitable[None]]


@dataclass(frozen=True)
class _Item:
    trigger_id: str | None = None
    run_id: str | None = None
    trigger_ids: tuple[str, ...] = ()


@dataclass
class _User:
    items: deque[_Item] = field(default_factory=deque)
    pending: set[str] = field(default_factory=set)
    wakeup: asyncio.Event = field(default_factory=asyncio.Event)
    idle: asyncio.Event = field(default_factory=asyncio.Event)
    worker: asyncio.Task | None = None


class UserQueues:
    def __init__(self, pool: asyncpg.Pool, run_turn: RunTurn, *, on_run_finished: OnRunFinished | None = None) -> None:
        self._pool = pool
        self._run_turn = run_turn
        self._on_run_finished = on_run_finished
        self._users: dict[str, _User] = {}
        self._closed = False

    async def enqueue(self, user_id: str, trigger_id: str) -> None:
        """Queue a trigger; a no-op while it is queued or running, skipped later if it already has an outcome."""
        user = self._user(user_id)
        if user is None or trigger_id in user.pending:
            return
        user.pending.add(trigger_id)
        self._push(user, _Item(trigger_id=trigger_id))

    async def enqueue_run(self, user_id: str, run_id: str, trigger_ids: Sequence[str]) -> None:
        """Re-run an already-open run with its frozen batch and the same run_id (restart recovery)."""
        user = self._user(user_id)
        frozen = tuple(trigger_ids)
        if user is None or user.pending.issuperset(frozen):
            return
        user.pending.update(frozen)
        self._push(user, _Item(run_id=run_id, trigger_ids=frozen))

    async def drain(self, user_id: str | None = None) -> None:
        """Return once that user's queue (or every queue) is empty and no turn is running."""
        users = [self._users[user_id]] if user_id in self._users else [] if user_id else list(self._users.values())
        for user in users:
            await user.idle.wait()

    async def close(self) -> None:
        """Stop all workers; a run interrupted here stays open for restart recovery."""
        self._closed = True
        workers = [user.worker for user in self._users.values() if user.worker is not None]
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)

    def _user(self, user_id: str) -> _User | None:
        if self._closed:
            log.warning("enqueue after close ignored user_id=%s", user_id)
            return None
        user = self._users.get(user_id)
        if user is None:
            user = self._users[user_id] = _User()
            user.worker = asyncio.create_task(self._work(user_id, user), name=f"harness-queue-{user_id}")
        return user

    @staticmethod
    def _push(user: _User, item: _Item) -> None:
        user.items.append(item)
        user.idle.clear()
        user.wakeup.set()

    async def _work(self, user_id: str, user: _User) -> None:
        while True:
            while not user.items:
                user.idle.set()
                user.wakeup.clear()
                await user.wakeup.wait()
            head = user.items[0]
            try:
                await self._step(user_id, user)
            except asyncio.CancelledError:
                raise
            except Exception:
                # Bookkeeping failed (e.g. database down); the triggers stay pending for recovery.
                log.exception("queue step failed user_id=%s", user_id)
                if user.items and user.items[0] is head:
                    user.items.popleft()
                    user.pending.difference_update(head.trigger_ids or (head.trigger_id,))

    async def _step(self, user_id: str, user: _User) -> None:
        head = user.items[0]
        if head.run_id is not None:
            user.items.popleft()
            try:
                await self._rerun(user_id, head)
            finally:
                user.pending.difference_update(head.trigger_ids)
            return
        batch: list[str] = []
        try:
            async with self._pool.acquire() as connection:
                batch, rows = await self._take_batch(connection, user_id, user)
                if not batch:
                    return
                run_id = await store.open_run(connection, user_id, batch)
            await self._turn(user_id, run_id, batch, rows)
        finally:
            user.pending.difference_update(batch)

    async def _take_batch(self, connection: asyncpg.Connection, user_id: str, user: _User) -> tuple[list[str], dict]:
        """Pop the head and, when it is chat, the chat triggers directly behind it; drop finished ones."""
        prefix: list[str] = []
        for item in user.items:
            if item.trigger_id is None:
                break
            prefix.append(item.trigger_id)
        rows = {
            row["trigger_id"]: row
            for row in await connection.fetch(
                """SELECT trigger_id, type, body FROM harness.triggers WHERE user_id=$1
                   AND trigger_id=ANY($2::text[]) AND outcome IS NULL AND run_id IS NULL""",
                user_id, prefix,
            )
        }
        batch: list[str] = []
        for trigger_id in prefix:
            row = rows.get(trigger_id)
            if row is not None and batch and (rows[batch[0]]["type"] != "chat" or row["type"] != "chat"):
                break
            user.items.popleft()
            if row is None:
                user.pending.discard(trigger_id)
                log.info("skip trigger without pending state user_id=%s trigger_id=%s", user_id, trigger_id)
            else:
                batch.append(trigger_id)
        return batch, rows

    async def _rerun(self, user_id: str, item: _Item) -> None:
        async with self._pool.acquire() as connection:
            run = await store.find_open_run(connection, user_id, item.run_id)
            rows = {
                row["trigger_id"]: row
                for row in await connection.fetch(
                    "SELECT trigger_id, body FROM harness.triggers WHERE user_id=$1 AND trigger_id=ANY($2::text[])",
                    user_id, list(item.trigger_ids),
                )
            }
        if run is None:
            log.info("skip rerun of run that is not open user_id=%s run_id=%s", user_id, item.run_id)
            return
        await self._turn(user_id, item.run_id, list(item.trigger_ids), rows)

    async def _turn(self, user_id: str, run_id: str, trigger_ids: list[str], rows: dict) -> None:
        log.info("run start user_id=%s run_id=%s trigger_ids=%s", user_id, run_id, trigger_ids)
        error: str | None = None
        try:
            ctx = TurnContext(
                user_id=user_id, run_id=run_id, anchor_trigger_id=trigger_ids[0], trigger_ids=tuple(trigger_ids),
                triggers=tuple(TRIGGER_BODY.validate_json(rows[trigger_id]["body"]) for trigger_id in trigger_ids),
            )
            outcome: str = await self._run_turn(ctx)
        except asyncio.CancelledError as cancelled:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
            outcome, error = "error", f"CancelledError: {cancelled}"
        except Exception as exception:
            outcome, error = "error", f"{type(exception).__name__}: {exception}"
        if error is not None:
            log.warning("run failed user_id=%s run_id=%s error=%s", user_id, run_id, error)
        async with self._pool.acquire() as connection:
            finished = await store.finish_run(connection, user_id, run_id, outcome, error=error)
        log.info("run end user_id=%s run_id=%s outcome=%s", user_id, run_id, outcome)
        if finished and self._on_run_finished is not None:
            try:
                await self._on_run_finished(user_id, run_id, tuple(trigger_ids), outcome)
            except Exception:
                log.exception("on_run_finished failed user_id=%s run_id=%s", user_id, run_id)
