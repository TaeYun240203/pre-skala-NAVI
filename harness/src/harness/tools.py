"""Model-facing tool registry over remote MCP servers and in-process handlers."""

import copy
import dataclasses
import json
import logging
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from harness import store
from harness.adapters.mcp import McpSession, ToolResult, internal_error

logger = logging.getLogger(__name__)

# The user comes from the turn (header or ctx), never from model arguments.
HIDDEN_ALWAYS = frozenset({"user_id"})
VAULT_SERVER = "vault"
VAULT_MARK = "{{vault:"  # placeholders resolve only inside vault tools; nothing else may carry them


def mentions_vault(args: dict) -> bool:
    return VAULT_MARK in json.dumps(args, ensure_ascii=False, default=str).casefold()


class TurnContextLike(Protocol):
    @property
    def user_id(self) -> str: ...
    @property
    def run_id(self) -> str: ...
    @property
    def anchor_trigger_id(self) -> str: ...
    @property
    def trigger_ids(self) -> Sequence[str]: ...
    @property
    def triggers(self) -> Sequence[Any]: ...


class Handler(Protocol):
    def __call__(self, ctx: TurnContextLike, args: dict, *, conn: Any = None) -> Awaitable[ToolResult]: ...


Prepare = Callable[[TurnContextLike, dict], Awaitable[Any]]


class ToolNameClash(ValueError):
    pass


class JournalError(RuntimeError):
    """A journaled call could not be recorded; its transaction (effect included) was rolled back."""


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    json_schema: dict
    handler: Handler
    visible_args: frozenset[str] | None = None  # None: every schema property except HIDDEN_ALWAYS
    journal: bool = False
    server: str | None = None
    prepare: Prepare | None = None  # journaled specs only; the handler then also takes `prepared=`

    def shown_args(self) -> set[str]:
        properties = set(self.json_schema.get("properties", {}))
        shown = properties if self.visible_args is None else properties & self.visible_args
        return shown - HIDDEN_ALWAYS

    def model_parameters(self) -> dict:
        schema = copy.deepcopy(self.json_schema)
        shown = self.shown_args()
        schema["properties"] = {
            key: value for key, value in schema.get("properties", {}).items() if key in shown
        }
        if "required" in schema:
            schema["required"] = [key for key in schema["required"] if key in shown]
        return schema

    def call_args(self, args: dict) -> dict:
        """Drop schema arguments hidden from the model; unknown keys go through for the server to judge."""
        hidden = (set(self.json_schema.get("properties", {})) - self.shown_args()) | HIDDEN_ALWAYS
        return {key: value for key, value in args.items() if key not in hidden}


def remote_spec(session: McpSession, name: str, description: str, json_schema: dict) -> ToolSpec:
    async def handler(ctx: TurnContextLike, args: dict, *, conn: Any = None) -> ToolResult:
        return await session.call_tool(name, args)
    return ToolSpec(name, description, json_schema, handler, server=session.server.name)


@dataclass
class ToolRegistry:
    """Build once at startup with in-process tools; `copy()` per turn, then `add_server` each session.

    `pool` enables the journal for `journal=True` specs (the app always sets it; without it they
    run unjournaled, for handler unit tests). Each copy counts journaled calls afresh, so a
    turn that replays a run from its stored steps maps every call to the same journal key.
    """

    specs: dict[str, ToolSpec] = field(default_factory=dict)
    pool: Any = None  # asyncpg.Pool
    _tool_seq: dict[tuple[str, str], int] = field(default_factory=dict, repr=False)

    def add(self, spec: ToolSpec) -> None:
        if spec.name in self.specs:
            raise ToolNameClash(f"Tool {spec.name!r} is already registered")
        self.specs[spec.name] = spec

    def extend(self, specs: Iterable[ToolSpec]) -> None:
        for spec in specs:
            self.add(spec)

    def replace(self, spec: ToolSpec) -> None:
        if spec.name not in self.specs:
            raise KeyError(spec.name)
        self.specs[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self.specs.get(name)

    def copy(self) -> "ToolRegistry":
        return ToolRegistry(dict(self.specs), self.pool)

    async def add_server(self, session: McpSession) -> list[str]:
        """Register every tool the server lists under its own name; raises McpUnavailable."""
        tools = await session.list_tools()
        specs = [remote_spec(session, tool.name, tool.description or "", tool.input_schema) for tool in tools]
        self.extend(specs)
        return [spec.name for spec in specs]

    def model_tools(self) -> list[dict]:
        return [
            {"name": spec.name, "description": spec.description, "parameters": spec.model_parameters()}
            for spec in self.specs.values()
        ]

    async def dispatch(self, ctx: TurnContextLike, name: str, args: object) -> ToolResult:
        spec = self.specs.get(name)
        if spec is None:
            return ToolResult(is_error=True, text=f"unknown_tool: No tool is named {name!r}.")
        if not isinstance(args, dict):
            return ToolResult(is_error=True, text="bad_argument: Tool arguments must be a JSON object.")
        try:
            if spec.server != VAULT_SERVER and mentions_vault(args):
                return ToolResult(
                    is_error=True,
                    text=f"bad_argument: Vault placeholders work only in vault tools; {name} does not resolve them.",
                )
            return await self.invoke(spec, ctx, spec.call_args(args))
        except Exception as error:
            logger.exception("Tool %s failed", name)
            return internal_error(f"{name} failed ({type(error).__name__})")

    async def invoke(self, spec: ToolSpec, ctx: TurnContextLike, args: dict) -> ToolResult:
        """Run one call; `journal=True` specs go through the effect journal (C §3.6).

        Journal key `(run_id, tool, tool_seq)`, tool_seq = 1-based count of this tool's calls in
        the run so far. A recorded key returns its stored result without running prepare or the
        handler, whatever the arguments. Otherwise `prepare` (if any) runs with no connection held,
        then one transaction: handler(conn=..., prepared=...) writes its effect through `conn`, the
        result is recorded, both commit together or not at all.
        """
        if not spec.journal:
            return await spec.handler(ctx, args)
        if self.pool is None:
            logger.warning("Tool %s is journaled but this registry has no pool; running it unjournaled", spec.name)
            if spec.prepare is None:
                return await spec.handler(ctx, args)
            return await spec.handler(ctx, args, prepared=await spec.prepare(ctx, args))
        key = (ctx.run_id, spec.name)
        tool_seq = self._tool_seq[key] = self._tool_seq.get(key, 0) + 1
        extra: dict[str, Any] = {}
        if spec.prepare is not None:
            async with self.pool.acquire() as conn:
                stored = await store.get_effect(conn, ctx.user_id, ctx.run_id, spec.name, tool_seq)
            if stored is not None:
                logger.info("Tool %s #%d of %s replayed from the journal", spec.name, tool_seq, ctx.run_id)
                return ToolResult(**stored)
            extra["prepared"] = await spec.prepare(ctx, args)
        async with self.pool.acquire() as conn, conn.transaction():
            stored = await store.get_effect(conn, ctx.user_id, ctx.run_id, spec.name, tool_seq)
            if stored is not None:
                logger.info("Tool %s #%d of %s replayed from the journal", spec.name, tool_seq, ctx.run_id)
                return ToolResult(**stored)
            result = await spec.handler(ctx, args, conn=conn, **extra)
            if not await store.put_effect(conn, ctx.user_id, ctx.run_id, spec.name, tool_seq, dataclasses.asdict(result)):
                raise JournalError(f"Run {ctx.run_id} of {ctx.user_id} cannot record {spec.name} #{tool_seq}")
            return result
