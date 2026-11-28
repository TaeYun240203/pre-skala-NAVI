"""Real Postgres fixtures with per-lane database selection."""

import os
from collections.abc import AsyncIterator
from urllib.parse import unquote, urlsplit, urlunsplit

import asyncpg
import pytest_asyncio

from harness.store import migrate


@pytest_asyncio.fixture(scope="session")
async def pool() -> AsyncIterator[asyncpg.Pool]:
    url = os.environ.get(
        "HARNESS_TEST_DATABASE_URL",
        "postgresql://postgres:postgres@localhost:5434/harness_test",
    )
    parsed = urlsplit(url)
    database = unquote(parsed.path.removeprefix("/"))
    maintenance_url = urlunsplit(parsed._replace(path="/postgres"))
    maintenance = await asyncpg.connect(maintenance_url, timeout=5)
    try:
        exists = await maintenance.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1", database
        )
        if not exists:
            quoted = '"' + database.replace('"', '""') + '"'
            try:
                await maintenance.execute(f"CREATE DATABASE {quoted}")
            except asyncpg.DuplicateDatabaseError:
                # Another process may create the same test database first.
                assert await maintenance.fetchval(
                    "SELECT 1 FROM pg_database WHERE datname = $1", database
                )
    finally:
        await maintenance.close()
    async with asyncpg.create_pool(
        url, min_size=1, max_size=5, timeout=5, command_timeout=5
    ) as database_pool:
        async with database_pool.acquire() as connection:
            await migrate(connection)
        yield database_pool


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables(pool: asyncpg.Pool) -> None:
    """Clean existing harness tables without requiring a migration first."""
    async with pool.acquire() as connection:
        tables = await connection.fetch(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'harness'"
        )
        if tables:
            names = ", ".join(
                'harness."' + row["tablename"].replace('"', '""') + '"'
                for row in tables
            )
            await connection.execute(f"TRUNCATE TABLE {names} RESTART IDENTITY CASCADE")
