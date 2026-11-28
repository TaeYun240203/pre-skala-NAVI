# Pre-SKALA 계정 백엔드

팀 앱이 호출하는 계정 API와 하네스가 호출하는 MCP 도구를 한 서버에서 제공합니다. 소스는 `service/` 아래에 있습니다.

## 실행

프로젝트 최상위 폴더에서 다음 명령으로 API 서버를 시작합니다.

```bash
cd account
../.venv/bin/uvicorn service.main:app --host 127.0.0.1 --port 8001
```

다른 터미널에서 `curl -fsS http://127.0.0.1:8001/api/health`를 실행하면 `{"status":"ok"}`가 반환됩니다. 로컬 데이터는 `account/data/accounts.db`에 저장합니다. 개발 환경을 설치하려면 프로젝트 최상위에서 `uv venv --python 3.12 .venv`와 `uv pip install -r account/requirements-dev.txt`를 실행합니다.

## Google OAuth 설정

1. 사용할 Google 계정으로 Google Cloud Console에 로그인해 프로젝트를 만듭니다. Google Auth Platform에서 앱 이름, 대상 사용자, 연락처를 설정합니다. 외부 앱을 테스트하는 동안은 사용할 계정을 테스트 사용자로 등록합니다.
2. 같은 프로젝트에서 iOS OAuth 클라이언트와 서버용 웹 애플리케이션 OAuth 클라이언트를 만듭니다. iOS 클라이언트에는 팀 앱의 실제 Bundle ID를 입력합니다.
3. 이 폴더의 `.env`에 OAuth 클라이언트 정보를 입력합니다. iOS 클라이언트 ID는 `GOOGLE_IOS_CLIENT_ID`, 서버 클라이언트 ID는 `GOOGLE_SERVER_CLIENT_ID`, 서버 클라이언트의 비밀값은 `GOOGLE_CLIENT_SECRET`에 넣습니다. `ENCRYPTION_KEY`는 Google 갱신 토큰을 암호화하는 키입니다. 하네스와 백엔드는 `INTERNAL_TOKEN`으로 내부 호출을 인증합니다.
4. 앱의 Google Sign-In 설정에 같은 iOS 클라이언트 ID와 서버 클라이언트 ID를 지정합니다. 앱이 로그인에서 받은 ID 토큰을 `POST /api/auth/google`에 `{"id_token":"..."}`로 보냅니다. 이후 앱은 응답의 `access_token`을 `Authorization: Bearer <access_token>`에 붙입니다.
5. Gmail·캘린더까지 연결할 때는 같은 프로젝트에서 Gmail API와 Google Calendar API를 켭니다. 캘린더는 `https://www.googleapis.com/auth/calendar.events`, Gmail은 `https://www.googleapis.com/auth/gmail.readonly`와 `https://www.googleapis.com/auth/gmail.compose` 범위에 동의합니다. Google 동의 화면에도 이 범위를 등록합니다. 앱이 사용자 동의 후 받은 `serverAuthCode`를 연동 API의 `code`로 보냅니다. iOS 전용 서버 인증 코드의 기본 `GOOGLE_REDIRECT_URI`는 빈 값입니다. 기존 읽기 전용 연결은 그대로 읽을 수 있고, 쓰기 권한이 없으면 앱의 연동 화면에서 구글 연동을 껐다가 캘린더와 Gmail을 각각 다시 켭니다. 끄면 두 서비스가 함께 해제됩니다.
6. 설정을 저장한 뒤 서버를 재시작합니다. 실기기 로그인 성공 여부는 앱에서 테스트 사용자 계정으로 로그인한 뒤 `GET /api/me`의 이메일로 확인합니다.

[Google iOS 백엔드 인증](https://developers.google.com/identity/sign-in/ios/backend-auth) · [iOS 서버 인증 코드 교환](https://developers.google.com/identity/sign-in/ios/offline-access)

## API

| 요청 | 동작 |
| --- | --- |
| `POST /api/auth/google` | 검증된 Google 계정에 7일 세션 발급 |
| `POST /api/auth/dev` | 개발용 로그인을 켰을 때 이름으로 세션 발급 |
| `GET /api/me` | 사용자 ID, 이름, 이메일, 사진, 플랜, 프로필 조회 |
| `PATCH /api/me` | 보낸 필드만 수정. `age`, `phone`, `income`은 `null`로 삭제 가능 |
| `POST /api/auth/logout` | 요청에 사용한 세션 폐기 |
| `GET /api/integrations` | 현재 계정의 Google·Slack 연결 상태 조회 |
| `POST /api/integrations/google` | `{"service":"gmail","code":"..."}` 또는 `calendar` 연결 |
| `POST /api/integrations/google/disconnect` | Google 권한을 철회하고 저장된 연결을 삭제 |
| `POST /api/integrations/slack/authorize` | Slack 사용자 동의 URL 발급 |
| `GET /api/integrations/slack/callback` | Slack 동의·거절 결과를 앱으로 302 리디렉션 |
| `POST /api/integrations/slack` | `{"code":"...","state":"..."}`으로 Slack 연결 |
| `POST /api/integrations/slack/disconnect` | Slack 토큰을 폐기하고 연결을 해제 |
| `POST /mcp` | 하네스에서 프로필·일정·메일·Slack 공개 채널 읽기, 일정 생성·수정·삭제와 메일 초안 작성·승인 후 발송 |
| `GET /health` | DB 연결 확인. `/api/health`로도 호출 가능 |

Google 설정 전에 API를 시험하려면 `DEV_LOGIN_ENABLED=true`로 서버를 실행한 뒤 `POST /api/auth/dev`에 `{"name":"테스터"}`를 보냅니다. 같은 이름으로 다시 로그인하면 기존 개발 계정을 사용합니다. 두 로그인 API의 응답 모두 이번 로그인에서 계정을 생성했을 때만 `is_new_user`가 `true`입니다.

하네스는 내부 주소 `http://account/mcp`로 요청하며 매번 `X-Internal-Token`과 `X-User-Id`를 넣습니다. 읽기 도구는 `profile_get`, `calendar_list_events`, `gmail_search`, `gmail_read`, `slack_list_channels`, `slack_read_channel`이며, 쓰기 도구는 `calendar_create_event`, `calendar_update_event`, `calendar_delete_event`, `gmail_create_draft`, `gmail_send_draft`입니다. 일정 조회 결과의 `by_skala`는 도구가 만든 일정인지 표시합니다. 도구 실행 오류는 `isError: true`와 `코드: 설명` 형식의 텍스트를 반환합니다.

사용자가 만든 일정을 수정·삭제하거나 초안을 발송하려면 채팅 승인 시각 `approved_at`이 필요합니다. 초안은 이 사용자의 도구로 만들었고 승인 메시지보다 먼저 생성되어야 합니다. 하네스가 `approved_at`과 중복 방지 키 `dedupe_key`를 넣으며 모델에는 노출하지 않습니다. 일정 생성은 키로 정한 Google 이벤트 ID를 사용하고, 초안 작성·발송은 `account.google_writes` 기록을 조회해 재실행을 막습니다. 초안은 키가 없어도 기록합니다. 이미 처리한 요청은 `duplicate: true`를 반환합니다.

쓰기 권한 부족은 연결을 지우지 않고 `reconnect_required`로 알립니다. 이때 앱의 연동 화면에서 구글 연동을 껐다가 캘린더와 Gmail을 각각 다시 켜야 합니다(끄면 두 서비스가 함께 해제됩니다). 승인이 없거나 초안이 승인 이후에 만들어졌으면 `needs_approval`, 다른 사용자의 초안이면 `not_owned`, 수정할 일정이 없으면 `not_found`, 잘못된 날짜·시간이면 `bad_argument`를 반환합니다. 삭제할 일정이 이미 없으면 성공으로 처리합니다. 토큰은 서버에서만 사용하며 도구 결과에 넣지 않습니다.

일정 생성의 이벤트 ID는 `("sk" + lowercase base32hex(sha256("<owner_id>|<dedupe_key>")))`에서 `=`를 제거한 뒤 전체를 32자로 자릅니다. 해시는 UTF-8 문자열의 SHA-256 바이트를 사용합니다. `dedupe_key`가 없으면 Google이 ID를 정합니다.

쓰기 도구의 문자열 길이는 글자 수 기준이며, 인자 범위를 벗어나면 스키마를 유지한 채 `bad_argument` 도구 오류를 반환합니다.

| 인자 | 범위와 형식 |
| --- | --- |
| `title` | 1–200자. 수정에서는 생략 가능 |
| `location`, `description` | 각각 최대 500자, 4000자. 생략 또는 `null` 가능 |
| `start`, `end`, `all_day` | 기본 `all_day=false`: UTC 오프셋을 포함한 ISO 8601. 종일 일정은 `YYYY-MM-DD`, 종료일 제외. 종료는 시작보다 뒤여야 함 |
| `event_id` | `^[A-Za-z0-9_-]{1,1024}$` |
| `dedupe_key` | `^[A-Za-z0-9_.:-]{1,200}$`, 생략 또는 `null` 가능 |
| `to`, `cc` | 각각 1–10개, 0–10개. 각 주소는 3–320자이며 `@` 포함. `cc` 기본값은 빈 목록 |
| `subject`, `body` | 각각 최대 300자(기본 빈 문자열), 1–20000자 |
| `reply_to_message_id` | `^[A-Za-z0-9_-]{1,128}$`, 생략 또는 `null` 가능 |
| `draft_id` | `^[A-Za-z0-9_-]{1,256}$` |
| `approved_at` | UTC 오프셋을 포함한 ISO 날짜·시간, 생략 또는 `null` 가능 |

답장 초안은 원본의 `Message-ID`, `References`, `Subject`, `threadId`를 읽어 MIME `In-Reply-To`와 `References` 헤더 및 Gmail `threadId`를 설정합니다. 제목을 비워 두면 `Re: <원본 제목>`을 사용합니다.

알려진 한계: Gmail에는 멱등성 키가 없습니다. Google의 초안 작성·발송이 성공한 뒤 기록 트랜잭션을 커밋하기 전에 서버가 중단되면, 같은 요청을 재시도할 때 초안이 하나 더 생기거나 발송이 한 번 더 시도될 수 있습니다. 기록이 커밋된 요청의 재실행만 중복 방지가 보장됩니다. 쓰기 토큰 갱신 중 동의 만료도 `reconnect_required`로 안내하며, 만료된 연결 삭제는 기존 갱신 동작을 따릅니다.

## 새 메일 폴러

`MAIL_POLL_SECONDS`는 Gmail 확인 간격(초, 기본 `60`)이며 `0`이면 끕니다. `INTERNAL_TOKEN`이 비어 있어도 경고 한 번을 남기고 시작하지 않습니다. `HARNESS_TRIGGER_URL` 기본값은 `http://harness/harness/v1/triggers`입니다. 서버 수명주기에서 백그라운드 작업 하나를 실행하며 배포는 1 replica를 유지합니다.

Gmail 읽기 권한이 있는 사용자마다 처음에는 현재 `historyId`만 저장하고 기존 메일은 보내지 않습니다. 이후 Gmail history 페이지의 새 메일을 확인해 `INBOX`와 `UNREAD`가 모두 있는 메일만 `mail` 트리거로 보냅니다. `SENT`, `CATEGORY_PROMOTIONS`, `CATEGORY_SOCIAL`, `CATEGORY_FORUMS`, `SPAM`, `TRASH` 라벨과 자기 이메일에서 보낸 메일은 제외합니다. 한 주기에 사용자별 최신 5개만 보내고 나머지는 건너뜁니다. 발신자·제목·미리보기는 각각 320·300·500자로 자르며 수신 시각은 KST로 전달합니다.

하네스 호출에는 `X-User-Id`, `X-Internal-Token`을 붙이고 5초 제한 시간을 적용합니다. 네트워크 오류나 5xx 응답이면 커서를 유지해 다음 주기에 재전송하며, 하네스가 `message_id`로 중복을 막습니다. 다른 4xx는 기록 후 건너뜁니다. Gmail history가 404이면 현재 커서로 초기화하고 그 주기에는 보내지 않습니다. Google 권한 만료·오류는 해당 사용자만 건너뜁니다. 로그에는 사용자 ID와 건수만 남깁니다.

앱 시작 시 `tables.create_all`로 `account.gmail_cursor` 테이블을 생성합니다. `owner`는 `users.id` 외래 키이자 기본 키이고 `history_id`는 필수 text, `updated_at`은 갱신 시각입니다. SQLite 로컬 실행에서는 스키마 접두어를 생략합니다.

## Slack 연동

Slack 앱의 OAuth & Permissions에 사용자 토큰 범위 `channels:read`, `channels:history`를 등록합니다. Redirect URLs와 서버의 `SLACK_REDIRECT_URI`에 같은 주소 `https://hack2026-team14.pre-skala.com/api/integrations/slack/callback`을 설정합니다. 서버에는 `SLACK_CLIENT_ID`, `SLACK_CLIENT_SECRET`, `ENCRYPTION_KEY`도 필요합니다. [Slack OAuth 문서](https://docs.slack.dev/authentication/installing-with-oauth/)

1. 로그인한 앱은 콜백 스킴이 `mrskala`인 `ASWebAuthenticationSession`에서 `POST /api/integrations/slack/authorize`가 반환한 `authorization_url`을 엽니다.
2. 백엔드 콜백은 동의 시 `code`와 `state`를, 거절 시 `error=access_denied`와 Slack이 함께 보낸 `state`를 `mrskala://slack/callback`에 붙여 302로 돌려보냅니다. 거절하면 앱은 연결 실패를 표시합니다.
3. 동의한 경우 앱은 `code`와 `state`를 동의를 시작한 Bearer 세션으로 `POST /api/integrations/slack`에 보냅니다. 서버는 `state`를 확인하고 코드를 토큰으로 교환합니다. `state`는 발급 후 10분 동안 한 번만 사용할 수 있습니다.
4. `GET /api/integrations`의 `slack`에 연결 상태, 워크스페이스 ID와 이름, Slack 사용자 ID가 표시됩니다. 계정당 워크스페이스 하나를 연결할 수 있습니다.

앱은 `slack.status`에 따라 다음 동작을 표시합니다.

| 상태 | 앱 동작 |
| --- | --- |
| `disconnected` | Slack 연결을 시작할 수 있습니다. |
| `connected` | 공개 채널을 조회하거나 연결을 해제할 수 있습니다. |
| `reconnect_required` | 채널 조회나 토큰 갱신에서 권한 만료·철회를 확인했습니다. 다시 동의하거나 연결을 해제할 수 있습니다. |
| `disconnect_pending` | Slack이 토큰 폐기를 확인하지 못했습니다. 앱은 연결 해제를 다시 요청합니다. 서버는 남은 토큰만 폐기하며 이 동안 채널 읽기를 중지합니다. |

`slack.connected`는 `connected`와 `disconnect_pending`에서 참입니다. 해제를 요청하면 해당 계정의 모든 세션에서 기존 동의 링크가 무효화됩니다.

하네스에서 `slack_list_channels`로 공개 채널 목록을 조회하고, `slack_read_channel`에 해당 `channel_id`를 전달해 최근 메시지를 읽습니다. 두 도구 모두 응답에 `next_cursor`가 있으면 다음 호출의 `cursor`로 넘깁니다. [Slack Conversations API](https://docs.slack.dev/apis/web-api/using-the-conversations-api/)

## 배포

`account/`를 빌드 컨텍스트로 사용해 독립 컨테이너를 빌드합니다. Kubernetes Service 이름은 `account`, 포트는 `80`, 대상 포트는 `8000`입니다. 프로브는 `GET /health`를 호출합니다.

클러스터 네임스페이스 `psh-14`에 다음 리소스를 준비합니다.

| 리소스 | 설정 |
| --- | --- |
| Secret `account-db` | 계정 전용 PostgreSQL 로그인 주소를 `DATABASE_URL`에 넣습니다. 이 역할에 `account` 스키마 소유권을 주면 앱이 시작할 때 테이블을 생성합니다. |
| Secret `account-env` | `GOOGLE_CLIENT_SECRET`, `ENCRYPTION_KEY`, `INTERNAL_TOKEN`을 넣습니다. Slack 연동에는 `SLACK_CLIENT_SECRET`도 넣습니다. 하네스와 계정 서비스에는 같은 `INTERNAL_TOKEN`을 사용합니다. |
| ConfigMap `account-config` | `GOOGLE_SERVER_CLIENT_ID`와 iOS 설정에 사용할 `GOOGLE_IOS_CLIENT_ID`를 넣습니다. Slack 연동에는 `SLACK_CLIENT_ID`, `SLACK_REDIRECT_URI`도 넣습니다. |

`account` 변경 PR은 자동 테스트를 실행합니다. `main`에 병합되면 GitHub Actions가 팀 ECR의 `psh-14`에 `account-<commit>` 이미지를 올립니다. 빌드한 이미지 digest를 `k8s/account-deployment.yaml`에 기록하면 Argo CD가 반영합니다.

실기기에서 구글 로그인을 확인할 때까지 시연 배포는 `DEV_LOGIN_ENABLED=true`로 이름 로그인을 엽니다. 구글 로그인을 확인하면 `account/deploy/deployment.yaml`의 값을 `"false"`로 바꿔 다시 배포합니다.

공개 Ingress는 `/api/health`, `/api/auth/google`, `/api/auth/logout`, `/api/auth/dev`, `/api/me`, `/api/integrations`와 그 하위 경로를 계정 서비스로 보냅니다. 개발용 로그인이 꺼져 있으면 유효한 이름으로 `POST /api/auth/dev`를 호출해도 `404`를 반환합니다. `/mcp`는 클러스터 내부 Service에서 제공하며 공개 주소에서는 `404`입니다.

iPhone에서 테스트 계정으로 로그인합니다. `GET /api/me`의 `user_id`를 확인하고 Gmail·캘린더의 읽기·쓰기 권한에 동의합니다. 하네스가 내부 `/mcp`에서 해당 `user_id`의 메일과 일정을 읽고 일정을 만들 수 있는지, 초안은 사용자가 승인한 이후에만 발송되는지 확인합니다.

## 로컬 검증

`account`에서 `../.venv/bin/python -m pytest -q`로 테스트를 실행합니다. 테스트는 임시 DB와 테스트 서명 키를 사용합니다.
