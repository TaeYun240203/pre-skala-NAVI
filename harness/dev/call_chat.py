"""Run with .venv/bin/python dev/call_chat.py --port 18201 [--no-user]."""

import argparse

import anyio
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18201)
    parser.add_argument("--no-user", action="store_true")
    options = parser.parse_args()
    headers = {} if options.no_user else {"X-User-Id": "u_1"}
    async with httpx2.AsyncClient(headers=headers, timeout=5, trust_env=False) as http:
        async with Client(streamable_http_client(f"http://127.0.0.1:{options.port}/chat/mcp", http_client=http)) as client:
            result = await client.call_tool("send_chat", {"text": "Hello from the fake chat QA."})
            print(result.model_dump_json(by_alias=True, exclude_none=True))


if __name__ == "__main__":
    anyio.run(main)
