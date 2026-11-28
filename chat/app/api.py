from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    WebSocket,
)
from fastapi.responses import JSONResponse

from app import messages, state
from app.auth import current_user_id
from app.messages import RuleError
from app.realtime import deliver
from app.trigger import schedule_trigger

router = APIRouter(prefix="/chat")

STATUS_BY_CODE = {
    "empty_text": 422,
    "text_too_long": 422,
    "bad_argument": 422,
    "dedupe_conflict": 409,
    "button_dead": 409,
}


@router.get("/health")
async def health():
    return {"status": "ok"}


def _query_int(request: Request, name: str) -> int | None:
    raw = request.query_params.get(name)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        raise HTTPException(422, f"{name}에는 정수를 넣는다") from None


@router.get("/v1/navi-state")
async def current_navi_state(user_id: str = Depends(current_user_id)):
    return state.hub.navi(user_id)


@router.get("/v1/messages")
async def read_messages(request: Request, user_id: str = Depends(current_user_id)):
    limit = _query_int(request, "limit")
    before = _query_int(request, "before")
    after = _query_int(request, "after")
    if before is not None and after is not None:
        raise HTTPException(422, "before와 after는 함께 쓸 수 없다")
    rows = await messages.list_messages(state.pool, user_id, limit, before, after)
    return {"messages": [messages.to_app_json(row) for row in rows]}


async def after_store(user_id: str, row: dict) -> None:
    await deliver(user_id, row)
    schedule_trigger(user_id, row)


@router.post("/v1/messages")
async def post_message(
    body: dict, background: BackgroundTasks, user_id: str = Depends(current_user_id)
):
    text = body.get("text")
    client_id = body.get("client_id")
    reply_to = body.get("reply_to")
    if text is not None and not isinstance(text, str):
        raise HTTPException(422, "text는 문자열이어야 한다")
    if client_id is not None and not isinstance(client_id, str):
        raise HTTPException(422, "client_id는 문자열이어야 한다")
    if reply_to is not None and (isinstance(reply_to, bool) or not isinstance(reply_to, int)):
        raise HTTPException(422, "reply_to는 정수여야 한다")
    try:
        row, created = await messages.store_user_message(
            state.pool, user_id, text, client_id, reply_to
        )
    except RuleError as err:
        raise HTTPException(STATUS_BY_CODE[err.code], err.message) from None
    if created:
        background.add_task(after_store, user_id, row)
    return JSONResponse(
        {"message": messages.to_app_json(row)}, status_code=201 if created else 200
    )


@router.post("/v1/reset")
async def reset(body: dict, user_id: str = Depends(current_user_id)):
    """리허설용. 부른 유저 자신의 기록만 지운다. 실수로 불리지 않게 본문에 자기 user_id를 다시 적게 한다."""
    if body.get("confirm") != user_id:
        raise HTTPException(422, "confirm에 자기 user_id를 넣어야 한다")
    deleted, row = await messages.reset_user(state.pool, user_id)
    await state.hub.set_navi(user_id, "idle")
    if row is not None:
        await deliver(user_id, row)
    return {"deleted": deleted, "message": None if row is None else messages.to_app_json(row)}


@router.post("/v1/clear")
async def clear(user_id: str = Depends(current_user_id)):
    deleted, row = await messages.clear_messages(state.pool, user_id)
    if row is not None:
        await deliver(user_id, row)
    return {"deleted": deleted, "message": None if row is None else messages.to_app_json(row)}


@router.websocket("/v1/stream")
async def stream(websocket: WebSocket):
    try:
        user_id = await current_user_id(websocket)
    except HTTPException as err:
        await websocket.close(code=1011 if err.status_code >= 500 else 1008)
        return
    await websocket.accept()
    state.hub.add(user_id, websocket)
    try:
        last = await messages.last_id(state.pool, user_id)
        await websocket.send_json({"type": "ready", "last_id": last, "navi_state": state.hub.navi(user_id).model_dump()})
        while True:
            event = await websocket.receive()
            if event["type"] == "websocket.disconnect":
                break
    finally:
        state.hub.remove(user_id, websocket)
