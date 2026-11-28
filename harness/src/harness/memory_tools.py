"""In-process `memory_add` / `memory_search` (C §6); `when_*` and `trigger_id` come from the anchor trigger."""

import hashlib
from collections.abc import Callable
from datetime import datetime
from typing import Any

import asyncpg

from harness.adapters.mcp import ToolResult
from harness.adapters.memory import Embedder, MemoryUnavailable, OpenAIEmbedder, PgvectorMemory
from harness.config import Settings
from harness.domain import AomTrigger, ChatTrigger, MailTrigger, ScheduleTrigger, VoiceTrigger, WatchTrigger
from harness.tools import ToolRegistry, ToolSpec, TurnContextLike

MAX_TEXT = 2000
MAX_LIMIT = 20
DEFAULT_LIMIT = 5


def bad_argument(reason: str) -> ToolResult:
    return ToolResult(is_error=True, text=f"bad_argument: {reason}")


def unavailable(error: MemoryUnavailable) -> ToolResult:
    return ToolResult(is_error=True, text=f"memory_unavailable: {error}")


def anchor_when(ctx: TurnContextLike) -> tuple[datetime, datetime]:
    body = ctx.triggers[list(ctx.trigger_ids).index(ctx.anchor_trigger_id)]
    match body:
        case AomTrigger():
            return body.when.start, body.when.end
        case ChatTrigger() | VoiceTrigger():
            return body.at, body.at
        case ScheduleTrigger():
            return body.fired_at, body.fired_at
        case MailTrigger():
            return body.received_at, body.received_at
        case WatchTrigger():
            return body.checked_at, body.checked_at
    raise TypeError(f"unknown trigger body {type(body).__name__}")


def text_argument(args: dict, name: str) -> str | None:
    value = args.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        return None
    return value.strip()


def tool_specs(memory: PgvectorMemory) -> list[ToolSpec]:
    async def embed_text(ctx: TurnContextLike, args: dict) -> ToolResult | str:
        text = text_argument(args, "text")
        if text is None:
            return bad_argument(f"text must be a string of 1-{MAX_TEXT:,} characters")
        try:
            return await memory.embed(text)
        except MemoryUnavailable as error:
            return unavailable(error)

    async def memory_add(ctx: TurnContextLike, args: dict, *, conn: Any = None, prepared: ToolResult | str | None = None) -> ToolResult:
        if isinstance(prepared, ToolResult):
            return prepared
        text = text_argument(args, "text")
        if text is None:
            return bad_argument(f"text must be a string of 1-{MAX_TEXT:,} characters")
        when_start, when_end = anchor_when(ctx)
        # A re-run turn keeps its run_id, so the same fact in the same run maps to one row.
        idem = ctx.run_id + ":" + hashlib.sha256(text.encode()).hexdigest()
        try:
            saved = await memory.add(ctx.user_id, text, when_start, when_end, ctx.anchor_trigger_id, idem, conn=conn, embedding=prepared)
        except MemoryUnavailable as error:
            return unavailable(error)
        return ToolResult(data=saved.as_data())

    async def memory_search(ctx: TurnContextLike, args: dict, *, conn: Any = None) -> ToolResult:
        query = text_argument(args, "query")
        if query is None:
            return bad_argument(f"query must be a string of 1-{MAX_TEXT:,} characters")
        limit = args.get("limit", DEFAULT_LIMIT)
        if isinstance(limit, bool) or not isinstance(limit, int):
            return bad_argument("limit must be an integer")
        try:
            found = await memory.search(ctx.user_id, query, min(max(limit, 1), MAX_LIMIT), conn=conn)
        except MemoryUnavailable as error:
            return unavailable(error)
        return ToolResult(data={"memories": [item.as_data() for item in found]})

    return [
        ToolSpec(
            "memory_add",
            "Store one long-lived fact about the user. The harness attaches when it happened and the source trigger.",
            {
                "type": "object",
                "properties": {"text": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT}},
                "required": ["text"],
                "additionalProperties": False,
            },
            memory_add,
            journal=True,
            prepare=embed_text,
        ),
        ToolSpec(
            "memory_search",
            "Find stored memories of this user by meaning.",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT},
                    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            memory_search,
        ),
    ]


def register(registry: ToolRegistry, *, pool: asyncpg.Pool, settings: Settings, clock: Callable[[], datetime], embedder: Embedder | None = None) -> None:
    """Never touches the network or the key; availability is decided per call."""
    registry.extend(tool_specs(PgvectorMemory(pool, embedder or OpenAIEmbedder(settings))))
