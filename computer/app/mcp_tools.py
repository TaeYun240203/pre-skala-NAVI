import logging
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, ImageContent, TextContent
from pydantic import BaseModel, Field, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app import state
from app.auth import INTERNAL_DENIED, internal_allowed
from app.hub import FAILED, NOT_CONNECTED, CallError, deadline_for
from app.validate import (
    ArgError,
    check_coordinates,
    check_input,
    check_shell,
    check_target,
)

logger = logging.getLogger(__name__)
mcp = MCPServer("computer")
LOCAL_APPROVAL = (
    " local은 사용자의 Mac입니다. 사용자가 자기 컴퓨터를 지목한 경우에만 선택하세요. "
    "각 요청에는 사용자의 승인이 필요하며 120초 안에 응답이 없으면 실패합니다. "
    "approval_timeout을 받으면 같은 턴에 local을 다시 호출하지 말고 채팅으로 알려 주세요. "
    "denied를 받으면 같은 작업의 승인을 다시 요청하지 마세요."
)


class TargetStatus(BaseModel, strict=True):
    connected: bool
    width: int | None
    height: int | None


class StatusResult(BaseModel, strict=True):
    local: TargetStatus
    workspace: TargetStatus


class ShellResult(BaseModel, strict=True):
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    truncated: bool
    duration_ms: int


class ScreenResult(BaseModel, strict=True):
    width: int
    height: int


def _user(ctx):
    user_id = (ctx.headers or {}).get("x-user-id", "")
    if not user_id.strip():
        raise CallError("missing_user", "X-User-Id 헤더에 사용자 아이디를 보내 주세요.")
    return user_id


def _success(result, image=None):
    content = [TextContent(type="text", text=result.model_dump_json())]
    if image is not None:
        content.insert(0, ImageContent(type="image", data=image, mime_type="image/png"))
    return CallToolResult(content=content, structured_content=result.model_dump(mode="json"))


def _failure(exc):
    if isinstance(exc, ArgError):
        code, message = "bad_argument", exc.message
    elif isinstance(exc, CallError):
        code, message = exc.code, exc.message
    else:
        code, message = "internal", "중계에서 결과를 처리하지 못했습니다."
    return CallToolResult(
        content=[TextContent(type="text", text=f"{code}: {message}")], is_error=True
    )


def _redacted_trace(exc):
    return RuntimeError, RuntimeError(type(exc).__name__), exc.__traceback__


def _terminal(user_id, method, value):
    try:
        getattr(state.viewer.feed(user_id), method)(value)
    except Exception as exc:
        logger.exception("터미널 출력을 처리하지 못했습니다.", exc_info=_redacted_trace(exc))


async def _execute(user_id, target, tool, args, result_model):
    hub = state.hub
    conn = hub.get(user_id, target)
    if conn is None and target == "workspace" and await state.seats.ensure_remembered(user_id):
        conn = hub.get(user_id, target)
    if conn is None:
        raise CallError("not_connected", NOT_CONNECTED)
    if tool == "input":
        check_coordinates(args, conn.width, conn.height)
    show_terminal = tool == "shell" and target == "workspace"
    if show_terminal:
        _terminal(user_id, "command", args["command"])
    try:
        reply = await hub.call(user_id, target, tool, args, deadline_for(tool, target, args))
        try:
            result = result_model.model_validate(reply["data"])
        except ValidationError as exc:
            raise CallError("failed", FAILED) from exc
    except CallError as exc:
        if show_terminal:
            _terminal(user_id, "error", exc.code)
        raise
    if show_terminal:
        _terminal(user_id, "result", result.model_dump())
    return _success(result, reply["image"] if tool in ("input", "screenshot") else None)


@mcp.tool(description="Mac과 워크스페이스의 연결 여부 및 모델 화면의 너비와 높이를 확인합니다.")
async def computer_status(ctx: Context) -> Annotated[CallToolResult, StatusResult]:
    try:
        user_id = _user(ctx)
        if state.hub.get(user_id, "workspace") is None:
            await state.seats.ensure_remembered(user_id)
        return _success(StatusResult.model_validate(state.hub.status(user_id)))
    except CallError as exc:
        return _failure(exc)
    except Exception as exc:
        logger.exception("연결 상태를 처리하지 못했습니다.", exc_info=_redacted_trace(exc))
        return _failure(exc)


@mcp.tool(description=(
    "선택한 컴퓨터에서 셸 명령 하나를 실행합니다. 호출마다 셸이 새로 시작됩니다. "
    "워크스페이스에서 브라우저를 열려면 browser 뒤에 주소를 넣으세요. "
    "local 명령은 승인 카드에 표시할 수 있도록 2,000자 이하여야 합니다." + LOCAL_APPROVAL
))
async def computer_shell(
    ctx: Context,
    target: Annotated[Any, Field(description="문자열. local 또는 workspace를 지정합니다.")] = None,
    command: Annotated[Any, Field(description="문자열. 실행할 명령입니다.")] = None,
    timeout_s: Annotated[Any, Field(description="정수. 실행 제한은 1~600초이며 기본값은 60초입니다.")] = None,
) -> Annotated[CallToolResult, ShellResult]:
    try:
        user_id = _user(ctx)
        target = check_target(target)
        args = check_shell(target, command, timeout_s)
        return await _execute(user_id, target, "shell", args, ShellResult)
    except (ArgError, CallError) as exc:
        return _failure(exc)
    except Exception as exc:
        logger.exception("셸 결과를 처리하지 못했습니다.", exc_info=_redacted_trace(exc))
        return _failure(exc)


@mcp.tool(description="선택한 컴퓨터에서 현재 화면을 PNG로 받습니다." + LOCAL_APPROVAL)
async def computer_screenshot(
    ctx: Context,
    target: Annotated[Any, Field(description="문자열. local 또는 workspace를 지정합니다.")] = None,
) -> Annotated[CallToolResult, ScreenResult]:
    try:
        user_id = _user(ctx)
        target = check_target(target)
        return await _execute(user_id, target, "screenshot", {}, ScreenResult)
    except (ArgError, CallError) as exc:
        return _failure(exc)
    except Exception as exc:
        logger.exception("화면 결과를 처리하지 못했습니다.", exc_info=_redacted_trace(exc))
        return _failure(exc)


@mcp.tool(description=(
    "마우스나 키보드 동작을 한 번 실행하고 2초 뒤의 화면을 받습니다. "
    "가장 최근 스크린샷의 픽셀 좌표를 사용하세요. local의 입력 글은 승인 문구까지 "
    "합쳐 2,000자 안에 들어야 합니다." + LOCAL_APPROVAL
))
async def computer_input(
    ctx: Context,
    target: Annotated[Any, Field(description="문자열. local 또는 workspace를 지정합니다.")] = None,
    action: Annotated[Any, Field(description=(
        "문자열. left_click, right_click, double_click, mouse_move, left_click_drag, "
        "type, key, scroll 중 하나입니다."
    ))] = None,
    coordinate: Annotated[Any, Field(description="정수 두 개의 목록. 클릭, 이동, 끌기의 끝점, 스크롤 위치입니다.")] = None,
    start_coordinate: Annotated[Any, Field(description="정수 두 개의 목록. 끌기를 시작할 위치입니다.")] = None,
    text: Annotated[Any, Field(description="문자열. type의 입력 글 또는 key의 키 조합입니다.")] = None,
    scroll_direction: Annotated[Any, Field(description="문자열. up, down, left, right 중 하나입니다.")] = None,
    scroll_amount: Annotated[Any, Field(description="정수. 스크롤 양은 1~20이고 기본값은 3입니다.")] = None,
) -> Annotated[CallToolResult, ScreenResult]:
    try:
        user_id = _user(ctx)
        target = check_target(target)
        args = check_input({
            "action": action,
            "coordinate": coordinate,
            "start_coordinate": start_coordinate,
            "text": text,
            "scroll_direction": scroll_direction,
            "scroll_amount": scroll_amount,
        })
        return await _execute(user_id, target, "input", args, ScreenResult)
    except (ArgError, CallError) as exc:
        return _failure(exc)
    except Exception as exc:
        logger.exception("입력 결과를 처리하지 못했습니다.", exc_info=_redacted_trace(exc))
        return _failure(exc)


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
            if "X-Amz-Cf-Id" in request.headers:
                await Response(status_code=404)(scope, receive, send)
                return
            if not internal_allowed(request.headers):
                await JSONResponse({"detail": INTERNAL_DENIED}, status_code=401)(scope, receive, send)
                return
            if request.method != "POST":
                await Response(status_code=405)(scope, receive, send)
                return
        await inner(scope, receive, send)

    return guarded
