import asyncio
import json
from dataclasses import asdict

import anthropic
import asyncpg
import httpx2
import openai
import pytest

from harness import store
from harness.adapters.llm import AnthropicLLM, LLMNotConfigured, LLMReply, OpenAILLM, ToolCall
from harness.adapters.mcp import ToolResult
from harness.app import create_app
from harness.config import ConfigurationError, Settings
from harness.domain import TRIGGER_BODY, TurnContext, source_key
from harness.llm_factory import build_llm
from harness.tools import ToolRegistry, ToolSpec
from harness.turn import assistant_message, make_run_turn, reply_from_json, tool_message

BOUND = 10
SETTINGS = Settings(database_url="unused", llm_provider="openai", max_tokens=321, turn_timeout_s=45)
SYSTEM = "static rules"
USER = {"role": "user", "content": [{"type": "text", "text": "hello"}]}
TOOLS = [{"name": "send_chat", "description": "Send.", "parameters": {"type": "object", "properties": {"text": {"type": "string"}}}}]
PNG = "iVBORw0KGgo="

OPENAI_CALL_OUTPUT = [
    {"id": "rs_1", "type": "reasoning", "summary": [], "encrypted_content": "enc-opaque-1"},
    {"id": "msg_1", "type": "message", "role": "assistant", "status": "completed",
     "content": [{"type": "output_text", "text": "Sending.", "annotations": []}]},
    {"id": "fc_1", "type": "function_call", "call_id": "call_1", "name": "send_chat",
     "arguments": "{\"text\": \"hi\"}", "status": "completed"},
]
ANTHROPIC_CALL_CONTENT = [
    {"type": "thinking", "thinking": "plan", "signature": "sig-opaque-1"},
    {"type": "text", "text": "Sending."},
    {"type": "tool_use", "id": "toolu_1", "name": "send_chat", "input": {"text": "hi"}},
    {"type": "tool_use", "id": "toolu_2", "name": "send_chat", "input": {"text": "again"}},
]


def openai_body(output: list[dict], status: str = "completed") -> dict:
    return {
        "id": "resp_1", "object": "response", "created_at": 1, "model": "gpt-6.1-sol", "status": status,
        "output": output, "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
        "usage": {"input_tokens": 11, "output_tokens": 7, "total_tokens": 18,
                  "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                  "output_tokens_details": {"reasoning_tokens": 3}},
    }


def openai_text(text: str) -> dict:
    return openai_body([{"id": "msg_2", "type": "message", "role": "assistant", "status": "completed",
                         "content": [{"type": "output_text", "text": text, "annotations": []}]}])


def anthropic_body(content: list[dict], stop: str = "tool_use") -> dict:
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": content, "stop_reason": stop, "usage": {"input_tokens": 13, "output_tokens": 5}}


class Provider:
    def __init__(self, *answers: tuple[int, dict] | dict) -> None:
        self.answers = [answer if isinstance(answer, tuple) else (200, answer) for answer in answers]
        self.requests: list[httpx2.Request] = []
        self.http = httpx2.AsyncClient(transport=httpx2.MockTransport(self.handle))

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        status, body = self.answers.pop(0)
        return httpx2.Response(status, json=body)

    def body(self, index: int) -> dict:
        return json.loads(self.requests[index].content)


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key")


def openai_llm(provider: Provider) -> OpenAILLM:
    llm = OpenAILLM(SETTINGS, http_client=provider.http)
    llm.retry_delay_s = 0
    return llm


def anthropic_llm(provider: Provider) -> AnthropicLLM:
    llm = AnthropicLLM(SETTINGS.model_copy(update={"llm_provider": "anthropic"}), http_client=provider.http)
    llm.retry_delay_s = 0
    return llm


def tool_results(reply: LLMReply, *results: ToolResult) -> list[dict]:
    return [assistant_message(reply)] + [tool_message(call, result) for call, result in zip(reply.tool_calls, results, strict=True)]


async def test_openai_tool_call_roundtrip_uses_responses_api(keys: None) -> None:
    provider = Provider(openai_body(OPENAI_CALL_OUTPUT), openai_text("done"))
    llm = openai_llm(provider)
    first = await llm.complete(SYSTEM, [USER], TOOLS)
    second = await llm.complete(SYSTEM, [USER, *tool_results(first, ToolResult(data={"id": 1}))], TOOLS)
    assert [request.url.path for request in provider.requests] == ["/v1/responses", "/v1/responses"]
    body = provider.body(0)
    assert (body["model"], body["instructions"], body["max_output_tokens"]) == ("gpt-6.1-sol", SYSTEM, 321)
    assert body["tools"] == [{"type": "function", "name": "send_chat", "description": "Send.",
                              "parameters": TOOLS[0]["parameters"], "strict": False}]
    assert body["input"] == [{"role": "user", "content": [{"type": "input_text", "text": "hello"}]}]
    assert first.tool_calls == [ToolCall(id="call_1", name="send_chat", args={"text": "hi"})]
    assert (first.text, first.tokens_in, first.tokens_out, first.stop) == ("Sending.", 11, 7, "tool_use")
    assert provider.body(1)["input"][-1] == {"type": "function_call_output", "call_id": "call_1", "output": "{\"id\": 1}"}
    assert (second.text, second.tool_calls, second.stop) == ("done", [], "end_turn")


async def test_openai_passes_back_output_items_verbatim(keys: None) -> None:
    provider = Provider(openai_body(OPENAI_CALL_OUTPUT), openai_text("done"))
    llm = openai_llm(provider)
    first = await llm.complete(SYSTEM, [USER], TOOLS)
    shot = ToolResult(is_error=True, text="screen_error: partial", images=[{"data": PNG, "mime_type": "image/png"}])
    await llm.complete(SYSTEM, [USER, *tool_results(first, shot)], TOOLS)
    sent = provider.body(1)["input"]
    assert first.raw_assistant_content == OPENAI_CALL_OUTPUT
    assert sent[1:4] == OPENAI_CALL_OUTPUT
    output = sent[4]["output"]
    assert sent[4]["call_id"] == "call_1" and output[-1] == {"type": "input_image", "image_url": f"data:image/png;base64,{PNG}"}
    assert output[0]["type"] == "input_text" and "screen_error: partial" in output[0]["text"]


async def test_reply_roundtrips_through_json(keys: None) -> None:
    openai_provider = Provider(openai_body(OPENAI_CALL_OUTPUT), openai_text("a"), openai_text("b"))
    anthropic_provider = Provider(anthropic_body(ANTHROPIC_CALL_CONTENT), anthropic_body([], "end_turn"), anthropic_body([], "end_turn"))
    for llm, provider in ((openai_llm(openai_provider), openai_provider), (anthropic_llm(anthropic_provider), anthropic_provider)):
        reply = await llm.complete(SYSTEM, [USER], TOOLS)
        reloaded = reply_from_json(json.loads(json.dumps(asdict(reply))))
        assert reloaded == reply
        results = [ToolResult(text="ok")] * len(reply.tool_calls)
        await llm.complete(SYSTEM, [USER, *tool_results(reply, *results)], TOOLS)
        await llm.complete(SYSTEM, [USER, *tool_results(reloaded, *results)], TOOLS)
        assert provider.body(1) == provider.body(2)


async def test_anthropic_tool_call_roundtrip(keys: None) -> None:
    provider = Provider(anthropic_body(ANTHROPIC_CALL_CONTENT), anthropic_body([{"type": "text", "text": "done"}], "end_turn"))
    llm = anthropic_llm(provider)
    first = await llm.complete(SYSTEM, [USER], TOOLS)
    results = (ToolResult(data={"id": 1}), ToolResult(is_error=True, text="dedupe_conflict: x", images=[{"data": PNG, "mime_type": "image/png"}]))
    second = await llm.complete(SYSTEM, [USER, *tool_results(first, *results)], TOOLS)
    assert [request.url.path for request in provider.requests] == ["/v1/messages", "/v1/messages"]
    body = provider.body(0)
    assert (body["model"], body["system"], body["max_tokens"]) == ("claude-opus-5-5", SYSTEM, 321)
    assert body["tools"] == [{"name": "send_chat", "description": "Send.", "input_schema": TOOLS[0]["parameters"]}]
    assert body["messages"] == [{"role": "user", "content": [{"type": "text", "text": "hello"}]}]
    assert first.tool_calls == [ToolCall("toolu_1", "send_chat", {"text": "hi"}), ToolCall("toolu_2", "send_chat", {"text": "again"})]
    assert (first.text, first.tokens_in, first.tokens_out, first.stop) == ("Sending.", 13, 5, "tool_use")
    messages = provider.body(1)["messages"]
    assert len(messages) == 3 and messages[2]["role"] == "user"
    assert messages[2]["content"] == [
        {"type": "tool_result", "tool_use_id": "toolu_1", "is_error": False, "content": [{"type": "text", "text": "{\"id\": 1}"}]},
        {"type": "tool_result", "tool_use_id": "toolu_2", "is_error": True, "content": [
            {"type": "text", "text": "dedupe_conflict: x"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PNG}},
        ]},
    ]
    assert (second.text, second.tool_calls) == ("done", [])


async def test_anthropic_keeps_assistant_content_verbatim(keys: None) -> None:
    provider = Provider(anthropic_body(ANTHROPIC_CALL_CONTENT), anthropic_body([], "end_turn"))
    llm = anthropic_llm(provider)
    first = await llm.complete(SYSTEM, [USER], TOOLS)
    await llm.complete(SYSTEM, [USER, *tool_results(first, ToolResult(text="a"), ToolResult(text="b"))], TOOLS)
    assert first.raw_assistant_content == ANTHROPIC_CALL_CONTENT
    assert provider.body(1)["messages"][1] == {"role": "assistant", "content": ANTHROPIC_CALL_CONTENT}


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("HARNESS_LLM_PROVIDER", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HARNESS_DATABASE_URL", "postgresql://unused/db")


def test_provider_auto_selects_openai_then_anthropic(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key")
    assert Settings.from_env().llm_provider == "anthropic"
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    settings = Settings.from_env()
    assert (settings.llm_provider, settings.openai_model, settings.model) == ("openai", "gpt-6.1-sol", "claude-opus-5-5")


async def test_no_key_starts_with_unconfigured_llm(clean_env: None) -> None:
    settings = Settings.from_env()
    llm = build_llm(settings)
    assert settings.llm_provider == "none"
    with pytest.raises(LLMNotConfigured) as error:
        await llm.complete(SYSTEM, [USER], TOOLS)
    assert str(error.value) == "set OPENAI_API_KEY or ANTHROPIC_API_KEY"


@pytest.mark.parametrize(("provider", "key"), [("openai", "OPENAI_API_KEY"), ("anthropic", "ANTHROPIC_API_KEY")])
async def test_explicit_provider_without_key_fails_startup(
    clean_env: None, monkeypatch: pytest.MonkeyPatch, provider: str, key: str,
) -> None:
    monkeypatch.setenv("HARNESS_LLM_PROVIDER", provider)
    app = create_app()
    with pytest.raises(ConfigurationError, match=key):
        async with app.router.lifespan_context(app):
            pass
    with pytest.raises(ConfigurationError, match="OPENAI_API_KEY"):
        OpenAILLM(SETTINGS)
    with pytest.raises(ConfigurationError, match="ANTHROPIC_API_KEY"):
        AnthropicLLM(SETTINGS)


async def start_turn(pool: asyncpg.Pool) -> TurnContext:
    raw = {"type": "chat", "message_id": 128, "text": "hi", "at": "2026-11-28T12:40:58.200+09:00"}
    body = TRIGGER_BODY.validate_json(json.dumps(raw))
    async with pool.acquire() as connection:
        trigger_id, _ = await store.admit_trigger(connection, "u_1", body.type, source_key(body), raw)
        run_id = await store.open_run(connection, "u_1", [trigger_id])
    return TurnContext(user_id="u_1", run_id=run_id, anchor_trigger_id=trigger_id, trigger_ids=(trigger_id,), triggers=(body,))


def run_turn(pool: asyncpg.Pool, llm, registry: ToolRegistry | None = None):
    return make_run_turn(pool=pool, registry=registry or ToolRegistry(), llm=llm, servers=[], settings=SETTINGS)


async def test_provider_error_becomes_turn_error(pool: asyncpg.Pool, keys: None) -> None:
    error = {"error": {"message": "Incorrect API key provided: test-***-key.", "type": "invalid_request_error", "code": "invalid_api_key"}}
    provider = Provider((401, error))
    ctx = await start_turn(pool)
    with pytest.raises(openai.AuthenticationError, match="Incorrect API key provided"):
        await asyncio.wait_for(run_turn(pool, openai_llm(provider))(ctx), BOUND)
    assert len(provider.requests) == 1


async def test_malformed_tool_arguments_become_error_result(pool: asyncpg.Pool, keys: None) -> None:
    broken = [{**OPENAI_CALL_OUTPUT[2], "name": "probe", "arguments": "{\"x\": "}]
    provider = Provider(openai_body(broken), openai_text("done"))
    seen: list[dict] = []

    async def handler(ctx, args: dict, *, conn=None) -> ToolResult:
        seen.append(args)
        return ToolResult(text="probed")

    registry = ToolRegistry({"probe": ToolSpec("probe", "Probe.", {"type": "object"}, handler)})
    ctx = await start_turn(pool)
    outcome = await asyncio.wait_for(run_turn(pool, openai_llm(provider), registry)(ctx), BOUND)
    output = provider.body(1)["input"][-1]
    assert outcome == "silent" and seen == []
    assert output["call_id"] == "call_1" and "bad_argument" in output["output"]


async def test_one_retry_on_429_and_5xx_only(keys: None) -> None:
    for answers, requests, ok in (
        (((503, {}), openai_text("ok")), 2, True),
        (((429, {}), (429, {})), 2, False),
        (((400, {"error": {"message": "bad"}}),), 1, False),
    ):
        provider = Provider(*answers)
        llm = openai_llm(provider)
        if ok:
            assert (await llm.complete(SYSTEM, [USER], TOOLS)).text == "ok"
        else:
            with pytest.raises(openai.APIStatusError):
                await llm.complete(SYSTEM, [USER], TOOLS)
        assert len(provider.requests) == requests
    provider = Provider((529, {}), anthropic_body([{"type": "text", "text": "ok"}], "end_turn"))
    assert (await anthropic_llm(provider).complete(SYSTEM, [USER], TOOLS)).text == "ok"
    assert len(provider.requests) == 2


def test_request_timeout_is_set_and_sdk_retries_are_off(keys: None) -> None:
    for llm in (OpenAILLM(SETTINGS), AnthropicLLM(SETTINGS)):
        assert (llm.client.timeout, llm.client.max_retries) == (45, 0)
    assert issubclass(anthropic.RateLimitError, anthropic.APIStatusError)
