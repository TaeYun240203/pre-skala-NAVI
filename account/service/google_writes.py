import json
from contextlib import contextmanager
from datetime import UTC, datetime

import sqlalchemy as sa

from .storage import google_writes, users


class WriteFailure(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def approval_time(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise WriteFailure("bad_argument", "승인 시각은 ISO 날짜와 시간이어야 합니다.") from None
    if parsed.tzinfo is None:
        raise WriteFailure("bad_argument", "승인 시각에 UTC 오프셋이 필요합니다.")
    return parsed.astimezone(UTC)


class WriteLedger:
    def __init__(self, store):
        self.store = store

    @contextmanager
    def transaction(self, owner: int):
        # Serialize writes for one owner through the provider call and ledger insert.
        with self.store.engine.begin() as conn:
            if self.store.local:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                conn.execute(sa.select(users.c.id).where(users.c.id == owner).with_for_update(key_share=True))
            yield conn

    def find(self, conn, owner: int, *, key=None, kind=None, google_id=None):
        query = sa.select(google_writes).where(google_writes.c.owner == owner)
        if key is not None:
            query = query.where(google_writes.c.dedupe_key == key)
        if kind is not None:
            query = query.where(google_writes.c.kind == kind)
        if google_id is not None:
            query = query.where(google_writes.c.google_id == google_id)
        return conn.execute(query).mappings().first()

    def record(self, conn, owner: int, key: str, kind: str, google_id: str, result):
        stmt = self.store.insert(google_writes).values(
            owner=owner, dedupe_key=key, kind=kind, google_id=google_id,
            result=json.dumps(result, ensure_ascii=False), created_at=datetime.now(UTC),
        )
        conn.execute(stmt.on_conflict_do_nothing())

    def replay(self, row, kind: str):
        if row["kind"] != kind:
            raise WriteFailure("bad_argument", "이미 다른 작업에 사용한 중복 방지 키입니다.")
        return {**json.loads(row["result"]), "duplicate": True}
