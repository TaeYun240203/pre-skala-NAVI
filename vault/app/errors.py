import logging
from traceback import walk_tb

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from mcp.types import CallToolResult, TextContent

logger = logging.getLogger(__name__)


class VaultError(Exception):
    def __init__(self, code: str, status_code: int, message: str):
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.message = message


def exception_location(error: BaseException) -> str:
    frames = " → ".join(
        f"{frame.f_code.co_filename}:{line} ({frame.f_code.co_name})"
        for frame, line in walk_tb(error.__traceback__)
    )
    return f"{type(error).__name__} [{frames}]"


def _error_response(code: str, status_code: int, message: str) -> JSONResponse:
    return JSONResponse({"detail": f"{code}: {message}"}, status_code=status_code)


async def _vault_error(_request: Request, error: VaultError) -> JSONResponse:
    return _error_response(error.code, error.status_code, error.message)


async def _validation_error(
    _request: Request, _error: RequestValidationError
) -> JSONResponse:
    return _error_response("bad_body", 422, "요청 본문의 형식이 올바르지 않습니다.")


async def _unexpected_error(_request: Request, error: Exception) -> JSONResponse:
    logger.exception(
        "볼트 처리 중 예외가 발생했습니다. %s",
        exception_location(error),
        exc_info=False,
    )
    return _error_response("internal", 500, "서버에서 요청을 처리하지 못했습니다.")


exception_handlers = {
    VaultError: _vault_error,
    RequestValidationError: _validation_error,
    Exception: _unexpected_error,
}


def error_result(code: str, message: str) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=f"{code}: {message}")], is_error=True
    )
