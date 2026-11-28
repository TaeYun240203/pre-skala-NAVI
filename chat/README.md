# chat — 채팅 서버

iPhone 앱과 하네스(NAVI) 사이의 채팅 메시지를 저장하고 실시간으로 전달하는 서버입니다. 앱은 HTTP와 웹소켓으로 연결합니다. 하네스는 MCP의 `send_chat`·`read_chat`으로 메시지를 주고받고 `set_navi_state`로 채팅 상단 나비의 상태를 바꿉니다. 유저가 글을 보내면 서버가 하네스에 트리거를 보냅니다.

## 로컬에서 띄우기

모든 명령은 이 폴더(`chat/`)에서 돌립니다.

1. 로컬 DB를 띄웁니다. 개발 기기의 PostgreSQL이 5432번을 쓰고 있어서 **호스트 포트는 5433번**입니다.

   ```sh
   docker compose up -d
   ```

2. 의존성을 깝니다.

   ```sh
   uv sync
   ```

3. 서버를 띄웁니다. 폰에서 붙으려면 호스트를 `0.0.0.0`으로 둡니다. 로컬에는 하네스와 계정 서비스가 없으므로 두 주소를 빈 값으로 꺼 둡니다(아래 환경변수 표).

   ```sh
   HARNESS_TRIGGER_URL= BACKEND_URL= INTERNAL_TOKEN=local \
     DATABASE_URL=postgresql://postgres:postgres@localhost:5433/postgres \
     uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
   ```

4. 상태를 확인합니다: `curl localhost:8000/chat/health` → `{"status":"ok"}`

DB를 볼륨까지 지우려면 `docker compose down -v`를 씁니다.

## 시험과 린트

버튼 응답의 `reply_to`는 같은 유저의 agent 메시지를 가리키고, `text`는 그 메시지의 버튼 중 하나여야 합니다.
그 메시지에 이미 유저 응답이 있으면 `409 button_dead`입니다. 새 agent 메시지나 선제 알림이 도착해도
이전의 미응답 버튼은 유효합니다. 앱도 미응답 제안 각각의 버튼과 원래 메시지 ID를 유지합니다.

agent 메시지에는 선택 값 `panel`(`stock`, `monitor`, `location`)이 붙을 수 있습니다. `send_chat`의 같은 이름 인자로 넣으며, 앱은 스트림으로 받은 새 메시지에 이 값이 있으면 그 패널을 엽니다. 다른 값은 `bad_argument`입니다. 기존 표에는 시작할 때 `panel` 열을 더합니다.

```sh
uv run pytest        # 시험 70개. 시작할 때 chat.messages를 비우니 공유 서버를 쓰는 중에는 돌리지 않습니다
uv run ruff check
```

## 채팅 지우기

`POST /chat/v1/clear`는 부른 유저의 채팅 글만 지웁니다. 앱 입력창에 `/clear`를 치고 확인하면 불립니다. 기억, 알람, AOM 기록은 남깁니다. 지운 자리 다음 id에 `kind`가 `clear`인 표시 글 하나를 남기고, 앱은 이 글을 받으면 그 앞의 글을 화면에서 버립니다. 응답은 `{"deleted": 지운 수, "message": 표시 글 또는 null}`입니다.

## 리허설용 초기화 입구

`POST /chat/v1/reset`은 부른 유저 자신의 기록을 지웁니다. 같은 계정으로 시연 대본을 되풀이해 연습하려고 둔 것입니다.

| 항목 | 내용 |
| --- | --- |
| 인증 | 다른 `/chat/v1/*`와 같습니다. 자기 토큰으로 자기 것만 지웁니다 |
| 본문 | `{"confirm": "<자기 user_id>"}`. 다르거나 없으면 422를 주고 아무것도 지우지 않습니다 |
| 지우는 것 | `chat.messages`와, 같은 DB에 있는 `harness`(기억, 알람, 트리거, 실행 기록)와 `aom`(세션, 위치, 전사, 사건)의 그 유저 줄 |
| 지우지 않는 것 | 계정과 로그인, 구글·Slack 연동, 볼트, 워크스페이스 자리, 구글 캘린더에 이미 만든 일정 |
| 응답 | `{"deleted": {"표": 지운 줄 수}, "message": 표시 글 또는 null}` |

- 지운 뒤 id가 1부터 다시 나오면 앱이 새 글을 놓칩니다. 그래서 지운 자리 다음 id에 "여기서부터 새 대화입니다" 글 하나를 남깁니다. 앱이 화면에 들고 있던 옛 글은 앱을 다시 띄워야 사라집니다.
- 하네스가 그 유저의 턴을 돌리는 중이거나 AOM 세션이 열려 있을 때 부르면, 메모리에 있던 것이 다시 적힐 수 있습니다. 조용할 때 부르고, 폰은 앱을 껐다 켭니다.

## 하네스 없이 혼자 돌려 보기

배포에서는 트리거가 진짜 하네스(`http://harness/harness/v1/triggers`)로 갑니다. 로컬에서만 가짜 하네스를 8001번에 띄우고 서버가 그쪽으로 트리거를 보내게 합니다. `tools/`의 가짜 하네스와 `say.py`는 시험 도구이고 이미지에 들어가지 않습니다.

```sh
uv run python tools/fake_harness.py
HARNESS_TRIGGER_URL=http://localhost:8001/harness/v1/triggers BACKEND_URL= INTERNAL_TOKEN=local \
  DATABASE_URL=postgresql://postgres:postgres@localhost:5433/postgres \
  uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

앱이나 curl로 글을 보내면 가짜 하네스 화면에 유저 아이디와 트리거 본문이 한 줄씩 찍힙니다.

## `tools/say.py` — NAVI 대신 말하기

하네스가 없을 때 앱 화면과 알림을 확인하거나 시연을 연습하는 데 씁니다.

```sh
uv run python tools/say.py [서버 주소] <유저 아이디> <글> [--buttons 글1 글2 ...] [--kind reply|proactive] [--notify alert|silent]
INTERNAL_TOKEN=local uv run python tools/say.py u_1 "내일 아침 알람을 끌까요?" --buttons 꺼줘 "그대로 둬" --kind proactive
```

- 서버 주소를 빼면 `http://localhost:8000`을 씁니다.
- 서버를 띄울 때와 같은 `INTERNAL_TOKEN`을 주면 `X-Internal-Token`으로 붙입니다. 빼면 서버가 `401`로 거절합니다.
- **옵션은 반드시 글 뒤에** 씁니다. `--buttons`를 글보다 앞에 두면 뒤따르는 인자까지 버튼으로 읽혀 실패합니다.
- 성공하면 메시지 번호와 시각을 한 줄로 찍습니다. 도구 오류면 그 글을 찍고 종료 코드 1로 끝납니다.

## 환경변수

| 이름 | 쓰임 | 없을 때 | 빈 값일 때 |
| --- | --- | --- | --- |
| `DATABASE_URL` | PostgreSQL 접속 문자열(비밀값) | 서버가 뜨지 않습니다 | 서버가 뜨지 않습니다 |
| `HARNESS_TRIGGER_URL` | 하네스 트리거 주소 전체 | `http://harness/harness/v1/triggers` | 트리거를 보내지 않고 로그만 남깁니다 |
| `BACKEND_URL` | 계정 서비스 주소. 앱의 `Authorization: Bearer {access_token}`을 `GET {BACKEND_URL}/api/me`로 확인해 유저를 정합니다. 이때 앱이 보낸 `X-User-Id`는 읽지 않습니다 | `http://account` | `access_token`을 확인하지 않고 `X-User-Id`(`u_1` 꼴)를 믿습니다. 로컬과 가짜 상대용입니다 |
| `APP_TOKEN` | 앱과 같이 쓰는 고정 문자열(비밀값, ASCII만) | `X-App-Token`을 확인하지 않고, 시작할 때 경고를 남깁니다 | 같음 |
| `INTERNAL_TOKEN` | 클러스터 안 서비스끼리 쓰는 고정 문자열(비밀값). `/chat/mcp`는 이 값과 똑같은 `X-Internal-Token` 헤더가 꼭 하나 있어야 받고, 하네스 트리거에도 이 헤더를 붙입니다. 클러스터에서는 Secret `account-env`의 `INTERNAL_TOKEN`을 씁니다 | `/chat/mcp`가 모든 요청을 `401`로 거절하고, 트리거에 헤더를 붙이지 않습니다 | 같음 |

- 유저 아이디는 하네스와 같은 `u_<번호>` 꼴만 받습니다. 다른 꼴이면 앱 API는 `400`, MCP는 `missing_user`입니다. 하네스가 그런 아이디의 트리거를 `400`으로 거절하기 때문입니다.
- 계정 서비스가 `401`이면 `401`, 닿지 않거나 다른 답이면 `503`입니다. 웹소켓은 각각 1008, 1011로 닫습니다.

## 배포 담당께

| 항목 | 값 |
| --- | --- |
| 이미지를 만드는 폴더 | `chat/` |
| 이미지 대상 | linux/amd64 |
| 듣는 포트 | 8000 |
| 상태 확인 | GET `/chat/health` |
| 공개할 경로 | `/chat/v1/*` |
| 클러스터 안에서만 쓸 경로 | `/chat/mcp`, `/chat/health` |
| 환경변수 | `DATABASE_URL`, `HARNESS_TRIGGER_URL`, `BACKEND_URL`, `APP_TOKEN`, `INTERNAL_TOKEN` (매니페스트 원본은 `deploy/deployment.yaml`, 이미지 자리는 `CHAT_IMAGE`) |
| 쓰는 스키마 | `chat` (없으면 서버가 만들고, 미리 만들어 두면 그대로 씁니다) |
| 읽는 다른 스키마 | 없음 |
| 웹소켓 | `/chat/v1/stream`. 서버가 20초마다 ping을 보냅니다 |
| 나비 상태 | `GET /chat/v1/navi-state`는 현재 유저의 `state`와 `revision`을 반환합니다. 웹소켓 연결 시 `ready.navi_state`, 변경 시 `type=navi_state` 프레임으로 같은 값을 보냅니다. |
| Pod 수 | 1 고정. 연결 목록이 메모리에 있어 늘리면 메시지가 일부 연결에만 갑니다 |
| 원본까지 넘겨야 하는 헤더 | `Authorization`, `X-App-Token`, `Sec-WebSocket-Key`, `Sec-WebSocket-Version`. `BACKEND_URL`을 끈 로컬에서만 `X-User-Id`도 |
| 밖에서 부르는 쪽 | iPhone 앱, macOS 앱 |
| 안에서 부르는 쪽 | 하네스(`http://chat/chat/mcp`). 이 서버는 하네스의 트리거 입구와 계정 서비스의 `GET /api/me`만 부릅니다 |
| 푸시 | 애플 푸시를 쓰지 않습니다. 앱이 웹소켓으로 받아 알림을 직접 띄웁니다. 서버는 클러스터 밖으로 나가는 호출이 없습니다 |

`/chat/mcp`는 `X-Amz-Cf-Id` 헤더가 붙은 요청에 `404`, POST가 아닌 요청에 `405`로 답해 스스로를 막습니다.

로컬에서 이미지를 확인하는 법:

```sh
docker build --platform linux/amd64 -t chat:local .
docker run -d --rm --name chat-local --platform linux/amd64 -p 8000:8000 \
  -e DATABASE_URL=postgresql://postgres:postgres@host.docker.internal:5433/postgres chat:local
curl localhost:8000/chat/health
```

## 사람이 빼라고 해서 뺀 것

없습니다.
