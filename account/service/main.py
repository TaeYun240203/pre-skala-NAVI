from contextlib import asynccontextmanager
from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .google_access import GoogleAccess, GoogleFailure
from .harness import harness
from .settings import ROOT, load_local_settings
from .storage import Store, public_account, sessions, token_digest, users


class Payload(BaseModel):
    model_config = ConfigDict(extra="ignore")


Credential = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16384)
]


class SignIn(Payload):
    id_token: Credential


class Demo(Payload):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]


class Consent(Payload):
    code: Credential
    service: Literal["calendar", "gmail"]


class EditProfile(Payload):
    age: int | None = Field(None, ge=0, le=150, strict=True)
    phone: str | None = Field(None, max_length=32)
    income: str | None = Field(None, max_length=120)


def create_app():
    env = load_local_settings()
    store = Store(
        env.get("DATABASE_URL") or f"sqlite:///{ROOT / 'data' / 'accounts.db'}"
    )
    google = GoogleAccess(store, env)
    demo_enabled = env.get("DEV_LOGIN_ENABLED", "").lower() in {"1", "true"}
    mcp, internal_route = harness(store, google, env.get("INTERNAL_TOKEN", ""))

    @asynccontextmanager
    async def lifespan(app):
        try:
            store.prepare()
            async with mcp.session_manager.run():
                yield
        finally:
            store.engine.dispose()

    app = FastAPI(
        title="Pre-SKALA 계정 서비스", lifespan=lifespan, docs_url=None, redoc_url=None
    )
    app.router.routes.append(internal_route)
    origins = [v.strip() for v in env.get("CORS_ORIGINS", "").split(",") if v.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["POST", "GET", "PATCH"],
            allow_headers=["Content-Type", "Authorization"],
        )

    @app.middleware("http")
    async def prevent_cache(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(GoogleFailure)
    async def google_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=error.status)

    @app.exception_handler(RequestValidationError)
    async def bad_input(request, error):
        return JSONResponse({"detail": "요청 필드를 확인해 주세요."}, status_code=422)

    def principal(
        auth: Annotated[
            HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
        ],
    ):
        if auth:
            digest = token_digest(auth.credentials)
            user = store.session_user(digest)
            if user:
                return user, digest
        raise HTTPException(
            401, "로그인이 필요합니다.", headers={"WWW-Authenticate": "Bearer"}
        )

    def connected(user):
        services = sorted(store.grant_map(user["id"]))
        return {
            "google": {
                "connected": bool(services),
                "services": services,
                "email": user["email"] if services else None,
            }
        }

    @app.get("/health", include_in_schema=False)
    @app.get("/api/health")
    def health():
        try:
            with store.engine.connect() as conn:
                conn.execute(sa.select(1))
        except sa.exc.SQLAlchemyError:
            raise HTTPException(503, "DB 연결을 확인해 주세요.") from None
        return {"status": "ok"}

    @app.post("/api/auth/google")
    def sign_in(body: SignIn):
        return google.login(body.id_token)

    @app.post("/api/auth/dev")
    def demo(body: Demo):
        if not demo_enabled:
            raise HTTPException(404, "개발 로그인이 꺼져 있습니다.")
        return store.sign_in(body.name)

    @app.post("/api/auth/logout", status_code=204)
    def logout(identity=Depends(principal)):
        with store.engine.begin() as conn:
            conn.execute(sessions.delete().where(sessions.c.digest == identity[1]))
        return Response(status_code=204)

    @app.get("/api/me")
    def me(identity=Depends(principal)):
        return public_account(identity[0])

    @app.patch("/api/me")
    def patch(body: EditProfile, identity=Depends(principal)):
        user = identity[0]
        changes = body.model_dump(exclude_unset=True)
        if changes:
            with store.engine.begin() as conn:
                user = (
                    conn.execute(
                        users.update()
                        .where(users.c.id == user["id"])
                        .values(**changes)
                        .returning(users)
                    )
                    .mappings()
                    .one()
                )
        return public_account(user)

    @app.get("/api/integrations")
    def status(identity=Depends(principal)):
        return connected(identity[0])

    @app.post("/api/integrations/google")
    def enable(body: Consent, identity=Depends(principal)):
        user = identity[0]
        google.connect(user, body.code, body.service)
        return connected(user)

    @app.post("/api/integrations/google/disconnect")
    def disable(identity=Depends(principal)):
        user = identity[0]
        google.disconnect(user["id"])
        return connected(user)

    return app


app = create_app()
