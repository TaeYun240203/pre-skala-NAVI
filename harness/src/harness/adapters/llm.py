"""Provider-neutral replies; dataclasses.asdict produces persistence-ready JSON."""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass(frozen=True, slots=True)
class LLMReply:
    text: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw_assistant_content: list | dict = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    stop: str = "end_turn"


class LLM(Protocol):
    async def complete(self, system: str, messages: list, tools: list) -> LLMReply: ...
