import os

import psycopg
from fastapi import FastAPI

from aom import router as aom_router

app = FastAPI(title="psh-14")
app.include_router(aom_router)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/")
def root():
    return {"team": "psh-14", "message": "hello from hack2026-team14.pre-skala.com"}


@app.get("/db")
def db():
    """RDS 연결과 pgvector 확인"""
    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=5) as conn:
        version = conn.execute("select version()").fetchone()[0]
        vector = conn.execute(
            "select extversion from pg_extension where extname = 'vector'"
        ).fetchone()
    return {"postgres": version.split(",")[0], "pgvector": vector[0] if vector else None}
