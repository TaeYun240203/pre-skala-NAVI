"""Provider-neutral replies; dataclasses.asdict produces persistence-ready JSON.

`OpenAILLM(settings)` (Responses API) and `AnthropicLLM(settings)` (Messages API) map the
turn loop's message shape (see `harness.turn`) to each provider. `raw_assistant_content`
is the provider's output as plain JSON and is sent back unchanged on the next step, also
after a restart. Tool arguments that are not a JSON object reach the registry as the raw
value, which answers the model with a `bad_argument` error result.
"""

import json
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import anyio

from harness.config import ConfigurationError, Settings

logger = logging.getLogger(__name__)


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


RETRY_DELAY_S = 1.0
MISSING_KEYS = "set OPENAI_API_KEY or ANTHROPIC_API_KEY"


class LLMNotConfigured(RuntimeError):
    """No model provider is configured; the turn cannot call a model."""


class UnconfiguredLLM:
    """`HARNESS_LLM_PROVIDER=none`: every model call fails, so every turn ends in error."""

    async def complete(self, system: str, messages: list, tools: list) -> LLMReply:
        raise LLMNotConfigured(MISSING_KEYS)


def api_key(name: str, provider: str) -> str:
    key = os.environ.get(name)
    if not key:
        raise ConfigurationError(f"Set {name} to use HARNESS_LLM_PROVIDER={provider}")
    return key


def retryable(error: Exception) -> bool:
    status = getattr(error, "status_code", None)
    return isinstance(status, int) and (status == 429 or status >= 500)


async def with_one_retry(request: Callable[[], Awaitable[Any]], status_error: type[Exception], delay_s: float) -> Any:
    try:
        return await request()
    except status_error as error:
        if not retryable(error):
            raise
        logger.warning("LLM request failed with HTTP %s; retrying once", getattr(error, "status_code", None))
    await anyio.sleep(delay_s)
    return await request()


def tool_args(arguments: str) -> Any:
    try:
        return json.loads(arguments)
    except ValueError:
        logger.warning("Model sent tool arguments that are not valid JSON")
        return arguments


def texts(message: dict) -> list[str]:
    return [block["text"] for block in message["content"] if block["type"] == "text" and block["text"]]


def images(message: dict) -> list[dict]:
    return [block for block in message["content"] if block["type"] == "image"]


def openai_tool_output(message: dict) -> str | list[dict]:
    text = "\n".join(texts(message))
    if message["is_error"]:
        text = f"[tool error] {text}"
    if not images(message):
        return text
    return [{"type": "input_text", "text": text}] * bool(text) + [
        {"type": "input_image", "image_url": f"data:{image['mime_type']};base64,{image['data']}"}
        for image in images(message)
    ]


def openai_input(messages: list[dict]) -> list[dict]:
    items: list[dict] = []
    for message in messages:
        if message["role"] == "user":
            items.append({"role": "user", "content": [{"type": "input_text", "text": text} for text in texts(message)]})
        elif message["role"] == "assistant":
            items.extend(message["raw"])
        else:
            items.append({
                "type": "function_call_output", "call_id": message["tool_call_id"],
                "output": openai_tool_output(message),
            })
    return items


def anthropic_tool_result(message: dict) -> dict:
    content = [{"type": "text", "text": text} for text in texts(message)] + [
        {"type": "image", "source": {"type": "base64", "media_type": image["mime_type"], "data": image["data"]}}
        for image in images(message)
    ]
    block = {"type": "tool_result", "tool_use_id": message["tool_call_id"], "is_error": message["is_error"]}
    return block | {"content": content} if content else block


def anthropic_messages(messages: list[dict]) -> list[dict]:
    converted: list[dict] = []
    previous = None
    for message in messages:
        if message["role"] == "user":
            converted.append({"role": "user", "content": [{"type": "text", "text": text} for text in texts(message)]})
        elif message["role"] == "assistant":
            converted.append({"role": "assistant", "content": message["raw"]})
        elif previous == "tool":
            converted[-1]["content"].append(anthropic_tool_result(message))
        else:
            converted.append({"role": "user", "content": [anthropic_tool_result(message)]})
        previous = message["role"]
    return converted


def as_json(item: Any) -> dict:
    return item.model_dump(mode="json", by_alias=True, exclude_unset=True)


class OpenAILLM:
    """OpenAI Responses API; reads OPENAI_API_KEY (the SDK also honours OPENAI_BASE_URL)."""

    def __init__(self, settings: Settings, *, http_client: Any = None) -> None:
        import openai

        self.status_error = openai.APIStatusError
        self.model = settings.openai_model
        self.max_tokens = settings.max_tokens
        self.retry_delay_s = RETRY_DELAY_S
        self.client = openai.AsyncOpenAI(
            api_key=api_key("OPENAI_API_KEY", "openai"), timeout=settings.turn_timeout_s,
            max_retries=0, http_client=http_client,
        )

    async def complete(self, system: str, messages: list, tools: list) -> LLMReply:
        functions = [
            {"type": "function", "name": tool["name"], "description": tool.get("description") or "",
             "parameters": tool["parameters"], "strict": False}
            for tool in tools
        ]
        response = await with_one_retry(lambda: self.client.responses.create(
            model=self.model, instructions=system, input=openai_input(messages), tools=functions,
            max_output_tokens=self.max_tokens, store=False, include=["reasoning.encrypted_content"],
        ), self.status_error, self.retry_delay_s)
        calls = [
            ToolCall(id=item.call_id, name=item.name, args=tool_args(item.arguments))
            for item in response.output if item.type == "function_call"
        ]
        stop = "end_turn"
        if calls:
            stop = "tool_use"
        elif response.status == "incomplete" and response.incomplete_details is not None:
            stop = response.incomplete_details.reason or "incomplete"
        usage = response.usage
        return LLMReply(
            text=response.output_text or None, tool_calls=calls,
            raw_assistant_content=[as_json(item) for item in response.output],
            tokens_in=usage.input_tokens if usage else 0, tokens_out=usage.output_tokens if usage else 0,
            stop=stop,
        )


class AnthropicLLM:
    """Anthropic Messages API; reads ANTHROPIC_API_KEY (the SDK also honours ANTHROPIC_BASE_URL)."""

    def __init__(self, settings: Settings, *, http_client: Any = None) -> None:
        import anthropic

        self.status_error = anthropic.APIStatusError
        self.model = settings.model
        self.max_tokens = settings.max_tokens
        self.retry_delay_s = RETRY_DELAY_S
        self.client = anthropic.AsyncAnthropic(
            api_key=api_key("ANTHROPIC_API_KEY", "anthropic"), timeout=settings.turn_timeout_s,
            max_retries=0, http_client=http_client,
        )

    async def complete(self, system: str, messages: list, tools: list) -> LLMReply:
        functions = [
            {"name": tool["name"], "description": tool.get("description") or "", "input_schema": tool["parameters"]}
            for tool in tools
        ]
        response = await with_one_retry(lambda: self.client.messages.create(
            model=self.model, max_tokens=self.max_tokens, system=system,
            messages=anthropic_messages(messages), tools=functions,
        ), self.status_error, self.retry_delay_s)
        calls = [
            ToolCall(id=block.id, name=block.name, args=block.input)
            for block in response.content if block.type == "tool_use"
        ]
        text = "".join(block.text for block in response.content if block.type == "text")
        return LLMReply(
            text=text or None, tool_calls=calls, raw_assistant_content=[as_json(block) for block in response.content],
            tokens_in=response.usage.input_tokens, tokens_out=response.usage.output_tokens,
            stop=response.stop_reason or "end_turn",
        )

