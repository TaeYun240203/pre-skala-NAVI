# /// script
# requires-python = ">=3.14"
# dependencies = ["fastapi", "uvicorn[standard]"]
# ///
import itertools
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request as BackendRequest, build_opener

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict


KST = timezone(timedelta(hours=9))
APP_TOKEN = os.environ.get("APP_TOKEN")
BACKEND_ME = "http://127.0.0.1:8002/api/me"
ITEMS_PATH = "/vault/v1/items"
FIELDS = {
    "login": (("username", "password"), ("totp_seed",)),
    "card": (("card_number", "card_expiry", "card_cvc"), ("card_holder",)),
}
FORMATS = {
    "card_number": r"[0-9]{12,19}",
    "card_expiry": r"(?:0[1-9]|1[0-2])/[0-9]{2}",
    "card_cvc": r"[0-9]{3,4}",
    "totp_seed": r"[A-Z2-7]+=*",
}
items = {}
ids = itertools.count(1)
app = FastAPI(openapi_url=None)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


backend = build_opener(ProxyHandler({}), NoRedirect())


def authorize(request: Request):
    user_id = request.headers.get("x-user-id", "")
    if not user_id.strip():
        raise HTTPException(400, "X-User-Id 헤더가 필요해요.")
    if APP_TOKEN is not None and request.headers.get("x-app-token") != APP_TOKEN:
        raise HTTPException(401, "앱 토큰을 확인해 주세요.")

    authorization = request.headers.get("authorization", "")
    try:
        with backend.open(BackendRequest(BACKEND_ME, headers={"Authorization": authorization}), timeout=3) as res:
            account = json.load(res) if res.status == 200 else None
    except HTTPError as error:
        error.close()
        raise HTTPException(401, "로그인을 확인해 주세요.") from None
    except OSError:
        raise HTTPException(503, "계정 서버에 연결할 수 없어요.") from None
    except ValueError:
        account = None
    if not isinstance(account, dict) or account.get("user_id") != user_id:
        raise HTTPException(401, "로그인을 확인해 주세요.")
    return user_id


class VaultPut(BaseModel):
    model_config = ConfigDict(strict=True)

    site: str
    kind: Literal["login", "card"]
    label: str
    values: dict[str, str]


def invalid(field):
    raise HTTPException(422, f"{field} 형식을 확인해 주세요.")


@app.exception_handler(RequestValidationError)
async def invalid_request(_request, error):
    known = {"site", "kind", "label", "values"}
    field = next((entry["loc"][1] for entry in error.errors()
                  if len(entry["loc"]) > 1 and entry["loc"][1] in known), "본문")
    return JSONResponse({"detail": f"{field} 형식을 확인해 주세요."}, status_code=422)


def validate(body):
    if (not body.site.startswith("https://") or len(body.site) > 255
            or any(char.isspace() or ord(char) < 32 or char in "/?#\\" for char in body.site[8:])):
        invalid("site")
    try:
        site = urlsplit(body.site)
        if not site.hostname or site.port == 0:
            invalid("site")
    except ValueError:
        invalid("site")
    if not 1 <= len(body.label) <= 40:
        invalid("label")

    required, optional = FIELDS[body.kind]
    allowed = required + optional
    if set(body.values).difference(allowed):
        invalid("values")
    for field in required:
        if field not in body.values:
            invalid(field)
    for field, value in body.values.items():
        if not 1 <= len(value) <= 256 or (field in FORMATS and not re.fullmatch(FORMATS[field], value)):
            invalid(field)
    return [field for field in allowed if field in body.values]


@app.middleware("http")
async def log_request(request, call_next):
    response = await call_next(request)
    item = getattr(request.state, "item", None)
    if request.method == "DELETE" and request.url.path.startswith(ITEMS_PATH + "/"):
        path = f"{ITEMS_PATH}/{item['id']}" if item else ITEMS_PATH + "/{id}"
    else:
        path = ITEMS_PATH if request.url.path == ITEMS_PATH else "-"
    line = f"[vault] {request.method} {path} {response.status_code}"
    if item:
        site = "https://" + urlsplit(item["site"]).netloc.rsplit("@", 1)[-1]
        details = {"id": item["id"], "site": site, "kind": item["kind"], "fields": item["fields"]}
        line += " " + json.dumps(details, ensure_ascii=True)
    print(line, flush=True)
    return response


@app.get(ITEMS_PATH)
async def list_items(user_id: Annotated[str, Depends(authorize)]):
    return {"items": [item for item, _ in reversed(items.get(user_id, {}).values())]}


@app.put(ITEMS_PATH)
async def put_item(request: Request, body: VaultPut, user_id: Annotated[str, Depends(authorize)]):
    fields = validate(body)
    user_items = items.setdefault(user_id, {})
    key = (body.site, body.kind)
    prior = user_items.pop(key, None)
    item = {
        "id": prior[0]["id"] if prior else f"v_{next(ids)}",
        "site": body.site,
        "kind": body.kind,
        "label": body.label,
        "fields": fields,
        "hint": body.values["card_number"][-4:] if body.kind == "card" else None,
        "updated_at": datetime.now(KST).isoformat(timespec="milliseconds"),
    }
    user_items[key] = (item, body.values)
    request.state.item = item
    return item


@app.delete(ITEMS_PATH + "/{item_id}", status_code=204)
async def delete_item(request: Request, item_id: str, user_id: Annotated[str, Depends(authorize)]):
    user_items = items.get(user_id, {})
    for key, (item, _) in user_items.items():
        if item["id"] == item_id:
            del user_items[key]
            request.state.item = item
            return Response(status_code=204)
    raise HTTPException(404, "항목을 찾을 수 없어요.")


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8003, access_log=False, log_level="warning")
