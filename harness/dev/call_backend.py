"""Run with .venv/bin/python dev/call_backend.py --port 18202 [--internal-token t1]."""

import argparse

import anyio
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18202)
    parser.add_argument("--internal-token", default="")
    options = parser.parse_args()
    headers = {"X-User-Id": "u_1"}
    if options.internal_token:
        headers["X-Internal-Token"] = options.internal_token
    rejected: list[httpx2.Response] = []

    async def record(response: httpx2.Response) -> None:
        if response.status_code >= 400:
            await response.aread()
            rejected.append(response)

    async with httpx2.AsyncClient(headers=headers, timeout=5, trust_env=False, event_hooks={"response": [record]}) as http:
        try:
            async with Client(streamable_http_client(f"http://127.0.0.1:{options.port}/mcp", http_client=http)) as client:
                result = await client.call_tool("profile_get", {})
                print(result.model_dump_json(by_alias=True, exclude_none=True))
        except Exception:
            if not rejected:
                raise
            print(f"HTTP {rejected[0].status_code} {rejected[0].text}")
            raise SystemExit(1)


if __name__ == "__main__":
    anyio.run(main)
