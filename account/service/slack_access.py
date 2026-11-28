import json
import secrets
import time
from contextlib import contextmanager
from urllib.parse import urlencode, urlsplit

import requests
import sqlalchemy as sa
from cryptography.fernet import Fernet, InvalidToken

from .storage import (
    sessions,
    slack_authorizations,
    slack_connections,
    token_digest,
    users,
)

SCOPES = ("channels:read", "channels:history")
UNUSABLE_TOKENS = {"token_revoked", "token_expired"}


class SlackFailure(Exception):
    def __init__(self, status, message, code=None):
        super().__init__(message)
        self.status = status
        self.code = code


def slack_request(method, *, token=None, query=None, form=None):
    try:
        response = requests.request(
            "POST" if form is not None else "GET",
            f"https://slack.com/api/{method}",
            headers={"Authorization": f"Bearer {token}"} if token else {},
            params=query,
            data=form,
            timeout=(4, 10),
            allow_redirects=False,
        )
        if response.status_code == 429:
            raise SlackFailure(
                429, "Slack 요청 한도에 도달했습니다. 잠시 후 다시 시도해 주세요."
            )
        if not response.ok:
            raise SlackFailure(502, "Slack 서버가 요청을 처리하지 못했습니다.")
        data = response.json()
    except (requests.RequestException, ValueError):
        raise SlackFailure(502, "Slack 서버 응답을 확인할 수 없습니다.") from None

    if not isinstance(data, dict):
        raise SlackFailure(502, "Slack 서버 응답을 확인할 수 없습니다.")
    if data.get("ok") is True:
        return data
    code = data.get("error")
    if not isinstance(code, str):
        raise SlackFailure(502, "Slack에서 연동 요청을 처리하지 못했습니다.")
    if code in {"invalid_code", "code_already_used", "bad_redirect_uri"}:
        raise SlackFailure(400, "Slack 동의 링크를 다시 열어 연결해 주세요.", code)
    if code == "channel_not_found":
        raise SlackFailure(404, "Slack 채널을 찾을 수 없습니다.", code)
    if code in UNUSABLE_TOKENS | {
        "invalid_auth",
        "account_inactive",
        "invalid_refresh_token",
        "missing_scope",
        "not_in_channel",
        "access_denied",
    }:
        raise SlackFailure(
            403, "Slack에 다시 연결하거나 채널 읽기 권한을 확인해 주세요.", code
        )
    raise SlackFailure(502, "Slack에서 연동 요청을 처리하지 못했습니다.", code)


class SlackAccess:
    def __init__(self, store, env):
        self.store = store
        self.client_id = env.get("SLACK_CLIENT_ID", "")
        self.client_secret = env.get("SLACK_CLIENT_SECRET", "")
        self.redirect_uri = env.get("SLACK_REDIRECT_URI", "")
        key = env.get("ENCRYPTION_KEY", "")
        self.cipher = Fernet(key.encode()) if key else None

    def require_config(self):
        try:
            redirect = urlsplit(self.redirect_uri)
        except ValueError:
            raise SlackFailure(503, "Slack 리디렉션 주소를 확인해 주세요.") from None
        if not (
            self.client_id
            and self.client_secret
            and self.cipher
            and redirect.scheme == "https"
            and redirect.hostname
            and not redirect.fragment
            and redirect.username is None
        ):
            raise SlackFailure(503, "Slack 앱의 OAuth 설정을 확인해 주세요.")

    def authorize(self, owner, session_digest):
        self.require_config()
        state = secrets.token_urlsafe(32)
        now = int(time.time())
        record = {"state_digest": token_digest(state), "expires_at": now + 600}
        stmt = self.store.insert(slack_authorizations).values(
            session_digest=session_digest, **record
        )
        with self.owner_transaction(owner) as conn:
            row = self.find_connection(conn, owner)
            if row and row["connection_state"] == "disconnect_pending":
                raise SlackFailure(
                    409, "진행 중인 Slack 연결 해제를 다시 시도해 주세요."
                )
            conn.execute(
                slack_authorizations.delete().where(
                    slack_authorizations.c.expires_at <= now
                )
            )
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=[slack_authorizations.c.session_digest], set_=record
                )
            )
        query = urlencode(
            {
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "user_scope": ",".join(SCOPES),
                "state": state,
            }
        )
        return {"authorization_url": f"https://slack.com/oauth/v2/authorize?{query}"}

    def status(self, owner):
        with self.store.engine.connect() as conn:
            row = self.find_connection(conn, owner)
        state = row["connection_state"] if row else "disconnected"
        return {
            "connected": state in {"connected", "disconnect_pending"},
            "status": state,
            "team_id": row["team_id"] if row else None,
            "team_name": row["team_name"] if row else None,
            "slack_user_id": row["slack_user_id"] if row else None,
        }

    def exchange(self, **form):
        return slack_request(
            "oauth.v2.access",
            form={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                **form,
            },
        )

    def credential(self, payload):
        access = payload.get("access_token")
        refresh = payload.get("refresh_token")
        ttl = payload.get("expires_in")
        if (
            payload.get("token_type") != "user"
            or not isinstance(access, str)
            or not access
        ):
            raise SlackFailure(502, "Slack 사용자 토큰을 발급받지 못했습니다.")
        rotating = ttl is not None or refresh is not None
        if rotating and (
            type(ttl) is not int
            or ttl <= 0
            or not isinstance(refresh, str)
            or not refresh
        ):
            raise SlackFailure(502, "Slack 토큰 만료 정보를 확인할 수 없습니다.")
        expires_at = int(time.time()) + ttl if ttl is not None else None
        secret = json.dumps({"access_token": access, "refresh_token": refresh}).encode()
        return {"credential": self.cipher.encrypt(secret), "expires_at": expires_at}

    def connect(self, owner, session_digest, code, state):
        self.require_config()
        with self.owner_transaction(owner) as conn:
            consumed = conn.execute(
                slack_authorizations.delete()
                .where(
                    slack_authorizations.c.session_digest == session_digest,
                    slack_authorizations.c.state_digest == token_digest(state),
                    slack_authorizations.c.expires_at > int(time.time()),
                    sa.select(sessions.c.digest)
                    .where(
                        sessions.c.digest == session_digest, sessions.c.owner == owner
                    )
                    .exists(),
                )
                .returning(slack_authorizations.c.session_digest)
            ).scalar_one_or_none()
            if consumed is None:
                raise SlackFailure(
                    400, "Slack 연결 확인 값이 만료되었거나 일치하지 않습니다."
                )
            try:
                self.save_consent(conn, owner, code)
                return
            except SlackFailure as exc:
                failure = exc
        raise failure

    def save_consent(self, conn, owner, code):
        data = self.exchange(code=code, redirect_uri=self.redirect_uri)
        team, authorized = data.get("team") or {}, data.get("authed_user") or {}
        if not team.get("id") or not authorized.get("id"):
            raise SlackFailure(400, "연결할 Slack 워크스페이스와 계정을 확인해 주세요.")
        scopes = authorized.get("scope") or ""
        if not set(SCOPES).issubset(scopes.split(",")):
            raise SlackFailure(403, "Slack 공개 채널 읽기 권한이 필요합니다.")

        record = self.credential(authorized)
        save = self.store.insert(slack_connections).values(
            owner=owner,
            team_id=team["id"],
            team_name=team.get("name") or team["id"],
            slack_user_id=authorized["id"],
            **record,
        )
        save = save.on_conflict_do_update(
            index_elements=[slack_connections.c.owner],
            set_={
                **record,
                "team_name": save.excluded.team_name,
                "connection_state": "connected",
            },
            where=sa.and_(
                slack_connections.c.team_id == save.excluded.team_id,
                slack_connections.c.slack_user_id == save.excluded.slack_user_id,
            ),
        ).returning(slack_connections.c.owner)
        try:
            with conn.begin_nested():
                saved = conn.execute(save).scalar_one_or_none()
        except sa.exc.IntegrityError:
            raise SlackFailure(409, "이 Slack 계정은 이미 연결되어 있습니다.") from None
        if saved is None:
            raise SlackFailure(
                409, "연결된 Slack 계정을 해제한 후 다른 계정을 연결해 주세요."
            )

    @staticmethod
    def find_connection(conn, owner):
        statement = sa.select(slack_connections).where(
            slack_connections.c.owner == owner
        )
        return conn.execute(statement).mappings().one_or_none()

    @contextmanager
    def owner_transaction(self, owner):
        with self.store.engine.begin() as conn:
            if self.store.local:
                conn.exec_driver_sql("PRAGMA busy_timeout = 45000")
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                conn.execute(
                    sa.select(users.c.id).where(users.c.id == owner).with_for_update()
                )
            yield conn

    def decrypt(self, row):
        if not row:
            raise SlackFailure(403, "Slack이 연결되어 있지 않습니다.")
        if self.cipher is None:
            raise SlackFailure(503, "연동 토큰 암호화 키를 설정해 주세요.")
        try:
            return json.loads(self.cipher.decrypt(row["credential"]))
        except (InvalidToken, ValueError):
            raise SlackFailure(503, "저장된 Slack 토큰을 읽을 수 없습니다.") from None

    @staticmethod
    def needs_refresh(row):
        return (
            row["expires_at"] is not None and row["expires_at"] <= int(time.time()) + 60
        )

    def access_token(self, owner):
        with self.store.engine.connect() as conn:
            row = self.find_connection(conn, owner)
        credentials = self.readable_credentials(row)
        if not self.needs_refresh(row):
            return credentials["access_token"], row["credential"]

        self.require_config()
        with self.owner_transaction(owner) as conn:
            row = self.find_connection(conn, owner)
            credentials = self.readable_credentials(row)
            if not self.needs_refresh(row):
                return credentials["access_token"], row["credential"]
            try:
                data = self.exchange(
                    grant_type="refresh_token",
                    refresh_token=credentials["refresh_token"],
                )
            except SlackFailure as exc:
                if exc.code not in UNUSABLE_TOKENS | {"invalid_refresh_token"}:
                    raise
                credentials["refresh_token"] = None
                self.save_remaining_tokens(
                    conn, owner, credentials, "reconnect_required"
                )
                failure = exc
            else:
                authorized = (
                    data
                    if data.get("token_type") == "user"
                    else data.get("authed_user") or {}
                )
                updated = self.credential(authorized)
                conn.execute(
                    slack_connections.update()
                    .where(slack_connections.c.owner == owner)
                    .values(**updated)
                )
                return authorized["access_token"], updated["credential"]
        raise failure

    def readable_credentials(self, row):
        if row and row["connection_state"] == "disconnect_pending":
            raise SlackFailure(403, "진행 중인 Slack 연결 해제를 다시 시도해 주세요.")
        if row and row["connection_state"] == "reconnect_required":
            raise SlackFailure(403, "Slack에 다시 연결해 주세요.")
        return self.decrypt(row)

    def save_remaining_tokens(self, conn, owner, tokens, state):
        encrypted = self.cipher.encrypt(json.dumps(tokens).encode())
        conn.execute(
            slack_connections.update()
            .where(slack_connections.c.owner == owner)
            .values(credential=encrypted, connection_state=state)
        )

    @contextmanager
    def reading_token(self, owner):
        token, encrypted = self.access_token(owner)
        try:
            yield token
        except SlackFailure as exc:
            if exc.code in UNUSABLE_TOKENS:
                with self.owner_transaction(owner) as conn:
                    row = self.find_connection(conn, owner)
                    if (
                        row
                        and row["connection_state"] == "connected"
                        and row["credential"] == encrypted
                    ):
                        tokens = self.decrypt(row)
                        if exc.code == "token_expired" and tokens["refresh_token"]:
                            conn.execute(
                                slack_connections.update()
                                .where(slack_connections.c.owner == owner)
                                .values(expires_at=0)
                            )
                        else:
                            tokens["access_token"] = None
                            self.save_remaining_tokens(
                                conn, owner, tokens, "reconnect_required"
                            )
            raise

    def disconnect(self, owner):
        with self.owner_transaction(owner) as conn:
            conn.execute(
                slack_authorizations.delete().where(
                    slack_authorizations.c.session_digest.in_(
                        sa.select(sessions.c.digest).where(sessions.c.owner == owner)
                    )
                )
            )
            row = self.find_connection(conn, owner)
            if not row:
                return
            try:
                tokens = self.decrypt(row)
                self.revoke_tokens(conn, owner, tokens)
            except SlackFailure as exc:
                conn.execute(
                    slack_connections.update()
                    .where(slack_connections.c.owner == owner)
                    .values(connection_state="disconnect_pending")
                )
                failure = exc
            else:
                conn.execute(
                    slack_connections.delete().where(slack_connections.c.owner == owner)
                )
                return
        raise failure

    def revoke_tokens(self, conn, owner, tokens):
        for name in ("refresh_token", "access_token"):
            token = tokens[name]
            if not token:
                continue
            try:
                revoked = slack_request("auth.revoke", token=token)
                if revoked.get("revoked") is not True:
                    raise SlackFailure(
                        502, "Slack에서 토큰 해제를 확인하지 못했습니다."
                    )
            except SlackFailure as exc:
                if exc.code not in UNUSABLE_TOKENS:
                    raise SlackFailure(
                        exc.status,
                        "Slack 토큰 폐기를 확인하지 못했습니다. 다시 시도해 주세요.",
                        exc.code,
                    ) from None
            tokens[name] = None
            if any(tokens.values()):
                self.save_remaining_tokens(conn, owner, tokens, "disconnect_pending")

    def list_channels(self, owner, limit, cursor):
        with self.reading_token(owner) as token:
            data = slack_request(
                "conversations.list",
                token=token,
                query={
                    "types": "public_channel",
                    "exclude_archived": "true",
                    "limit": limit,
                    **({"cursor": cursor} if cursor else {}),
                },
            )
        return {
            "channels": [
                {"id": ch["id"], "name": ch["name"]}
                for ch in data.get("channels", [])
                if is_public_channel(ch)
            ],
            "next_cursor": next_cursor(data),
        }

    def read_channel(self, owner, channel_id, limit, cursor):
        with self.reading_token(owner) as token:
            channel = slack_request(
                "conversations.info", token=token, query={"channel": channel_id}
            )
            if not is_public_channel(channel.get("channel") or {}):
                raise SlackFailure(
                    403, "공개 Slack 채널에서만 메시지를 읽을 수 있습니다."
                )
            data = slack_request(
                "conversations.history",
                token=token,
                query={
                    "channel": channel_id,
                    "limit": limit,
                    **({"cursor": cursor} if cursor else {}),
                },
            )
        return {
            "channel_id": channel_id,
            "messages": [
                {
                    "ts": message["ts"],
                    "user": message.get("user"),
                    "text": message["text"][:4000],
                }
                for message in data.get("messages", [])
                if isinstance(message.get("text"), str) and message.get("ts")
            ],
            "next_cursor": next_cursor(data),
        }


def is_public_channel(channel):
    return channel.get("is_channel") is True and channel.get("is_private") is False


def next_cursor(data):
    return (data.get("response_metadata") or {}).get("next_cursor") or None
