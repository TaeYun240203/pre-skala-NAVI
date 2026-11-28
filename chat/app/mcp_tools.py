import hmac
import logging
from typing import Annotated

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app import messages
from app import state as app_state
from app.auth import valid_user_id
from app.messages import RuleError
from app.realtime import NaviSnapshot, NaviState, deliver
from app.timeutil import format_at

logger = logging.getLogger(__name__)

mcp = MCPServer("chat")


class SendChatResult(BaseModel):
    id: int
    at: str


class ToolMessage(BaseModel):
    id: int
    role: str
    kind: str | None
    source: str | None
    reply_to: int | None
    text: str
    at: str


class ReadChatResult(BaseModel):
    messages: list[ToolMessage]


def _success(result: BaseModel) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=result.model_dump_json())],
        structured_content=result.model_dump(mode="json"),
    )


def _failure(code: str, message: str) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=f"{code}: {message}")],
        is_error=True,
    )


def _user_id(ctx: Context) -> str | None:
    headers = ctx.headers
    value = headers.get("x-user-id") if headers is not None else None
    return value if valid_user_id(value) else None


MISSING_USER = ("missing_user", "요청에 u_1 꼴의 X-User-Id 헤더가 없다")
INTERNAL = ("internal", "채팅 서버에서 처리하지 못했다. 잠시 뒤 다시 부른다")


@mcp.tool(description="채팅 상단 나비의 현재 동작을 바꾼다. 의미 있는 상태 전환에만 사용한다.")
async def set_navi_state(ctx: Context, state: NaviState) -> Annotated[CallToolResult, NaviSnapshot]:
    user_id = _user_id(ctx)
    if user_id is None:
        return _failure(*MISSING_USER)
    return _success(await app_state.hub.set_navi(user_id, state))


@mcp.tool(
    description=(
        "유저의 채팅 화면에 NAVI의 메시지 하나를 보낸다. 유저에게 보낼 본문과 버튼은 "
        "이 도구로 전달한다. 버튼은 유저가 아직 답하지 않은 메시지라면 뒤에 새 메시지가 와도 "
        "눌린다. 한 메시지의 버튼은 한 번만 눌린다."
    )
)
async def send_chat(
    ctx: Context,
    text: Annotated[
        str | None, Field(description="보낼 본문. 꼭 넣는다. 1~2,000자이고 널 문자는 안 된다.")
    ] = None,
    buttons: Annotated[
        list[str] | None,
        Field(
            description="유저가 눌러 답할 버튼 글. 0~4개, 하나에 1~20자. "
            "공백만 있거나 널 문자가 든 글은 안 된다."
        ),
    ] = None,
    kind: Annotated[
        str | None,
        Field(description="reply(유저 말에 대한 답) 또는 proactive(먼저 거는 말). 빼면 reply."),
    ] = None,
    notify: Annotated[
        str | None,
        Field(
            description="alert면 소리와 진동으로 알린다. silent면 알림 없이 채팅 기록에만 남긴다. "
            "빼면 alert."
        ),
    ] = None,
    panel: Annotated[
        str | None,
        Field(
            description="앱에서 이 메시지와 함께 열 패널. stock(마지막으로 말한 종목의 차트), monitor(워크스페이스 화면), location(지도). "
            "빼면 패널을 바꾸지 않는다."
        ),
    ] = None,
    dedupe_key: Annotated[
        str | None,
        Field(
            description="다시 부를 때 같은 메시지가 두 번 저장되지 않게 하는 키. 1~100자. "
            "app:으로 시작할 수 없고 널 문자는 안 된다."
        ),
    ] = None,
    trigger_id: Annotated[
        str | None,
        Field(description="이 메시지를 보내게 한 하네스 트리거의 아이디. 기록만 한다. 널 문자는 안 된다."),
    ] = None,
) -> Annotated[CallToolResult, SendChatResult]:
    user_id = _user_id(ctx)
    if user_id is None:
        return _failure(*MISSING_USER)
    try:
        row, created = await messages.store_agent_message(
            app_state.pool, user_id, text, buttons, kind, notify, dedupe_key, trigger_id, panel
        )
        if created:
            await deliver(user_id, row)
    except RuleError as err:
        return _failure(err.code, err.message)
    except Exception:
        logger.exception("send_chat 처리 실패: user=%s", user_id)
        return _failure(*INTERNAL)
    return _success(SendChatResult(id=row["id"], at=format_at(row["at"])))


@mcp.tool(
    description=(
        "유저와 주고받은 채팅 기록을 읽는다. 지난 대화를 되짚거나 유저가 전에 한 말을 찾을 때 쓴다. "
        "조건을 주면 모두 맞는 메시지만 오고, 맞는 것 가운데 가장 최근 것들이 오래된 순서로 온다."
    )
)
async def read_chat(
    ctx: Context,
    limit: Annotated[
        int | None, Field(description="가져올 개수. 빼면 20. 1보다 작으면 1, 100보다 크면 100.")
    ] = None,
    before: Annotated[
        int | None, Field(description="이 번호보다 앞선 메시지만 가져온다.")
    ] = None,
    query: Annotated[
        str | None,
        Field(
            description="본문에 이 글이 그대로 든 메시지만 가져온다. 영문 대소문자는 가리지 않는다. "
            "널 문자가 있으면 빈 목록이 온다."
        ),
    ] = None,
    kind: Annotated[
        str | None, Field(description="proactive면 먼저 건 말만, reply면 답장만 가져온다.")
    ] = None,
    from_at: Annotated[
        str | None,
        Field(
            description="이 시각 이후(이 시각 포함)에 저장된 메시지만. 시간대가 붙은 ISO 8601. "
            "예) 2026-11-28T09:00:00.000+09:00"
        ),
    ] = None,
    to_at: Annotated[
        str | None,
        Field(description="이 시각 전(이 시각 제외)에 저장된 메시지만. 시간대가 붙은 ISO 8601."),
    ] = None,
) -> Annotated[CallToolResult, ReadChatResult]:
    user_id = _user_id(ctx)
    if user_id is None:
        return _failure(*MISSING_USER)
    try:
        rows = await messages.search_messages(
            app_state.pool, user_id, limit, before, query, kind, from_at, to_at
        )
    except RuleError as err:
        return _failure(err.code, err.message)
    except Exception:
        logger.exception("read_chat 처리 실패: user=%s", user_id)
        return _failure(*INTERNAL)
    return _success(
        ReadChatResult(messages=[ToolMessage(**messages.to_tool_json(row)) for row in rows])
    )


def _internal_token_ok(values: list[str]) -> bool:
    """설정된 내부 토큰과 똑같은 X-Internal-Token이 꼭 하나 있어야 통과한다. 설정이 없으면 모두 막는다."""
    expected = app_state.settings.internal_token if app_state.settings is not None else None
    if not expected or len(values) != 1:
        return False
    return hmac.compare_digest(expected.encode(), values[0].encode())


def build_mcp_app():
    inner = mcp.streamable_http_app(
        stateless_http=True,
        json_response=True,
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            request = Request(scope)
            if "x-amz-cf-id" in request.headers:
                await Response(status_code=404)(scope, receive, send)
                return
            if request.method != "POST":
                await Response(status_code=405)(scope, receive, send)
                return
            if not _internal_token_ok(request.headers.getlist("x-internal-token")):
                response = JSONResponse({"detail": "internal_token_required"}, status_code=401)
                await response(scope, receive, send)
                return
        await inner(scope, receive, send)

    return guarded
