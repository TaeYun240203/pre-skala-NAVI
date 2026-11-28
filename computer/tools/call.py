import argparse
import base64
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlencode

import httpx
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

PROTOCOL = "2026-07-28"


def _parser():
    parser = argparse.ArgumentParser(description="컴퓨터 중계의 개발용 호출 도구")
    parser.add_argument("--server", default=os.environ.get("SERVER_URL", "http://localhost:8020"), help="중계 주소")
    parser.add_argument("--user", default="u_1", help="요청할 사용자 아이디")
    commands = parser.add_subparsers(dest="operation", required=True)
    tool = commands.add_parser("tool", help="MCP 도구를 호출합니다.")
    tool.add_argument("name", help="도구 이름")
    tool.add_argument("arguments", nargs="?", default="{}", help="JSON 인자")
    tool.add_argument("--out", type=Path, default=Path("screen.png"), help="PNG를 저장할 경로")
    browse = commands.add_parser("browse", help="워크스페이스에 둘러보기 요청을 보냅니다.")
    browse.add_argument("--task", required=True, help="할 일")
    browse.add_argument("--site", required=True, help="사이트 주소")
    browse.add_argument("--placeholder", action="append", default=[], help="볼트 자리표시자")
    ticket = commands.add_parser("ticket", help="보기 연결에 사용할 일회용 표를 받습니다.")
    ticket.add_argument("--for", dest="purpose", choices=("screen", "terminal"), required=True)
    terminal = commands.add_parser("terminal", help="워크스페이스의 터미널 출력을 표시합니다.")
    terminal.set_defaults(purpose="terminal")
    screen = commands.add_parser("screen-probe", help="화면 연결의 RFB 인사를 확인합니다.")
    screen.set_defaults(purpose="screen")
    for command in (tool, browse, ticket, terminal, screen):
        command.add_argument("--server", default=argparse.SUPPRESS, help="중계 주소")
        command.add_argument("--user", default=argparse.SUPPRESS, help="요청할 사용자 아이디")
    for command in (ticket, terminal, screen):
        command.add_argument("--token", required=True, help="로그인 토큰")
        command.add_argument("--app-token", help="중계의 APP_TOKEN과 같아야 합니다.")
    return parser


def _print_json(value):
    print(json.dumps(value, ensure_ascii=False))


def _tool(http, args):
    arguments = json.loads(args.arguments)
    response = http.post(
        "/computer/mcp",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL,
            "Mcp-Method": "tools/call",
            "Mcp-Name": args.name,
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": args.name,
                "arguments": arguments,
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": PROTOCOL,
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        },
    )
    response.raise_for_status()
    payload = response.json()
    if "error" in payload:
        _print_json(payload["error"])
        return 1
    result = payload["result"]
    if result.get("isError"):
        print(result["content"][0]["text"])
        return 1
    _print_json(result["structuredContent"])
    for block in result["content"]:
        if block["type"] == "image":
            args.out.write_bytes(base64.b64decode(block["data"], validate=True))
            print(args.out)
    return 0


def _view(http, args):
    headers = {"Authorization": f"Bearer {args.token}"}
    if args.app_token is not None:
        headers["X-App-Token"] = args.app_token
    response = http.post("/workspace/v1/tickets", headers=headers, json={"for": args.purpose})
    if args.operation == "ticket" or response.status_code != 200:
        _print_json(response.json())
        return int(response.status_code != 200)
    query = urlencode({"ticket": response.json()["ticket"]})
    scheme = "wss" if http.base_url.scheme == "https" else "ws"
    base = str(http.base_url.copy_with(scheme=scheme)).rstrip("/")
    with connect(f"{base}/workspace/v1/{args.purpose}?{query}") as socket:
        for frame in socket:
            if args.operation == "screen-probe" and isinstance(frame, bytes):
                print(frame[:12].decode("ascii", errors="replace").rstrip("\r\n"))
                return 0
            if args.operation == "terminal" and isinstance(frame, str):
                message = json.loads(frame)
                if message.get("type") == "output":
                    print(message["data"], end="", flush=True)
    return int(args.operation == "screen-probe")


def main():
    args = _parser().parse_args()
    try:
        headers = {"X-User-Id": args.user}
        if os.environ.get("INTERNAL_TOKEN"):
            headers["X-Internal-Token"] = os.environ["INTERNAL_TOKEN"]
        with httpx.Client(base_url=args.server, headers=headers, timeout=800) as http:
            if args.operation == "tool":
                return _tool(http, args)
            if args.operation == "browse":
                response = http.post(
                    "/computer/browse",
                    json={"task": args.task, "site": args.site, "placeholders": args.placeholder},
                )
                print(response.text)
                return int(response.status_code != 200)
            return _view(http, args)
    except KeyboardInterrupt:
        return 0
    except (httpx.HTTPError, WebSocketException, ValueError, OSError) as exc:
        print(f"요청을 완료하지 못했습니다 ({type(exc).__name__}).", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
