"""Deterministic LLM replies and request snapshots, with an optional HTTP facade."""

import argparse
from collections import deque
from collections.abc import Sequence
from copy import deepcopy
from pathlib import Path
from typing import TypedDict

import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, TypeAdapter

from harness.adapters.llm import LLMReply


class LLMRequest(TypedDict):
    system: str
    messages: list
    tools: list


class ScriptedLLM:
    """Consume replies in order, recording detached request snapshots."""

    def __init__(self, replies: Sequence[LLMReply] = ()) -> None:
        self._replies = deque(deepcopy(replies))
        self.requests: list[LLMRequest] = []

    async def complete(self, system: str, messages: list, tools: list) -> LLMReply:
        self.requests.append(deepcopy({"system": system, "messages": messages, "tools": tools}))
        return self._replies.popleft() if self._replies else LLMReply()


class CompletionRequest(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    system: str
    messages: list
    tools: list


def create_app(replies: Sequence[LLMReply] = ()) -> FastAPI:
    application = FastAPI()
    llm = ScriptedLLM(replies)
    application.state.llm = llm

    @application.post("/complete")
    async def complete(request: CompletionRequest) -> LLMReply:
        return await llm.complete(request.system, request.messages, request.tools)

    @application.get("/_test/requests")
    async def requests() -> list[LLMRequest]:
        return llm.requests

    return application


app = create_app()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--script", type=Path)
    options = parser.parse_args()
    script = TypeAdapter(list[LLMReply]).validate_json(options.script.read_bytes()) if options.script else []
    uvicorn.run(create_app(script), host="127.0.0.1", port=options.port)
