# 개인정보 볼트

## 실행

모든 명령은 `vault/`에서 실행합니다. 로컬 확인에는 Python 3.14와 uv, Docker가 필요합니다.

```sh
docker compose up -d
```

사용자 확인은 main의 계정 서비스(`account/`)가 맡습니다. 계정 서비스를 개발용 로그인을 켜고 `8001`에서 실행합니다(실행 방법은 `account/README.md`).

```sh
cd ../account && DEV_LOGIN_ENABLED=true ../.venv/bin/uvicorn service.main:app --host 127.0.0.1 --port 8001
```

main에는 아직 `/computer/browse` 중계가 없습니다. `browse`를 손으로 확인할 때만 가짜 중계를 별도 터미널에서 실행합니다. 중계는 받은 본문과 `X-Internal-Token`을 출력하므로 시연용 데이터와 로컬 전용 토큰만 쓰세요.

```sh
uv run python tools/fake_relay.py 30
```

중계는 요청을 화면에 찍은 뒤 인자로 받은 30초를 기다립니다. `tools/fake_backend.py`는 계정 서비스 없이 `Bearer dev-token`을 `u_1`로 답하는 시험용 도구입니다. 계정 서비스 대신 쓸 때만 `BACKEND_URL='http://127.0.0.1:8005'`로 지정합니다.

새 시연 DB를 처음 쓸 때 볼트를 실행할 셸에서 키를 만듭니다. 같은 DB를 재사용할 때는 기존 키를 `VAULT_KEY`에 설정합니다.

```sh
export VAULT_KEY="$(uv run python -c 'from base64 import b64encode; from secrets import token_bytes; print(b64encode(token_bytes(32)).decode("ascii"))')"
```

### 로컬 서버

앱의 가짜 볼트가 `8003`을 사용 중이면 앱 담당자에게 알리고 이 확인에는 빈 포트를 `VAULT_PORT`로 지정합니다. 요청을 보낼 터미널에도 같은 포트를 설정하세요.

```sh
export DATABASE_URL='postgresql://postgres:postgres@localhost:5434/postgres'
export BACKEND_URL='http://127.0.0.1:8001'
export COMPUTER_BROWSE_URL='http://127.0.0.1:8006/computer/browse'
export INTERNAL_TOKEN='local-internal-token'
uv run uvicorn app.main:app --host 0.0.0.0 --port "${VAULT_PORT:-8003}" --workers 1
```

### Docker Desktop에서 컨테이너로 실행

로컬 볼트 서버를 종료한 뒤 실행합니다. DB와 계정 서비스, 가짜 중계는 계속 실행 중이어야 합니다. 확인을 마친 컨테이너는 `docker stop vault-local`로 종료합니다.

```sh
docker build --platform linux/amd64 -t vault:local .
docker run -d --rm --name vault-local --platform linux/amd64 \
  -p "127.0.0.1:${VAULT_PORT:-8003}:8000" \
  -e DATABASE_URL='postgresql://postgres:postgres@host.docker.internal:5434/postgres' \
  -e BACKEND_URL='http://host.docker.internal:8001' \
  -e COMPUTER_BROWSE_URL='http://host.docker.internal:8006/computer/browse' \
  -e INTERNAL_TOKEN -e VAULT_KEY vault:local
```

두 실행 방식 모두 다음 GET 요청으로 상태를 확인합니다. 응답은 `200`과 `{"ok":true}`입니다.

```sh
curl -fsS "http://127.0.0.1:${VAULT_PORT:-8003}/vault/health"
```

## 시험

볼트 시험은 대상 DB의 항목을 비웁니다. 시연용 항목을 만들기 전에 실행하세요. 보존할 항목이 있다면 별도 시험 DB를 준비하고 `DATABASE_URL`로 지정하세요.

```sh
docker compose up -d
uv run pytest
uv run ruff check
```

## 손으로 확인

위의 실행 절차대로 계정 서비스, 가짜 중계, 로컬 볼트를 띄웁니다. 요청은 다른 터미널의 Bash에서 보냅니다. 그 터미널에도 볼트와 같은 `INTERNAL_TOKEN`을 설정합니다. 명령은 `jq`와 `nc`를 사용합니다.

1. 계정 서비스의 개발용 로그인으로 토큰을 받고, 같은 합성 로그인 항목을 두 번 넣습니다. 목록에 남은 한 항목의 번호와 필드 이름을 확인합니다.

```bash
login=$(curl -fsS -X POST http://127.0.0.1:8001/api/auth/dev \
  -H 'Content-Type: application/json' -d '{"name":"볼트 시연"}')
token=$(jq -er .access_token <<<"$login")
uid=$(jq -er .user.user_id <<<"$login")
vault_url="http://127.0.0.1:${VAULT_PORT:-8003}"
site='https://vault-demo.test'
demo_user='join-synthetic-user'
demo_password='join-synthetic-password'

app_request() {
  curl -fsS -H "X-User-Id: $uid" -H "Authorization: Bearer $token" ${APP_TOKEN:+-H "X-App-Token: $APP_TOKEN"} "$@"
}

put_demo() {
  jq -cn --arg site "$site" --arg user "$demo_user" --arg password "$demo_password" \
    '{site:$site, kind:"login", label:"통합 확인 계정", values:{username:$user,password:$password}}' |
    app_request -X PUT -H 'Content-Type: application/json' --data-binary @- \
      "$vault_url/vault/v1/items"
}

first_id=$(put_demo | jq -er .id)
item_id=$(put_demo | jq -er .id)
test "$first_id" = "$item_id"
app_request "$vault_url/vault/v1/items" |
  jq -e --arg id "$item_id" --arg user "$demo_user" --arg password "$demo_password" '
    .items | select(length == 1 and .[0].id == $id and
      .[0].fields == ["username", "password"] and
      (tostring | (contains($user) or contains($password)) | not))
  '
```

2. TCP 연결로 중계가 뜬 것을 확인하고 백그라운드에서 MCP 도구를 부릅니다.

```bash
nc -z 127.0.0.1 "${FAKE_RELAY_PORT:-8006}"
jq -cn --arg site "$site" '{
  jsonrpc:"2.0", id:1, method:"tools/call",
  params:{name:"browse", arguments:{task:"시연 계정 확인",site:$site},
    _meta:{"io.modelcontextprotocol/protocolVersion":"2026-07-28",
           "io.modelcontextprotocol/clientCapabilities":{}}}
}' | curl -fsS "$vault_url/vault/mcp" \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -H 'MCP-Protocol-Version: 2026-07-28' -H 'Mcp-Method: tools/call' \
  -H 'Mcp-Name: browse' -H "X-User-Id: $uid" -H "X-Internal-Token: $INTERNAL_TOKEN" --data-binary @- |
  jq -er '.result | select(.isError == false) | .content[0].text' &
browse_pid=$!
```

3. 중계 화면에 `$uid`의 사용자 아이디와 해당 항목의 자리표시자가 찍힌 것을 본 뒤, 30초 지연이 끝나기 전에 다음 명령을 실행합니다. resolve 상태는 차례로 `200`, `403`, `403`입니다. `wait`에서는 중계의 시연 결과를 확인합니다.

```bash
resolve_request() {
  jq -cn --arg origin "$1" --arg ref "{{vault:${item_id}.password}}" \
    '{origin:$origin,placeholders:[$ref]}' |
    curl -sS "$vault_url/vault/v1/resolve" \
      -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
      --data-binary @- "${@:2}"
}

resolve_request "$site" -o /dev/null -w '%{http_code}\n'
resolve_request 'https://other.test' -o /dev/null -w '%{http_code}\n'
wait "$browse_pid"
resolve_request "$site" -o /dev/null -w '%{http_code}\n'
```

4. 항목을 지워 `204`를 확인합니다. 마지막 `true`는 같은 자리표시자가 `404 unknown_item`으로 거절되었다는 뜻입니다. 확인이 끝나면 시연용으로 실행한 서버를 각 터미널에서 종료합니다.

```bash
app_request -X DELETE "$vault_url/vault/v1/items/$item_id" -o /dev/null -w '%{http_code}\n'
resolve_request "$site" -w '\n%{http_code}\n' |
  jq -es 'length == 2 and .[1] == 404 and (.[0].detail | startswith("unknown_item:"))'
```

## 환경변수

| 이름 | 용도 | 필요 여부 또는 기본값 |
| --- | --- | --- |
| `DATABASE_URL` | 볼트의 PostgreSQL 연결 주소 | 필수 |
| `VAULT_KEY` | 항목을 암호화하는 32바이트 키의 표준 base64 인코딩 | 필수 |
| `BACKEND_URL` | 사용자 확인에 쓰는 계정 서비스의 기본 주소. `GET /api/me`를 부릅니다 | `http://account` (클러스터 안의 계정 서비스) |
| `APP_TOKEN` | 앱이 `X-App-Token`에 붙이는 팀 고정 문자열 | 선택. 설정하면 `/vault/v1/items`에서 없거나 다를 때 `401 bad_app_token` |
| `COMPUTER_BROWSE_URL` | `/computer/browse`까지 포함한 중계 주소 | 선택. 비어 있으면 `browse`는 `internal` 오류를 반환합니다. 배포에서는 `http://computer/computer/browse` |
| `INTERNAL_TOKEN` | 클러스터 내부 호출용 공유 토큰. `/vault/mcp`는 `X-Internal-Token` 헤더 하나가 이 값과 같을 때만 받고, 중계 호출에도 붙입니다 | 사실상 필수. 비어 있으면 `/vault/mcp`는 모든 요청을 `401 internal_token_required`로 거절합니다. 배포에서는 Secret `account-env`의 `INTERNAL_TOKEN` |
| `FAKE_BACKEND_PORT` | 가짜 백엔드의 루프백 포트 | `8005` |
| `FAKE_RELAY_PORT` | 가짜 중계의 루프백 포트 | `8006` |

## 경로

| 메서드 | 경로 | 호출 주체 | 배포 시 접근 범위 |
| --- | --- | --- | --- |
| GET, PUT | `/vault/v1/items` | 앱 | 공개 |
| PUT | `/vault/v1/profile/{field}` | 앱 | 공개 |
| DELETE | `/vault/v1/items/{id}` | 앱 | 공개 |
| POST | `/vault/v1/resolve` | 워크스페이스 브라우저 에이전트 | 공개 |
| POST | `/vault/mcp` | 하네스 | 클러스터 내부 |
| GET | `/vault/health` | 상태 검사 | 클러스터 내부 |
| GET | `/api/me` | 볼트가 계정 서비스에 사용자 확인을 요청 | 클러스터 내부 (`http://account`) |
| POST | `/computer/browse` | 볼트가 중계에 작업을 요청. main에 아직 없어 로컬에서는 가짜 중계 | 클러스터 내부 |

가입 중 입력한 `nationality`, `name`, `age`, `phone`, `occupation`은 같은 사용자 인증으로 `PUT /vault/v1/profile/{field}`에 문자열 `value`를 보내 저장합니다. 나이는 0~130 사이의 정수 문자열입니다. 성공하면 `204`를 반환합니다. 사용자별로 각 필드를 한 항목으로 암호화해 보관합니다. 항목 목록에는 이름과 종류를 표시하고 값은 가립니다.

## 배포

`vault/`를 빌드 컨텍스트로 이미지를 만듭니다. 컨테이너는 UID 10001로 돌고 `8000`에서 받습니다. `deploy/deployment.yaml`은 `account/deploy/deployment.yaml`과 같은 틀이며 `image: VAULT_IMAGE`를 배포 워크플로가 digest로 바꿔 `k8s/vault-deployment.yaml`에 씁니다. Service 이름은 `vault`, 포트 `80`입니다.

| 리소스 | 설정 |
| --- | --- |
| StatefulSet·Service `vault-postgres` | `k8s/vault-postgres.yaml`. 볼트 전용 `postgres:17-alpine`을 UID 70으로 돌리고 데이터는 PVC `data-vault-postgres-0`(`hack-gp3`, 5Gi)에 둡니다. 사용자와 DB 이름은 `vault`입니다 |
| Secret `vault-pg` | `POSTGRES_PASSWORD`. 없으면 `vault-postgres`가 시작하지 않습니다 |
| Secret `vault-db` | 볼트 전용 PostgreSQL 주소를 `DATABASE_URL`에 넣습니다. 값은 `postgresql://vault:<vault-pg 비밀번호>@vault-postgres:5432/vault?sslmode=disable` 꼴입니다. 볼트가 시작할 때 `vault` 스키마와 표를 만듭니다 |
| Secret `vault-env` | `VAULT_KEY`. 앱에 팀 토큰을 쓰기로 하면 `APP_TOKEN`도 넣습니다 |
| Secret `account-env` | 키 `INTERNAL_TOKEN`을 `INTERNAL_TOKEN`으로 읽습니다. 키가 없으면 파드가 시작하지 않습니다 |

공개 Ingress에는 `/vault/v1`만 잇습니다. `/vault/mcp`와 `/vault/health`는 클러스터 안에서만 부릅니다. 하네스는 `VAULT_MCP_URL=http://vault/vault/mcp`로 붙이고 `X-Internal-Token`을 보냅니다. `COMPUTER_BROWSE_URL`은 매니페스트에 `http://computer/computer/browse`로 들어 있습니다.

### 대화에서 저장하는 프로필

사용자가 채팅에서 자신의 정보를 직접 알려 주면 하네스는 `vault_save_profile(field, value)`로 저장합니다. 사용자가 기존 정보를 정정하면 `vault_update_profile(field, value)`로 수정합니다. 나이·이름·별명·직업·전화번호·소득을 지원합니다. 같은 값을 다시 보내면 같은 항목을 반환합니다. 저장 도구로 다른 값을 덮어쓰려 하면 `already_exists`, 수정할 항목이 없으면 `not_found`입니다.

각 항목은 인증된 사용자의 볼트에 암호화됩니다. 기존 앱 목록에는 항목 이름과 종류가 표시되고 값은 가려집니다. 에이전트는 도구가 성공한 뒤에만 저장이나 수정을 알립니다.
