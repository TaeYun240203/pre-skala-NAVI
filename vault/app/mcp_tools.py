import json
import logging
from asyncio import timeout
from hmac import compare_digest
from typing import Annotated

import httpx
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from . import access, items, sites, state
from .errors import VaultError, error_result, exception_location

logger = logging.getLogger(__name__)
mcp = MCPServer("vault")

_BROWSE_TIMEOUT = 610
_RELAY_ERRORS = {
    503: "not_connected",
    504: "timeout",
    502: "failed",
    422: "bad_argument",
}


def ok_result(text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)])


def fail_result(error: VaultError) -> CallToolResult:
    return error_result(error.code, error.message)


def _tool_user(ctx: Context) -> str:
    user_id = ctx.headers.get("x-user-id", "") if ctx.headers is not None else ""
    if not user_id.strip():
        raise VaultError("missing_user", 400, "사용자를 확인할 X-User-Id가 필요합니다.")
    return user_id


_ProfileField = Annotated[str, Field(description="age(나이), name(이름), nickname(별명), occupation(직업), phone(전화번호), income(소득)")]
_ProfileValue = Annotated[str, Field(description="사용자가 직접 알려준 해당 항목의 값")]


async def _write_profile(ctx: Context, field: str, value: str, *, update: bool) -> CallToolResult:
    try:
        user_id = _tool_user(ctx)
        result = await items.write_profile(
            state.pool, state.settings.vault_key, user_id, field, value, update=update
        )
        return ok_result(json.dumps(result, ensure_ascii=False))
    except VaultError as error:
        return fail_result(error)
    except Exception as error:
        location = exception_location(error)
        logger.exception("볼트 프로필 쓰기 중 예외가 발생했습니다. %s", location, exc_info=False)
        return error_result("internal", "프로필을 저장하지 못했습니다.")


@mcp.tool(description="사용자가 대화에서 직접 밝힌 본인의 프로필 한 항목을 볼트에 새로 저장합니다. 기존 값이 다르면 already_exists로 응답합니다.")
async def vault_save_profile(ctx: Context, field: _ProfileField, value: _ProfileValue) -> CallToolResult:
    return await _write_profile(ctx, field, value, update=False)


@mcp.tool(description="사용자가 명시적으로 정정한 본인의 기존 볼트 프로필 한 항목을 수정합니다. 등록된 항목이 없으면 not_found로 응답합니다.")
async def vault_update_profile(ctx: Context, field: _ProfileField, value: _ProfileValue) -> CallToolResult:
    return await _write_profile(ctx, field, value, update=True)


@mcp.tool(
    description=(
        "개인정보 볼트에 등록한 사이트와 자리표시자를 조회합니다. 목록에는 실제 값이 없습니다. "
        "로그인이나 결제가 필요한 일은 browse를 사용하고, 등록된 주소는 site에 그대로 넣으세요. "
        "주소를 이미 알면 조회 없이 browse를 사용할 수 있습니다. 자리표시자는 browse가 전달합니다. "
        "미등록 사이트의 로그인 정보가 필요하면 채팅으로 비밀번호를 묻지 말고 "
        "앱의 개인정보 볼트에 등록해 달라고 안내하세요. 셸 명령이나 computer_input에서는 "
        "자리표시자가 값으로 바뀌지 않으므로 그곳에 넣지 마세요."
    )
)
async def vault_sites(ctx: Context) -> CallToolResult:
    try:
        user_id = _tool_user(ctx)
        items = await access.sites_for_tools(state.pool, user_id)
        return ok_result(json.dumps({"items": items}, ensure_ascii=False))
    except VaultError as error:
        return fail_result(error)
    except Exception as error:
        location = exception_location(error)
        logger.exception(
            "볼트 사이트 목록 조회 중 예외가 발생했습니다. %s",
            location,
            exc_info=False,
        )
        return error_result("internal", "사이트 목록을 불러오지 못했습니다.")


async def _call_relay(
    url: str, user_id: str, task: str, site: str, placeholders: list[str]
) -> str:
    headers = {b"X-User-Id": user_id.encode("latin-1")}
    if state.settings.internal_token is not None:
        headers[b"X-Internal-Token"] = state.settings.internal_token.encode("utf-8")
    number = access.open_browse(user_id, placeholders)
    try:
        async with timeout(_BROWSE_TIMEOUT):
            response = await state.http.post(
                url,
                headers=headers,
                json={"task": task, "site": site, "placeholders": placeholders},
                timeout=httpx.Timeout(_BROWSE_TIMEOUT, connect=5),
                follow_redirects=False,
            )
    except httpx.ConnectError, httpx.ConnectTimeout:
        raise VaultError(
            "failed", 502, "브라우저 중계에 연결하지 못했습니다."
        ) from None
    except TimeoutError, httpx.TimeoutException:
        raise VaultError(
            "timeout", 504, "브라우저 중계의 응답 시간이 지났습니다."
        ) from None
    except httpx.TransportError:
        raise VaultError("failed", 502, "브라우저 중계 요청이 실패했습니다.") from None
    finally:
        access.close_browse(number)

    try:
        body = response.json()
    except ValueError, RecursionError:
        body = None
    if isinstance(body, dict):
        result = body.get("result")
        if response.status_code == 200 and isinstance(result, str):
            return result
        detail = body.get("detail")
    else:
        detail = None

    status = response.status_code
    message = detail.split(": ", 1)[-1] if isinstance(detail, str) else str(status)
    raise VaultError(_RELAY_ERRORS.get(status, "failed"), status, message)


@mcp.tool(
    description=(
        "로그인이나 결제가 필요한 웹사이트 작업을 워크스페이스의 브라우저에 맡깁니다. "
        "결제는 최종 승인 직전에 멈추세요. 작업이 끝나기까지 10분 정도 걸릴 수 있습니다. "
        "사용자가 기다리는 작업이라면 호출하기 전에 send_chat으로 예상 대기 시간을 알려 주세요. "
        "timeout이 오면 같은 작업을 즉시 재요청하지 마세요."
    )
)
async def browse(
    ctx: Context,
    task: Annotated[
        str | None, Field(description="브라우저에 맡길 작업을 적어 주세요.")
    ] = None,
    site: Annotated[
        str | None,
        Field(
            description="작업할 사이트 주소입니다. 스킴을 생략하면 HTTPS를 사용합니다."
        ),
    ] = None,
) -> CallToolResult:
    try:
        user_id = _tool_user(ctx)
        if task is None or not task.strip() or site is None or not site.strip():
            raise VaultError("bad_argument", 422, "task와 site를 모두 입력해 주세요.")
        try:
            origin = sites.to_origin(site, True)
        except sites.SiteError:
            raise VaultError(
                "bad_argument", 422, "site 주소 형식을 확인해 주세요."
            ) from None
        url = state.settings.computer_browse_url
        if url is None:
            raise VaultError(
                "internal", 500, "브라우저 중계 주소가 설정되지 않았습니다."
            )
        placeholders = await access.placeholders_for_site(state.pool, user_id, origin)
        return ok_result(await _call_relay(url, user_id, task, site, placeholders))
    except VaultError as error:
        return fail_result(error)
    except Exception as error:
        location = exception_location(error)
        logger.exception(
            "브라우저 작업을 요청하는 중 예외가 발생했습니다. %s",
            location,
            exc_info=False,
        )
        return error_result("internal", "브라우저 작업 요청을 처리하지 못했습니다.")


def build_mcp_app():
    inner = mcp.streamable_http_app(
        stateless_http=True,
        json_response=True,
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=False
        ),
    )

    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            request = Request(scope)
            if "X-Amz-Cf-Id" in request.headers:
                await Response(status_code=404)(scope, receive, send)
                return
            if request.method != "POST":
                await Response(status_code=405)(scope, receive, send)
                return
            if not _internal_token_ok(request):
                await JSONResponse(
                    {"detail": "internal_token_required"}, status_code=401
                )(scope, receive, send)
                return
        await inner(scope, receive, send)

    return guarded


def _internal_token_ok(request: Request) -> bool:
    expected = state.settings.internal_token
    received = request.headers.getlist("x-internal-token")
    if expected is None or len(received) != 1:
        return False
    return compare_digest(received[0].encode("latin-1"), expected.encode("utf-8"))
