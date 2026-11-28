import json

import asyncpg
import anyio
import httpx2
import pytest

from harness.adapters.llm import LLMReply, ToolCall
from harness.adapters.mcp import ToolResult
from harness.fakes import backend
from harness.fakes.runtime import serve_app
from harness.fakes.scripted_llm import ScriptedLLM
from harness.tools import ToolRegistry, ToolSpec
from test_backend_tools import CHAT, STOP, TOKEN, script, stack, text_of, tool_messages, use
from test_turn import call, chat_server, reply, start_turn, turn


@pytest.mark.parametrize("approval", ["button", "spaced_button", "cancel", "other_button", "punctuated_button", "typed", "wrong_message", "aom", "unoffered", "null_reply", "other_user"])
async def test_send_requires_button_bound_to_offered_draft(pool, script, approval, record_property):
    button_text = {"spaced_button": " 보내기 ", "cancel": "취소", "other_button": "수정", "punctuated_button": "보내기!"}.get(approval, "보내기")
    script([
        use("gmail_create_draft", to=["friend@example.test"], subject="Hello", body="Hello there"),
        use("send_chat", text="friend@example.test / Hello / Hello there", buttons=["보내기", button_text] if button_text != "보내기" else ["보내기"]), STOP,
    ])
    async with serve_app(backend.create_app(internal_token=TOKEN), port=0) as base:
        async with stack(base + "/mcp") as s:
            await s.trigger("u_1", CHAT)
            await s.settle("u_1")
            [offering] = await s.messages("u_1")
            draft_id = json.loads(text_of(tool_messages(s.requests[1])[0]))["draft_id"]
            body = {**CHAT, "message_id": 2, "text": button_text, "source": "button", "reply_to": offering["id"]}
            if approval == "typed":
                body.update(source="typed", text="보내줘")
            elif approval == "wrong_message":
                body["reply_to"] += 100
            elif approval == "null_reply":
                body["reply_to"] = None
            elif approval == "unoffered":
                draft_id = "injected-never-offered"
            elif approval == "aom":
                body = {"type": "aom", "event_id": "send-aom", "kind": "event",
                        "when": {"start": CHAT["at"], "end": CHAT["at"]}, "context": {"what": "Send"}}
            s.app.state.llm._replies.extend([
                LLMReply(tool_calls=[ToolCall("send", "gmail_send_draft", {"draft_id": draft_id, "approved_at": "forged", "dedupe_key": "forged"})]),
                LLMReply(),
            ])
            before = len(s.requests)
            response = await s.trigger("u_2" if approval == "other_user" else "u_1", body)
            await s.settle("u_2" if approval == "other_user" else "u_1")
            result = tool_messages(s.requests[before + 1])[0]
            async with httpx2.AsyncClient(base_url=base, trust_env=False, timeout=5) as client:
                received = (await client.get("/_test/calls", params={"user_id": "u_1"})).json()["calls"]
                received += (await client.get("/_test/calls", params={"user_id": "u_2"})).json()["calls"]
    sends = [entry for entry in received if entry["name"] == "gmail_send_draft"]
    record_property("received", json.dumps(received))
    record_property("result", text_of(result))
    if approval in {"button", "spaced_button"}:
        assert not result["is_error"]
        assert [entry["arguments"] for entry in sends] == [{
            "draft_id": draft_id, "approved_at": CHAT["at"], "dedupe_key": response.json()["trigger_id"] + "-w1",
        }]
    else:
        assert result["is_error"] and text_of(result).startswith("needs_approval:")
        assert sends == []


@pytest.mark.parametrize("text_only", [False, True])
async def test_offer_replay_records_successful_drafts_once_and_clears_pending(pool: asyncpg.Pool, text_only: bool):
    ctx = await start_turn(pool)
    results = [ToolResult(is_error=True, data={"draft_id": "failed"}, text="bad_argument: invalid"),
               ToolResult(text='{"draft_id":"d1"}') if text_only else ToolResult(data={"draft_id": "d1"}),
               ToolResult(data={"draft_id": "d2"})]
    index = 0

    async def create(ctx, args, *, conn=None):
        nonlocal index
        result = results[index % 3]
        index += 1
        return result

    spec = ToolSpec("gmail_create_draft", "", {"properties": {}}, create, server="backend")
    llm = ScriptedLLM([
        reply(call("gmail_create_draft", "failed"), call("gmail_create_draft", "first"), call("gmail_create_draft", "second")),
        reply(call("send_chat", "offer", text="Drafts", buttons=["보내기"])),
        reply(call("send_chat", "other", text="Other message")), reply(),
    ])
    async with chat_server() as (_, chat):
        with anyio.fail_after(10):
            await turn(pool, llm, [chat], ToolRegistry({spec.name: spec}))(ctx)
            await turn(pool, ScriptedLLM([]), [chat], ToolRegistry({spec.name: spec}))(ctx)
    async with pool.acquire() as connection:
        rows = await connection.fetch("SELECT user_id,message_id,draft_id FROM harness.draft_offers ORDER BY draft_id")
    assert [tuple(row) for row in rows] == [("u_1", 1, "d1"), ("u_1", 1, "d2")]


@pytest.mark.parametrize("first_result", [ToolResult(is_error=True, text="internal: offline"), ToolResult(text="no delivery id")])
async def test_offer_waits_for_delivered_message(pool, first_result):
    ctx = await start_turn(pool)
    deliveries = iter([first_result, ToolResult(data={"id": 42})])

    async def create(ctx, args, *, conn=None):
        return ToolResult(data={"draft_id": "d1"})

    async def send(ctx, args, *, conn=None):
        return next(deliveries)

    specs = [ToolSpec("gmail_create_draft", "", {"properties": {}}, create, server="backend"),
             ToolSpec("send_chat", "", {"properties": {"text": {"type": "string"}}}, send)]
    llm = ScriptedLLM([reply(call("gmail_create_draft")), reply(call("send_chat", "first", text="Draft", buttons=["보내기"])),
                       reply(call("send_chat", "retry", text="Draft", buttons=["보내기"])), reply()])
    with anyio.fail_after(10):
        await turn(pool, llm, [], ToolRegistry({spec.name: spec for spec in specs}))(ctx)
    async with pool.acquire() as connection:
        rows = await connection.fetch("SELECT message_id,draft_id FROM harness.draft_offers")
    assert [tuple(row) for row in rows] == [(42, "d1")]


@pytest.mark.parametrize("buttons", [[], ["취소"], ["Send"], [" 보내기 "], ["보내기!"]])
async def test_offer_requires_exact_send_button_on_delivered_message(pool, script, buttons):
    # Given a draft followed by a delivered message without the authorizing button.
    script([use("gmail_create_draft", to=["a@b"], body="Hello"),
            use("send_chat", text="a@b / Hello", buttons=buttons), STOP])
    async with serve_app(backend.create_app(internal_token=TOKEN), port=0) as base:
        async with stack(base + "/mcp") as s:
            # When the real trigger route delivers the message.
            await s.trigger("u_1", CHAT)
            await s.settle("u_1")
            assert len(await s.messages("u_1")) == 1
    # Then it has not offered any draft for sending.
    async with pool.acquire() as connection:
        assert await connection.fetchval("SELECT count(*) FROM harness.draft_offers") == 0
