import argparse
import json
import os
import sys

import httpx

PROTOCOL_VERSION = "2026-07-28"


def main() -> None:
    parser = argparse.ArgumentParser(description="하네스 없이 mr.skala 쪽 메시지를 채팅 서버에 보낸다")
    parser.add_argument("server", nargs="?", default="http://localhost:8000", help="채팅 서버 주소")
    parser.add_argument("user_id", help="받을 유저 아이디. 예) u_1")
    parser.add_argument("text", help="보낼 글")
    parser.add_argument("--buttons", nargs="+", help="버튼 글 여러 개. 글 뒤에 적는다")
    parser.add_argument("--kind", help="reply 또는 proactive")
    parser.add_argument("--notify", help="alert 또는 silent")
    args = parser.parse_args()

    arguments = {"text": args.text}
    for name in ("buttons", "kind", "notify"):
        value = getattr(args, name)
        if value is not None:
            arguments[name] = value
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": PROTOCOL_VERSION,
        "Mcp-Method": "tools/call",
        "Mcp-Name": "send_chat",
        "X-User-Id": args.user_id,
    }
    if os.environ.get("INTERNAL_TOKEN"):
        headers["X-Internal-Token"] = os.environ["INTERNAL_TOKEN"]
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "send_chat",
            "arguments": arguments,
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
                "io.modelcontextprotocol/clientCapabilities": {},
            },
        },
    }
    response = httpx.post(args.server.rstrip("/") + "/chat/mcp", headers=headers, json=body)
    if response.status_code == 401:
        print(response.text)
        sys.exit(1)
    reply = response.json()
    if "error" in reply:
        print(json.dumps(reply["error"], ensure_ascii=False))
        sys.exit(1)
    result = reply["result"]
    if result.get("isError"):
        print(result["content"][0]["text"])
        sys.exit(1)
    print(result["structuredContent"]["id"], result["structuredContent"]["at"])


if __name__ == "__main__":
    main()
