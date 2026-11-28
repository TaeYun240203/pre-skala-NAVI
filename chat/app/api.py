import hmac

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    WebSocket,
)
from fastapi.responses import JSONResponse
from starlette.requests import HTTPConnection

from app import messages, state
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


def current_user_id(connection: HTTPConnection) -> str:
    token = state.settings.app_token
    if token is not None:
        given = connection.headers.get("x-app-token")
        if given is None or not hmac.compare_digest(given.encode(), token.encode()):
            raise HTTPException(401, "X-App-Token 값이 빠졌거나 맞지 않는다")
    user_id = connection.headers.get("x-user-id")
    if user_id is None or not user_id.strip():
        raise HTTPException(400, "X-User-Id 헤더에 유저 아이디가 있어야 한다")
    return user_id


def _query_int(request: Request, name: str) -> int | None:
    raw = request.query_params.get(name)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        raise HTTPException(422, f"{name}에는 정수를 넣는다") from None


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


@router.websocket("/v1/stream")
async def stream(websocket: WebSocket):
    try:
        user_id = current_user_id(websocket)
    except HTTPException:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    state.hub.add(user_id, websocket)
    try:
        last = await messages.last_id(state.pool, user_id)
        await websocket.send_json({"type": "ready", "last_id": last})
        while True:
            event = await websocket.receive()
            if event["type"] == "websocket.disconnect":
                break
    finally:
        state.hub.remove(user_id, websocket)
