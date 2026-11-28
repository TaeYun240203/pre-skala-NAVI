import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql, sqlite

tables = sa.MetaData(schema="account")
users = sa.Table(
    "users",
    tables,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column(
        "user_id",
        sa.String,
        sa.Computed("'u_' || CAST(id AS TEXT)", persisted=True),
        unique=True,
    ),
    sa.Column("google_sub", sa.String, unique=True),
    sa.Column("email", sa.String),
    sa.Column("name", sa.String, nullable=False),
    sa.Column("picture", sa.String),
    sa.Column("plan", sa.String, nullable=False, server_default="free"),
    sa.Column("age", sa.Integer),
    sa.Column("phone", sa.String),
    sa.Column("occupation", sa.String),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
    sqlite_autoincrement=True,
)
sessions = sa.Table(
    "sessions",
    tables,
    sa.Column("digest", sa.String(64), primary_key=True),
    sa.Column("owner", sa.ForeignKey(users.c.id), nullable=False, index=True),
    sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
)
permissions = sa.Table(
    "permissions",
    tables,
    sa.Column("owner", sa.ForeignKey(users.c.id), primary_key=True),
    sa.Column("service", sa.String, primary_key=True),
    sa.Column("credential", sa.LargeBinary, nullable=False),
)
google_writes = sa.Table(
    "google_writes",
    tables,
    sa.Column("owner", sa.ForeignKey(users.c.id), primary_key=True),
    sa.Column("dedupe_key", sa.String, primary_key=True),
    sa.Column("kind", sa.String, nullable=False),
    sa.Column("google_id", sa.String, nullable=False),
    sa.Column("result", sa.Text, nullable=False),
    sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False,
        server_default=sa.func.now(),
    ),
    sa.CheckConstraint("kind IN ('event', 'draft', 'send')"),
    sa.Index("ix_google_writes_owner_kind_google_id", "owner", "kind", "google_id"),
)
slack_authorizations = sa.Table(
    "slack_authorizations",
    tables,
    sa.Column("session_digest", sa.String(64), primary_key=True),
    sa.Column("state_digest", sa.String(64), nullable=False),
    sa.Column("expires_at", sa.BigInteger, nullable=False, index=True),
)
slack_connections = sa.Table(
    "slack_connections",
    tables,
    sa.Column("owner", sa.ForeignKey(users.c.id), primary_key=True),
    sa.Column("team_id", sa.String, nullable=False),
    sa.Column("team_name", sa.String, nullable=False),
    sa.Column("slack_user_id", sa.String, nullable=False),
    sa.Column("credential", sa.LargeBinary, nullable=False),
    sa.Column("expires_at", sa.BigInteger),
    sa.Column(
        "connection_state", sa.String, nullable=False, server_default="connected"
    ),
    sa.UniqueConstraint("team_id", "slack_user_id"),
)


def public_account(row):
    return {
        **{
            field: row[field]
            for field in ("user_id", "name", "email", "plan", "picture")
        },
        "profile": {field: row[field] for field in ("age", "phone", "occupation")},
    }


def token_digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Store:
    def __init__(self, url):
        address = sa.make_url(url)
        self.local = address.get_backend_name() == "sqlite"
        if address.drivername in {"postgres", "postgresql"}:
            address = address.set(drivername="postgresql+psycopg")
        options = {"pool_pre_ping": True, "hide_parameters": True}
        if self.local:
            options["execution_options"] = {"schema_translate_map": {"account": None}}
            if address.database in {None, "", ":memory:"}:
                options.update(
                    poolclass=sa.pool.StaticPool,
                    connect_args={"check_same_thread": False},
                )
            else:
                Path(address.database).parent.mkdir(parents=True, exist_ok=True)
        self.engine = sa.create_engine(address, **options)
        self.insert = sqlite.insert if self.local else postgresql.insert

    def prepare(self):
        with self.engine.begin() as conn:
            if not self.local:
                conn.execute(sa.text("SELECT pg_advisory_xact_lock(486171012)"))
                if not conn.scalar(sa.text("SELECT to_regnamespace('account')")):
                    conn.execute(sa.schema.CreateSchema("account"))
            tables.create_all(conn)
            schema = None if self.local else "account"
            inspector = sa.inspect(conn)
            columns = inspector.get_columns("users", schema=schema)
            if not any(column["name"] == "occupation" for column in columns):
                # Preserve any legacy income values without treating them as occupations.
                table = "users" if self.local else "account.users"
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN occupation VARCHAR")
            columns = inspector.get_columns("slack_connections", schema=schema)
            if not any(column["name"] == "connection_state" for column in columns):
                table = (
                    "slack_connections" if self.local else "account.slack_connections"
                )
                conn.exec_driver_sql(
                    f"ALTER TABLE {table} ADD COLUMN connection_state VARCHAR NOT NULL DEFAULT 'connected'"
                )

    def sign_in(self, name, subject=None, email=None, picture=None):
        fields = {"name": name, "email": email, "picture": picture}
        query = self.insert(users).values(google_sub=subject, **fields)
        now = datetime.now(UTC)
        deadline = now + timedelta(days=7)
        secret = secrets.token_urlsafe(36)
        with self.engine.begin() as conn:
            if subject:
                insert = query.on_conflict_do_nothing(index_elements=[users.c.google_sub])
                row = conn.execute(insert.returning(users)).mappings().one_or_none()
                is_new_user = row is not None
                if row is None:
                    row = (
                        conn.execute(
                            users.update()
                            .where(users.c.google_sub == subject)
                            .values(**fields)
                            .returning(users)
                        )
                        .mappings()
                        .one()
                    )
            else:
                # 개발 계정 이름에 고유 제약이 없어 조회와 생성을 한 번에 하나씩 진행한다.
                if self.local:
                    conn.exec_driver_sql("BEGIN IMMEDIATE")
                else:
                    conn.execute(
                        sa.text("SELECT pg_advisory_xact_lock(486171013, hashtext(:name))"),
                        {"name": name},
                    )
                row = (
                    conn.execute(
                        sa.select(users)
                        .where(users.c.google_sub.is_(None), users.c.name == name)
                        .order_by(users.c.id)
                        .limit(1)
                    )
                    .mappings()
                    .first()
                )
                is_new_user = row is None
                if row is None:
                    row = conn.execute(query.returning(users)).mappings().one()
            conn.execute(
                sessions.delete().where(
                    sessions.c.owner == row["id"], sessions.c.deadline <= now
                )
            )
            conn.execute(
                sessions.insert().values(
                    owner=row["id"], deadline=deadline, digest=token_digest(secret)
                )
            )
        return {
            "user": public_account(row),
            "access_token": secret,
            "is_new_user": is_new_user,
            "expires_at": deadline.isoformat(timespec="milliseconds"),
        }

    def session_user(self, digest):
        lookup = (
            sa.select(users)
            .join(sessions, sessions.c.owner == users.c.id)
            .where(
                sessions.c.digest == digest,
                sessions.c.deadline > datetime.now(UTC),
            )
        )
        with self.engine.connect() as conn:
            return conn.execute(lookup).mappings().one_or_none()

    def grant_map(self, owner):
        with self.engine.connect() as conn:
            return dict(
                conn.execute(
                    sa.select(permissions.c.service, permissions.c.credential).where(
                        permissions.c.owner == owner
                    )
                ).all()
            )

    def forget(self, owner, credential):
        with self.engine.begin() as conn:
            conn.execute(
                permissions.delete().where(
                    permissions.c.owner == owner, permissions.c.credential == credential
                )
            )
