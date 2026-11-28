"""Startup migrations: every migrations/*.sql, in order, idempotent, with or without pgvector."""

from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio

from harness import store

CORE = {"triggers", "runs", "outbox", "schedules", "tool_effects", "run_steps", "draft_offers", "routes",
        "stock_master", "stock_watches", "stock_alerts", "kis_tokens", "hospital_offers", "briefing_seeds"}


@pytest_asyncio.fixture
async def scratch(pool: asyncpg.Pool) -> AsyncIterator[asyncpg.Connection]:
    """A connection inside a transaction with no harness schema; rolled back afterwards."""
    async with pool.acquire() as connection:
        transaction = connection.transaction()
        await transaction.start()
        try:
            await connection.execute("DROP SCHEMA harness CASCADE")
            yield connection
        finally:
            await transaction.rollback()


async def harness_tables(connection: asyncpg.Connection) -> set[str]:
    rows = await connection.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'harness'")
    return {row["tablename"] for row in rows}


@pytest.mark.parametrize("vector", [True, False])
async def test_all_migrations_apply_and_are_idempotent(scratch: asyncpg.Connection, vector: bool) -> None:
    # Given an empty database with type `vector` available, or hidden as on a server without pgvector.
    if vector:
        # Test setup only: harness code and migrations never create the extension.
        await scratch.execute("CREATE EXTENSION IF NOT EXISTS vector SCHEMA public")
    else:
        await scratch.execute("SET LOCAL search_path = pg_catalog")
    assert (await scratch.fetchval("SELECT to_regtype('vector')") is not None) is vector
    # When startup migrates three times, with a memory row written in between.
    await store.migrate(scratch)
    if vector:
        await scratch.execute(
            "INSERT INTO harness.memory (user_id, text, embedding, when_start, when_end, trigger_id, idem) "
            "VALUES ('u_1', 'fact', '[1,0]', now(), now(), 't_1', 'i_1')"
        )
    await store.migrate(scratch)
    await store.migrate(scratch)
    # Then the core tables exist, harness.memory exists exactly when `vector` does, and data survives.
    assert await harness_tables(scratch) == CORE | ({"memory"} if vector else set())
    if vector:
        assert await scratch.fetchval("SELECT count(*) FROM harness.memory") == 1


@pytest.mark.parametrize("legacy", [False, True], ids=["fresh", "old-check"])
async def test_mail_migration_applies_and_replays_with_existing_mail(scratch, legacy):
    # Given an empty schema or the original CHECK that rejects mail.
    if legacy:
        initial = Path(store.__file__).with_name("migrations") / "001_init.sql"
        await scratch.execute(initial.read_text())
        await store.admit_trigger(scratch, "u_1", "chat", "1", {})
        with pytest.raises(asyncpg.CheckViolationError):
            async with scratch.transaction():
                await store.admit_trigger(scratch, "u_1", "mail", "m1", {})
    # When startup applies all migrations, stores mail, and replays the migrations at restart.
    await store.migrate(scratch)
    trigger_id, duplicate = await store.admit_trigger(scratch, "u_1", "mail", "m1", {})
    await store.migrate(scratch)
    await store.migrate(scratch)
    # Then the mail row survives and the final CHECK is validated, not merely skipped.
    assert not duplicate
    assert await scratch.fetchval("SELECT type FROM harness.triggers WHERE trigger_id=$1", trigger_id) == "mail"
    assert await scratch.fetchval(
        "SELECT convalidated FROM pg_constraint WHERE conrelid='harness.triggers'::regclass AND conname='triggers_type_check'"
    ) is True
    with pytest.raises(asyncpg.CheckViolationError):
        async with scratch.transaction():
            await store.admit_trigger(scratch, "u_1", "unknown", "x", {})
