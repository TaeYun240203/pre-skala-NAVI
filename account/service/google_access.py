from functools import partial

import requests
from cryptography.fernet import Fernet, InvalidToken
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport.requests import Request
from google.oauth2.id_token import verify_oauth2_token

from .storage import permissions

SCOPES = {
    "calendar": "https://www.googleapis.com/auth/calendar.events",
    "gmail": "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.compose",
}
READ_SCOPES = {
    "calendar": {SCOPES["calendar"], "https://www.googleapis.com/auth/calendar.readonly"},
    "gmail": {"https://www.googleapis.com/auth/gmail.readonly"},
}
WRITE_SCOPES = {
    "calendar": SCOPES["calendar"],
    "gmail": "https://www.googleapis.com/auth/gmail.compose",
}
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"


class GoogleFailure(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class ExpiredConsent(GoogleFailure):
    def __init__(self):
        super().__init__(403, "Google 권한이 만료됐습니다. 다시 연결해 주세요.")


class ReconnectRequired(GoogleFailure):
    def __init__(self):
        super().__init__(403, "앱의 연동 화면에서 구글 연동을 껐다가 캘린더와 Gmail을 각각 다시 켜 주세요. 끄면 두 서비스가 함께 해제돼요.")


def send(method, url, **kwargs):
    try:
        response = requests.request(
            method, url, timeout=(4, 10), allow_redirects=False, **kwargs
        )
    except requests.RequestException:
        raise GoogleFailure(502, "Google 서버에 연결하지 못했습니다.") from None
    if response.status_code >= 500 or response.status_code == 429:
        raise GoogleFailure(502, "Google 서버가 일시적으로 요청을 처리할 수 없습니다.")
    return response


def data_of(response):
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise GoogleFailure(502, "Google 응답 형식을 확인할 수 없습니다.")
    return body


def read_api(url, access, params=None):
    response = send(
        "GET", url, headers={"Authorization": "Bearer " + access}, params=params
    )
    if response.status_code != 200:
        code = response.status_code
        raise GoogleFailure(
            code if code in {403, 404} else 502, "Google 항목을 읽을 수 없습니다."
        )
    return data_of(response)


def write_api(method, url, access, body=None):
    response = send(
        method, url, headers={"Authorization": "Bearer " + access}, json=body
    )
    code = response.status_code
    if code == 403:
        raise ReconnectRequired()
    if code not in {200, 201, 204}:
        raise GoogleFailure(
            code if code in {404, 409, 410} else 502,
            "Google 항목을 변경할 수 없습니다.",
        )
    return {} if code == 204 else data_of(response)


class GoogleAccess:
    def __init__(self, store, env):
        self.store = store
        self.server_id = env.get("GOOGLE_SERVER_CLIENT_ID", "").strip()
        self.ios_id = env.get("GOOGLE_IOS_CLIENT_ID", "").strip()
        self.secret = env.get("GOOGLE_CLIENT_SECRET", "")
        self.redirect = env.get("GOOGLE_REDIRECT_URI", "")
        key = env.get("ENCRYPTION_KEY", "")
        self.cipher = Fernet(key.encode()) if key else None

    def verify(self, encoded, audiences):
        if not audiences:
            raise GoogleFailure(503, "Google OAuth 클라이언트 ID를 설정해 주세요.")
        try:
            with requests.Session() as session:
                claims = verify_oauth2_token(
                    encoded, partial(Request(session=session), timeout=8), audiences
                )
        except TransportError:
            raise GoogleFailure(502, "Google 서명 키를 가져오지 못했습니다.") from None
        except (GoogleAuthError, ValueError):
            raise GoogleFailure(401, "Google ID 토큰 검증에 실패했습니다.") from None
        if not claims.get("sub"):
            raise GoogleFailure(401, "Google 사용자 식별자가 없습니다.")
        return claims

    def login(self, encoded):
        clients = [value for value in (self.server_id, self.ios_id) if value]
        claims = self.verify(encoded, clients)
        if not claims.get("email") or claims.get("email_verified") is not True:
            raise GoogleFailure(401, "인증된 Google 이메일이 필요합니다.")
        return self.store.sign_in(
            claims.get("name") or claims["email"],
            claims["sub"],
            claims["email"],
            claims.get("picture"),
        )

    def issue(self, grant_type, **payload):
        if not (self.server_id and self.secret and self.cipher):
            raise GoogleFailure(
                503, "Google 서버 OAuth 클라이언트와 암호화 키를 설정해 주세요."
            )
        result = send(
            "POST",
            TOKEN_ENDPOINT,
            data={
                "grant_type": grant_type,
                "client_id": self.server_id,
                "client_secret": self.secret,
                **payload,
            },
        )
        data = data_of(result)
        if (
            result.status_code == 200
            and isinstance(data.get("access_token"), str)
            and data["access_token"]
        ):
            return data
        if data.get("error") == "invalid_grant":
            if grant_type == "refresh_token":
                raise ExpiredConsent()
            raise GoogleFailure(
                400, "일회용 인증 코드가 만료되었거나 이미 사용되었습니다."
            )
        raise GoogleFailure(502, "Google 토큰 교환에 실패했습니다.")

    def decrypt(self, encrypted):
        if self.cipher is None:
            raise GoogleFailure(503, "토큰 암호화 키를 설정해 주세요.")
        try:
            return self.cipher.decrypt(encrypted).decode()
        except InvalidToken:
            raise GoogleFailure(
                503, "저장된 Google 토큰의 암호화 키를 확인해 주세요."
            ) from None

    def refresh(self, owner, encrypted):
        try:
            renewed = self.issue("refresh_token", refresh_token=self.decrypt(encrypted))
        except ExpiredConsent:
            self.store.forget(owner, encrypted)
            raise
        if renewed.get("refresh_token"):
            replacement = self.cipher.encrypt(renewed["refresh_token"].encode())
            with self.store.engine.begin() as conn:
                conn.execute(
                    permissions.update()
                    .where(
                        permissions.c.owner == owner,
                        permissions.c.credential == encrypted,
                    )
                    .values(credential=replacement)
                )
            encrypted = replacement
        return renewed, encrypted

    def connect(self, user, code, service):
        if not user["google_sub"]:
            raise GoogleFailure(403, "Google 로그인 후 연동할 수 있습니다.")
        owner = user["id"]
        exchanged = self.issue(
            "authorization_code", code=code, redirect_uri=self.redirect
        )
        if exchanged.get("id_token"):
            identity = self.verify(exchanged["id_token"], [self.server_id])
        else:
            identity = read_api(
                "https://openidconnect.googleapis.com/v1/userinfo",
                exchanged["access_token"],
            )
        if identity.get("sub") != user["google_sub"]:
            raise GoogleFailure(403, "로그인한 계정과 동의한 계정이 다릅니다.")
        if not READ_SCOPES[service].intersection(exchanged.get("scope", "").split()):
            raise GoogleFailure(403, "요청한 서비스의 읽기 권한이 필요합니다.")
        if exchanged.get("refresh_token"):
            credential = self.cipher.encrypt(exchanged["refresh_token"].encode())
        else:
            credentials_by_service = self.store.grant_map(owner)
            for stored in dict.fromkeys(credentials_by_service.values()):
                try:
                    grant, credential = self.refresh(owner, stored)
                except ExpiredConsent:
                    continue
                scopes = grant.get("scope")
                if (
                    scopes is None and credentials_by_service.get(service) == stored
                ) or READ_SCOPES[service].intersection((scopes or "").split()):
                    break
            else:
                raise GoogleFailure(400, "Google 오프라인 권한에 다시 동의해 주세요.")
        stmt = self.store.insert(permissions).values(
            owner=owner, service=service, credential=credential
        )
        with self.store.engine.begin() as conn:
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=[permissions.c.owner, permissions.c.service],
                    set_={"credential": credential},
                )
            )

    def disconnect(self, owner):
        for value in set(self.store.grant_map(owner).values()):
            result = send(
                "POST",
                "https://oauth2.googleapis.com/revoke",
                data={"token": self.decrypt(value)},
            )
            if result.status_code != 200 and not (
                result.status_code == 400
                and data_of(result).get("error") == "invalid_token"
            ):
                raise GoogleFailure(
                    502, "연결 해제를 완료하지 못했습니다. 다시 시도해 주세요."
                )
            self.store.forget(owner, value)

    def for_service(self, owner, service, *, write=False):
        stored = self.store.grant_map(owner).get(service)
        if stored is None:
            if write:
                raise ReconnectRequired()
            raise GoogleFailure(403, f"{service} 읽기 권한을 먼저 연결해 주세요.")
        fresh, current = self.refresh(owner, stored)
        if write:
            if WRITE_SCOPES[service] not in fresh.get("scope", "").split():
                raise ReconnectRequired()
            return fresh["access_token"]
        if "scope" in fresh and not READ_SCOPES[service].intersection(fresh["scope"].split()):
            with self.store.engine.begin() as conn:
                conn.execute(
                    permissions.delete().where(
                        permissions.c.owner == owner,
                        permissions.c.service == service,
                        permissions.c.credential == current,
                    )
                )
            raise ExpiredConsent()
        return fresh["access_token"]
