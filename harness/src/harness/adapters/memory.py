"""Long-term memory on `harness.memory` (pgvector), scoped by `user_id`, idempotent by `idem`."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

import asyncpg
import openai

from harness.config import Settings
from harness.domain import format_time

COLUMNS = "id, text, when_start, when_end, trigger_id, created_at"


class MemoryUnavailable(RuntimeError):
    """Memory cannot run here: the table (pgvector type) or the embedding key is missing."""


class Embedder(Protocol):
    dims: int

    async def embed(self, text: str) -> list[float]: ...


class OpenAIEmbedder:
    """OpenAI embeddings; the client is built on first use so a missing key never blocks startup."""

    def __init__(self, settings: Settings, *, http_client: Any = None) -> None:
        self.model = settings.embed_model
        self.dims = settings.embed_dims
        self.http_client = http_client
        self.client: openai.AsyncOpenAI | None = None

    async def embed(self, text: str) -> list[float]:
        if self.client is None:
            key = os.environ.get("OPENAI_API_KEY")
            if not key:
                raise MemoryUnavailable("OPENAI_API_KEY is not set")
            self.client = openai.AsyncOpenAI(api_key=key, timeout=30, http_client=self.http_client)
        response = await self.client.embeddings.create(model=self.model, input=text, dimensions=self.dims)
        return response.data[0].embedding


@dataclass(frozen=True, slots=True)
class Memory:
    memory_id: int
    text: str
    when_start: datetime
    when_end: datetime
    trigger_id: str
    created_at: datetime
    score: float | None = None

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> "Memory":
        return cls(
            row["id"], row["text"], row["when_start"], row["when_end"], row["trigger_id"],
            row["created_at"], row.get("score"),
        )

    def as_data(self) -> dict:
        data = {
            "memory_id": self.memory_id, "text": self.text,
            "when_start": format_time(self.when_start), "when_end": format_time(self.when_end),
            "trigger_id": self.trigger_id, "created_at": format_time(self.created_at),
        }
        if self.score is not None:
            data["score"] = round(self.score, 4)
        return data


def vector_literal(values: list[float]) -> str:
    return "[" + ",".join(repr(float(value)) for value in values) + "]"


class PgvectorMemory:
    """`add`/`search` write and read only through `conn` when given, else a pooled connection."""

    def __init__(self, pool: asyncpg.Pool, embedder: Embedder) -> None:
        self.pool = pool
        self.embedder = embedder

    @asynccontextmanager
    async def connection(self, conn: asyncpg.Connection | None) -> AsyncIterator[asyncpg.Connection]:
        if conn is not None:
            yield conn
            return
        async with self.pool.acquire() as pooled:
            yield pooled

    async def require_table(self, conn: asyncpg.Connection) -> None:
        if await conn.fetchval("SELECT to_regclass('harness.memory')") is None:
            raise MemoryUnavailable("harness.memory does not exist (pgvector type 'vector' was missing at migration)")

    async def embed(self, text: str) -> str:
        values = await self.embedder.embed(text)
        if len(values) != self.embedder.dims:
            raise ValueError(f"embedder returned {len(values)} dims, expected {self.embedder.dims}")
        return vector_literal(values)

    async def add(self, user_id: str, text: str, when_start: datetime, when_end: datetime, trigger_id: str, idem: str, *, conn: asyncpg.Connection | None = None, embedding: str | None = None) -> Memory:
        """A repeated `idem` for the same user returns the stored row unchanged (no new embedding).

        `embedding` (from `embed`) given: no remote call happens while `conn` is held.
        """
        async with self.connection(conn) as connection:
            await self.require_table(connection)
            existing = await connection.fetchrow(
                f"SELECT {COLUMNS} FROM harness.memory WHERE user_id=$1 AND idem=$2", user_id, idem,
            )
            if existing is not None:
                return Memory.from_row(existing)
            if embedding is None:
                embedding = await self.embed(text)
            row = await connection.fetchrow(
                f"""INSERT INTO harness.memory (user_id, text, embedding, when_start, when_end, trigger_id, idem)
                    VALUES ($1, $2, $3::text::vector, $4, $5, $6, $7)
                    ON CONFLICT (user_id, idem) DO NOTHING RETURNING {COLUMNS}""",
                user_id, text, embedding, when_start, when_end, trigger_id, idem,
            ) or await connection.fetchrow(
                f"SELECT {COLUMNS} FROM harness.memory WHERE user_id=$1 AND idem=$2", user_id, idem,
            )
            return Memory.from_row(row)

    async def search(self, user_id: str, query: str, limit: int, *, conn: asyncpg.Connection | None = None) -> list[Memory]:
        embedding = await self.embed(query)
        async with self.connection(conn) as connection:
            await self.require_table(connection)
            rows = await connection.fetch(
                f"""SELECT {COLUMNS}, 1 - (embedding <=> $2::text::vector) AS score FROM harness.memory
                    WHERE user_id=$1 AND vector_dims(embedding)=$3
                    ORDER BY embedding <=> $2::text::vector, id LIMIT $4""",
                user_id, embedding, self.embedder.dims, limit,
            )
            return [Memory.from_row(row) for row in rows]
