"""End to end: real HTTP trigger route -> queue -> turn -> fake chat / fake backend over MCP."""

import asyncio
import json
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import asyncpg
import httpx2
import pytest
from fastapi import FastAPI

from harness.app import create_app
from harness.config import Settings
from harness.fakes import backend, chat_mcp
from harness.fakes.runtime import serve_app

URL = os.environ.get("HARNESS_TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5434/harness_test")
WAIT = 15
TOKEN = "t1"
CHAT = {"type": "chat", "message_id": 1, "text": "hi there", "at": "2026-11-28T12:00:00.000+09:00"}
AOM = {
    "type": "aom", "event_id": "e_1", "kind": "event",
    "when": {"start": "2026-11-28T12:41:03.000+09:00", "end": "2026-11-28T12:41:20.000+09:00"},
    "context": {"who": "friend", "what": "asked about tomorrow"}, "prompt": "check tomorrow",
}
STOP = {"text": "done", "tool_calls": []}


def send(text: str, call_id: str = "c1") -> dict:
    return {"text": None, "tool_calls": [{"id": call_id, "name": "send_chat", "args": {"text": text}}]}


def use(name: str, call_id: str = "b1", **args) -> dict:
    return {"text": None, "tool_calls": [{"id": call_id, "name": name, "args": args}]}


@dataclass
class Stack:
    app: FastAPI
    harness: httpx2.AsyncClient
    chat: httpx2.AsyncClient

    async def trigger(self, user_id: str, body: dict) -> httpx2.Response:
        token = self.app.state.settings.internal_token
        headers = {"X-User-Id": user_id, **({"X-Internal-Token": token} if token else {})}
        return await self.harness.post("/harness/v1/triggers", headers=headers, json=body)

    async def settle(self, user_id: str) -> None:
        await asyncio.wait_for(self.app.state.queues.drain(user_id), WAIT)

    async def messages(self, user_id: str) -> list[dict]:
        response = await self.chat.get("/_test/messages", params={"user_id": user_id})
        return response.json()["messages"]


@pytest.fixture
def script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[list[dict]], None]:
    monkeypatch.delenv("HARNESS_SCRIPT_PATH", raising=False)

    def write(replies: list[dict]) -> None:
        path = tmp_path / "script.json"
        path.write_text(json.dumps(replies))
        monkeypatch.setenv("HARNESS_SCRIPT_PATH", str(path))

    return write


@asynccontextmanager
async def stack(*, internal_token: str = TOKEN, chat_down: bool = False, provider: str = "scripted") -> AsyncIterator[Stack]:
    async with (
        serve_app(chat_mcp.create_app(), port=0) as chat_base,
        serve_app(backend.create_app(internal_token=TOKEN), port=0) as backend_base,
    ):
        settings = Settings(
            database_url=URL, llm_provider=provider,
            chat_mcp_url="http://127.0.0.1:1/chat/mcp" if chat_down else chat_base + "/chat/mcp",
            backend_mcp_url=backend_base + "/mcp", internal_token=internal_token,
        )
        app = create_app(settings)
        async with (
            serve_app(app, port=0) as harness_base,
            httpx2.AsyncClient(base_url=harness_base, trust_env=False, timeout=5) as harness,
            httpx2.AsyncClient(base_url=chat_base, trust_env=False, timeout=5) as chat,
        ):
            yield Stack(app, harness, chat)


async def trigger_row(pool: asyncpg.Pool, trigger_id: str) -> asyncpg.Record:
    async with pool.acquire() as connection:
        return await connection.fetchrow(
            "SELECT t.user_id, t.outcome, r.error, r.tool_calls FROM harness.triggers t "
            "JOIN harness.runs r ON r.run_id = t.run_id WHERE t.trigger_id = $1", trigger_id,
        )


def agent(messages: list[dict]) -> list[tuple[str, str, str]]:
    return [(m["text"], m["kind"], m["trigger_id"]) for m in messages if m["role"] == "agent"]


async def test_chat_trigger_to_reply(pool, script) -> None:
    # Given a user message in the chat and a model that answers it once.
    script([send("hello back"), STOP])
    async with stack() as s:
        await s.chat.post("/_test/user_message", json={"user_id": "u_1", "text": CHAT["text"]})
        # When the chat server sends the trigger.
        response = await s.trigger("u_1", CHAT)
        await s.settle("u_1")
        messages = await s.messages("u_1")
    # Then the reply is stored by the chat server as a reply to that trigger.
    assert response.status_code == 202
    trigger_id = response.json()["trigger_id"]
    assert [m["role"] for m in messages] == ["user", "agent"]
    assert agent(messages) == [("hello back", "reply", trigger_id)]
    assert (await trigger_row(pool, trigger_id))["outcome"] == "replied"


async def test_aom_trigger_to_proactive(pool, script) -> None:
    # Given a model that reacts to an AOM event with one message.
    script([send("tomorrow you have a meeting"), STOP])
    async with stack() as s:
        # When AOM sends an event.
        response = await s.trigger("u_1", AOM)
        await s.settle("u_1")
        messages = await s.messages("u_1")
    # Then the chat server holds one proactive message for it.
    trigger_id = response.json()["trigger_id"]
    assert agent(messages) == [("tomorrow you have a meeting", "proactive", trigger_id)]
    assert (await trigger_row(pool, trigger_id))["outcome"] == "replied"


async def test_aom_trigger_silence(pool, script) -> None:
    # Given no script at all (HARNESS_SCRIPT_PATH unset): the model never calls a tool.
    async with stack() as s:
        response = await s.trigger("u_1", AOM)
        await s.settle("u_1")
        messages = await s.messages("u_1")
        requests = s.app.state.llm.requests
    # Then nothing reaches the user, the turn ran, and its outcome is silent.
    assert response.status_code == 202
    assert messages == []
    assert len(requests) == 1
    row = await trigger_row(pool, response.json()["trigger_id"])
    assert (row["outcome"], row["error"]) == ("silent", None)


async def test_two_users_do_not_see_each_other(pool, script) -> None:
    # Given two users, each answered in their own turn.
    script([send("for u_1"), STOP, send("for u_2"), STOP])
    secret = {**CHAT, "text": "u1-secret-7731"}
    async with stack() as s:
        first = await s.trigger("u_1", secret)
        await s.settle("u_1")
        second = await s.trigger("u_2", CHAT)
        await s.settle("u_2")
        u1, u2 = await s.messages("u_1"), await s.messages("u_2")
        requests = s.app.state.llm.requests
    # Then the same message_id is a new trigger per user, and each sees only their own reply and data.
    assert (first.status_code, second.status_code) == (202, 202)
    assert first.json()["trigger_id"] != second.json()["trigger_id"]
    assert [m["text"] for m in u1] == ["for u_1"]
    assert [m["text"] for m in u2] == ["for u_2"]
    assert (await trigger_row(pool, second.json()["trigger_id"]))["user_id"] == "u_2"
    assert all("u1-secret-7731" not in json.dumps(request["messages"]) for request in requests[2:])
    assert "u1-secret-7731" in json.dumps(requests[0]["messages"])


async def test_resent_trigger_sends_once(pool, script) -> None:
    # Given a model that would answer every turn it is asked for.
    script([send("only once"), STOP, send("second answer"), STOP])
    async with stack() as s:
        # When the same chat message is sent three times: back to back, and again after it finished.
        responses = [await s.trigger("u_1", CHAT), await s.trigger("u_1", CHAT)]
        await s.settle("u_1")
        responses.append(await s.trigger("u_1", CHAT))
        await s.settle("u_1")
        messages = await s.messages("u_1")
        requests = s.app.state.llm.requests
    # Then it is admitted once, run once and delivered once.
    trigger_id = responses[0].json()["trigger_id"]
    assert [r.status_code for r in responses] == [202, 200, 200]
    assert [r.json() for r in responses[1:]] == [{"trigger_id": trigger_id, "duplicate": True}] * 2
    assert agent(messages) == [("only once", "reply", trigger_id)]
    assert len(requests) == 2
    async with pool.acquire() as connection:
        assert await connection.fetchval("SELECT count(*) FROM harness.runs") == 1


@pytest.mark.parametrize(("token", "ok"), [(TOKEN, True), ("wrong", False)])
async def test_backend_tool_called_with_internal_token(pool, script, token: str, ok: bool) -> None:
    # Given a model that reads the profile, then answers.
    script([use("profile_get"), send("profile read"), STOP])
    async with stack(internal_token=token) as s:
        response = await s.trigger("u_1", CHAT)
        await s.settle("u_1")
        tools = [tool["name"] for tool in s.app.state.llm.requests[0]["tools"]]
    # Then the backend tools are offered either way and the call succeeds only with the right token.
    row = await trigger_row(pool, response.json()["trigger_id"])
    calls = json.loads(row["tool_calls"])
    assert [(c["name"], c["ok"]) for c in calls] == [("profile_get", ok), ("send_chat", True)]
    assert {"profile_get", "calendar_list_events", "gmail_search", "gmail_read", "send_chat"} <= set(tools)
    assert row["outcome"] == "replied"
    if ok:
        assert "Fake u_1" in calls[0]["summary"]
    else:
        assert calls[0]["summary"].startswith("internal:")


async def test_chat_down_turn_is_error_and_health_stays_up(pool, script) -> None:
    # Given a chat server that cannot be reached.
    script([send("never delivered"), STOP])
    async with stack(chat_down=True) as s:
        response = await s.trigger("u_1", CHAT)
        await s.settle("u_1")
        health = await s.harness.get("/harness/health")
    # Then the turn ends in error with the reason recorded and the service stays ready.
    assert response.status_code == 202
    row = await trigger_row(pool, response.json()["trigger_id"])
    assert row["outcome"] == "error"
    assert row["error"].startswith("McpUnavailable")
    assert health.status_code == 200


async def test_turn_without_llm_is_error_and_sends_nothing(pool, script) -> None:
    # Given a harness started with no model provider and a reachable chat server.
    async with stack(provider="none") as s:
        await s.chat.post("/_test/user_message", json={"user_id": "u_1", "text": CHAT["text"]})
        # When a chat trigger arrives.
        response = await s.trigger("u_1", CHAT)
        await s.settle("u_1")
        messages = await s.messages("u_1")
        health = await s.harness.get("/harness/health")
    # Then it is admitted, the turn ends in error naming the missing keys, and nothing is sent.
    assert response.status_code == 202
    trigger_id = response.json()["trigger_id"]
    row = await trigger_row(pool, trigger_id)
    assert (row["outcome"], row["error"]) == ("error", "LLMNotConfigured: set OPENAI_API_KEY or ANTHROPIC_API_KEY")
    assert agent(messages) == []
    assert (health.status_code, health.json()) == (200, {"status": "ok", "llm": "unconfigured"})
    # When the service restarts with a working model.
    script([send("late answer"), STOP])
    async with stack() as s:
        await s.settle("u_1")
        requests = s.app.state.llm.requests
    # Then the failed trigger is not run again.
    assert requests == []
    assert (await trigger_row(pool, trigger_id))["outcome"] == "error"
    async with pool.acquire() as connection:
        assert await connection.fetchval("SELECT count(*) FROM harness.runs") == 1
