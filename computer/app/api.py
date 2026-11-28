from fastapi import APIRouter, HTTPException, Request, Response

from app import state
from app.auth import INTERNAL_DENIED, internal_allowed
from app.hub import FAILED, NOT_CONNECTED, CallError, deadline_for
from app.validate import ArgError, check_browse

router = APIRouter()


@router.get("/computer/health")
async def health():
    return {"ok": True}


@router.post("/computer/browse")
async def browse(request: Request):
    if "X-Amz-Cf-Id" in request.headers:
        return Response(status_code=404)
    if not internal_allowed(request.headers):
        raise HTTPException(401, INTERNAL_DENIED)
    user_id = request.headers.get("X-User-Id", "")
    if not user_id.strip():
        raise HTTPException(422, "bad_argument: X-User-Id 헤더가 필요합니다.")
    try:
        args = check_browse(await request.json())
    except ArgError as exc:
        raise HTTPException(422, f"bad_argument: {exc.message}") from exc
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, "bad_argument: JSON 본문을 읽을 수 없습니다.") from exc
    hub = state.hub
    if hub.get(user_id, "workspace") is None and not await state.seats.ensure_remembered(user_id):
        raise HTTPException(503, f"not_connected: {NOT_CONNECTED}")
    try:
        reply = await hub.call(user_id, "workspace", "browse", args, deadline_for("browse", "workspace", args))
    except CallError as exc:
        status = {"not_connected": 503, "timeout": 504}.get(exc.code, 502)
        code = "failed" if status == 502 else exc.code
        raise HTTPException(status, f"{code}: {exc.message}") from exc
    result = reply["data"].get("result")
    if not isinstance(result, str):
        raise HTTPException(502, f"failed: {FAILED}")
    return {"ok": True, "result": result}
