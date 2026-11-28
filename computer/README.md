# 컴퓨터 중계와 실행기

중계는 하네스 요청을 사용자별 실행기에 전달합니다. 워크스페이스 화면과 터미널은 앱에서 열람할 수 있습니다. Mac에서 실행하는 요청은 데스크톱 앱에서 건별로 승인합니다.

## 개발용 중계

Python 3.14, uv 0.12.5 이상, Docker가 필요합니다. 아래 명령은 `computer/`에서 실행합니다. 백엔드는 이 저장소의 `account/` 계정 서비스입니다. 로컬에서는 `account/`에서 `DEV_LOGIN_ENABLED=true`로 8002번에 띄웁니다. `BACKEND_URL`을 비우면 클러스터 안의 `http://account`를 씁니다.

```bash
uv sync
uv run pytest
uv run ruff check

BACKEND_URL=http://localhost:8002 uv run uvicorn app.main:app --host 0.0.0.0 --port 8020 --workers 1
```

```bash
curl -fsS http://localhost:8020/computer/health
uv run python tools/call.py tool computer_status '{}'
```

`APP_TOKEN`을 설정하면 `/workspace/v1/tickets`에서 같은 값의 `X-App-Token`을 확인합니다. 내부 경로인 `/computer/mcp`와 `/computer/browse`는 계정 서비스와 같은 방식으로 `INTERNAL_TOKEN`과 같은 값의 `X-Internal-Token`을 요구합니다. `INTERNAL_TOKEN`을 비우면 중계는 시작되지만 내부 경로는 모두 401로 거절합니다. 개발 CLI는 `INTERNAL_TOKEN`이 있으면 같은 헤더를 붙입니다.

`WORKSPACE_PROVISION_TOKEN`을 설정하면 중계가 워크스페이스 관리자(`WORKSPACE_SUPERVISOR_URL`, 기본값 `http://workspace:8100`)의 `POST /seats`로 유저 자리를 만듭니다. 앱은 `POST /workspace/v1/seat`로 자리를 청하고(워크스페이스가 이미 붙어 있으면 중계는 관리자를 부르지 않고 200 `connected`를 돌려주며, 앱은 이를 `created`/`replaced`와 같은 성공으로 봅니다), 표 요청 때 워크스페이스가 붙어 있지 않으면 중계가 그 요청의 로그인 토큰으로 자리를 만든 뒤 `WORKSPACE_START_WAIT_S`(기본 20초)까지 연결을 기다립니다. 시간 안에 붙지 않으면 `503 workspace_starting`, 자리가 다 찼으면 `503 workspace_full`, 관리자에 닿지 못하면 `503 workspace_unavailable`입니다. 중계는 유저마다 마지막 로그인 토큰을 메모리에만 두고, `/computer/browse`와 `computer_*`의 `workspace` 호출이 연결을 찾지 못하면 그 토큰으로 자리를 다시 만들어 기다립니다. 토큰은 로그에 남기지 않습니다. `WORKSPACE_PROVISION_TOKEN`을 비우면 자리를 만들지 않고 표 요청은 지금처럼 404입니다.

컨테이너로 확인할 때는 호스트 중계를 먼저 종료하고 8020번을 사용합니다.

```bash
docker build --platform linux/amd64 -t computer:local .
docker run -d --rm --name computer-local --platform linux/amd64 -p 8020:8000 \
  -e BACKEND_URL=http://host.docker.internal:8002 -e APP_TOKEN computer:local
```

## 실행기와 워크스페이스

개발용 토큰은 계정 서비스의 `POST /api/auth/dev`에 이름을 보내 받은 응답에서 꺼냅니다. 예시는 토큰을 출력하지 않고 환경변수에 담습니다.

```bash
export ACCESS_TOKEN="$(curl -fsS -H 'Content-Type: application/json' \
  -d '{"name":"개발 확인"}' http://localhost:8002/api/auth/dev |
  uv run python -c 'import json, sys; print(json.load(sys.stdin)["access_token"])')"
```

Mac의 실행기는 데스크톱 앱이나 가짜 데스크톱에서 띄웁니다. 앱은 `SERVER_URL`과 `ACCESS_TOKEN`을 실행기에 전달합니다. 가짜 데스크톱은 `--server`를 생략하면 `http://localhost:8020`에 연결하고 토큰은 `ACCESS_TOKEN`에서 읽습니다.

```bash
uv run python tools/fake_desktop.py executor/executor.py --mode allow
uv run python tools/call.py tool computer_shell '{"target":"local","command":"printf 안녕하세요"}'
```

가짜 데스크톱의 `allow`는 승인, `deny`는 거절, `ignore`는 응답 대기, `close`는 첫 승인 요청에서 통로를 닫는 동작을 재현합니다. 화면 기록과 손쉬운 사용 권한은 Mac에서 실행기를 띄우는 터미널이나 앱에 사용자가 부여합니다.

워크스페이스 이미지는 이 Mac의 기본 아키텍처로 빌드합니다. Dockerfile이 `COPY --chmod`를 쓰므로 BuildKit(buildx)이 필요합니다. 컨테이너 하나에서 자리 관리자(`workspace/supervisor.py`)가 8100번으로 요청을 받고 로그인한 유저마다 자리를 만듭니다.

```bash
docker build -f workspace/Dockerfile -t skala-workspace:local .
docker run -d --name skala-workspace --shm-size 1g --stop-timeout 15 -v skala-seats:/home/seats \
  -p 127.0.0.1:8100:8100 -e SERVER_URL=http://host.docker.internal:8020 \
  -e WORKSPACE_PROVISION_TOKEN skala-workspace:local
curl -fsS http://127.0.0.1:8100/healthz
curl -fsS -H "X-Provision-Token: $WORKSPACE_PROVISION_TOKEN" -H 'Content-Type: application/json' \
  -d "{\"user_id\":\"u_1\",\"access_token\":\"$ACCESS_TOKEN\"}" http://127.0.0.1:8100/seats
```

| 요청 | 동작 |
| --- | --- |
| `GET /healthz` | 토큰 없이 200 `{"seats":<개수>}` |
| `POST /seats` | `{"user_id":"u_<n>","access_token":"..."}`. 처음이면 201 `created`, 이미 자리가 있으면 실행기만 새 토큰으로 바꿔 200 `replaced`, 자리가 다 차면 503 `workspace_full`, 시작 실패는 500 `seat_start_failed`, 잘못된 본문은 400 |
| `GET /seats` | `{"seats":[{"seat","user_id","running"}]}` |
| `DELETE /seats/<user_id>` | 자리를 내리고 비웁니다. 없으면 404 `seat_not_found` |

`/healthz` 외의 경로는 `WORKSPACE_PROVISION_TOKEN`과 같은 `X-Provision-Token` 헤더 하나를 요구합니다. 값을 비우면 모두 401입니다. 자리 수는 `WORKSPACE_MAX_SEATS`(기본 5, 1~20)입니다. `SERVER_URL`이 없으면 관리자는 코드 2로 끝납니다. `VAULT_URL`, `OPENAI_API_KEY`, `BROWSE_MODEL`은 설정된 경우에만 실행기로 넘깁니다.

자리 n의 구성은 다음과 같습니다.

| 항목 | 값 |
| --- | --- |
| 셸 계정 | `seat<n>`(uid·gid 2000+n), 홈 `/home/seats/<user_id>`(0700). 둘러보기용 `browse<n>`(uid 3000+n, 그룹 `seat<n>`) |
| 화면 | `xdisplay` 계정의 `Xvfb :<n> -auth /run/seats/<n>/Xauthority -nolisten tcp`(`-ac` 없음), `openbox`, `x11vnc -rfbport 0 -rfbportv6 -1 -noipv6 -unixsock /run/seats/<n>/vnc/vnc.sock`(TCP 없음, 앱의 사용자별 화면 티켓으로 접속). `-rfbport 0`만 주면 libvncserver가 IPv6 5900번을 모든 주소에 엽니다 |
| 쿠키 | `/run/seats/<n>/Xauthority`, `xdisplay:seat<n>` 0640. 쿠키 값은 표준 입력으로 `xauth`에 넘겨 프로세스 인자에 남기지 않습니다 |
| 임시 폴더와 VNC | `/run/seats/<n>/tmp`(`seat<n>` 0700), `/run/seats/<n>/vnc`(`xdisplay` 0700, root 실행기만 접근) |
| 실행기 | root로 `executor.py`를 띄우고 `SERVER_URL`, `ACCESS_TOKEN`, `EXECUTOR_TARGET`, `DISPLAY`, `SEAT_USER`, `SEAT_BROWSE_USER`, `SEAT_HOME`, `SEAT_XAUTHORITY`, `SEAT_TMPDIR`, `VNC_SOCKET`, `HOME`, `PATH`, `LANG`와 위의 선택 값만 줍니다 |

실행기나 화면 프로세스 하나가 끝나면 그 자리의 프로세스를 모두 내리고 자리를 비웁니다. 자리를 비울 때 `seat<n>`과 `browse<n>`의 남은 프로세스를 끝내고 홈의 최상위 폴더를 root 0700으로 돌려 다음 사용자가 읽지 못하게 합니다. `/tmp`, `/var/tmp`, `/dev/shm`에 두 계정이 남긴 파일도 지웁니다. 자리를 내리는 중에 같은 유저의 요청이 오면 정리가 끝난 뒤 새 자리를 만들어 201 `created`로 답합니다. 유저마다 자리 잠금을 따로 두어 한 유저의 화면 준비나 종료 대기가 다른 유저의 요청을 막지 않습니다. 같은 유저를 다시 요청하면 기존 실행기를 SIGTERM으로 끝내고 최대 9초(7초 뒤 SIGKILL) 기다린 뒤 새 실행기를 띄웁니다. 중계가 같은 유저의 두 번째 연결을 거절하기 때문입니다. 실행기는 가상 화면과 VNC 소켓이 준비된 뒤에 띄웁니다. 각각 10초 안에 준비되지 않으면 500으로 실패합니다. SIGTERM을 받으면 모든 자리를 함께 내리고 10초 안에 끝납니다. 로그에는 자리 번호와 `user_id`만 남깁니다.

`skala-seats`에 유저별 홈과 Chromium 프로필을 보관합니다. 화면은 중계에서 열며 Chromium은 `computer_shell`로 `browser 주소` 명령을 보내 띄웁니다. 워크스페이스의 ASCII 입력은 `xdotool`에 50자 단위로 전달합니다. 비ASCII 문자가 섞이면 UTF-8 텍스트 전체를 클립보드로 붙여 넣고 0.2초 뒤 비웁니다. Mac에서는 Quartz 유니코드 이벤트를 사용합니다.

### 볼트 값을 넣는 브라우저 작업(browse)

워크스페이스 실행기만 `browse`를 받습니다. 인자는 `task`, `site`, `placeholders`(문자열 목록)이고 Mac의 `local` 실행기는 `unsupported`를 돌려줍니다.

1. root 실행기(`executor/browse.py`)가 `site`를 볼트와 같은 규칙으로 origin으로 바꿉니다. 주소에 스킴이 없으면 https를 붙입니다. 자리표시자가 있으면 `{VAULT_URL}/vault/v1/resolve`에 `ACCESS_TOKEN`을 Bearer로 붙여 `{origin, placeholders}`를 보내 값을 받습니다.
2. `{{vault:v_N.field}}`는 비밀 이름 `v_N_field`가 됩니다. task 안의 자리표시자는 browser-use의 `<secret>v_N_field</secret>`로 바꾸며 값은 task에 넣지 않습니다. 값은 `sensitive_data={origin: {이름: 값}}`로만 전달되고 모델은 `type_secret(이름)`으로 입력합니다.
3. 자식(`executor/browse_child.py`)은 `/opt/skala/browse-venv`의 Python으로 `SEAT_BROWSE_USER`(browse<n>) 계정에서 실행합니다. root 실행기는 browser-use를 import하지 않습니다. 자식에게는 `PATH`, `LANG`, `DISPLAY`, `XAUTHORITY`(`SEAT_XAUTHORITY`), `HOME`, `TMPDIR`, `OPENAI_API_KEY`, `BROWSE_MODEL`만 넘깁니다. 사용 통계와 업데이트 확인을 끄는 `ANONYMIZED_TELEMETRY=false`, `BROWSER_USE_NO_UPDATE_CHECK=1`도 함께 넘깁니다. 표준 입력에 `{task, origin, secrets}` 한 줄을 보내고 표준 출력에서 결과 한 줄을 받습니다. 자식의 표준 오류는 버리며 기록하지 않습니다.
4. browse 계정의 집은 `SEAT_TMPDIR`의 상위 폴더(`/run/seats/<n>`) 아래의 `browse`입니다. root가 browse<n> 소유 0700으로 만들고 `TMPDIR`은 그 안의 `tmp`입니다. 자리의 홈과 `SEAT_TMPDIR`은 seat<n> 전용 0700이라 browse 계정이 들어갈 수 없습니다. browser-use는 `$HOME/.config/chromium`처럼 브라우저 기본 프로필 경로를 거부합니다. 그래서 Chromium 프로필은 `<browse 집>/chromium`에 두고 자리 사용자의 브라우저 프로필과 나누지 않습니다.
5. Chromium은 자리의 화면에 창을 띄우며 `/opt/skala/browse-venv/bin/chromium-no-sandbox`(`/usr/bin/chromium --no-sandbox`)로 실행합니다. `allowed_domains`는 origin 하나이고, `use_vision=False`와 `judge=False`로 화면 캡처와 판정 요청을 모델에 보내지 않습니다. 에이전트는 540초 안에 끝내야 합니다. 실행기는 590초에 자식의 프로세스 그룹을 끝내고, root로 실행 중이면 browse 계정의 남은 프로세스(Chromium, browser-use 데몬)를 `pkill -KILL -U`로 정리합니다.
6. 결과는 `{"ok": true, "data": {"result": 글}}`, 실패는 `failed`와 값 없는 메시지입니다. 돌려주기 전에 결과와 메시지에 받은 값이 남아 있으면 `***`로 바꿉니다. 볼트 거절은 HTTP 상태만 전합니다.

실행기는 자리마다 요청을 하나씩 처리합니다. 그래서 browse가 도는 동안(최대 590초) 같은 자리의 `computer_shell`, 화면, 입력 호출은 대기열에서 기다립니다. 의도한 동작입니다.

잔여 위험 R1: browser-use 1.0.8은 Chromium을 `--remote-debugging-port=0`으로 띄우고 `ws://127.0.0.1:<포트>`로 붙습니다. 파이프 연결(`--remote-debugging-pipe`)은 지원하지 않습니다. Pod 안의 모든 프로세스가 같은 루프백을 쓰므로, browse가 도는 동안 다른 자리의 셸이 그 포트를 찾아 CDP로 페이지와 입력 칸을 읽을 수 있습니다. 노출은 browse 한 번의 실행 시간으로 한정됩니다. 실행이 끝나면 browse 계정의 프로세스를 모두 끝내므로 포트도 닫힙니다.

## 개발 CLI

`uv run python tools/call.py`에 아래 하위 명령을 붙입니다. `--server`와 `--user`는 하위 명령 앞뒤에 둘 수 있습니다. 두 번 주면 뒤의 값이 우선합니다. 기본값은 `http://localhost:8020`과 `u_1`입니다.

| 명령 | 사용법 |
| --- | --- |
| `tool` | `tool computer_status '{}'`처럼 도구 이름과 JSON을 줍니다. 화면 결과는 `--out`으로 지정한 경로에 쓰며 기본값은 `screen.png`입니다 |
| `browse` | `browse --task '페이지 제목 확인' --site https://example.com`처럼 호출합니다. `--placeholder`는 반복할 수 있습니다. 워크스페이스 실행기가 볼트와 browser-use로 처리합니다 |
| `ticket` | `ticket --for screen --token "$ACCESS_TOKEN" --app-token "$APP_TOKEN"`으로 일회용 표의 JSON을 받습니다. 검증 중에는 응답을 변수에 받아 표를 화면에 표시하지 않습니다 |
| `screen-probe` | `screen-probe --token "$ACCESS_TOKEN" --app-token "$APP_TOKEN"`으로 RFB 인사를 확인합니다 |
| `terminal` | `terminal --token "$ACCESS_TOKEN" --app-token "$APP_TOKEN"`으로 출력 흐름을 열고 Ctrl-C로 닫습니다 |

앱은 조작 가능한 터미널을 열 때 `terminal_input` 티켓을 받아 `/workspace/v1/terminal?interactive=1&ticket=…`에 연결합니다. `ready.input`이 참인 세션으로만 입력을 전송합니다. 각 연결에서 해당 사용자의 워크스페이스 계정으로 PTY를 열며 Return과 Ctrl+C가 그 셸에 전달됩니다. 구형 실행기에서는 기존 `terminal` 티켓으로 출력만 구독합니다.

중계에 `APP_TOKEN`을 설정하지 않았다면 보기 명령에서 `--app-token`을 생략할 수 있습니다.

## 데스크톱 앱 붙이기

개발 빌드용 `desktop/Local.xcconfig`에 다음 값을 임시로 넣고 앱을 다시 빌드합니다.

| 키 | 값 |
| --- | --- |
| `SKALA_HOST` | `localhost:8020` |
| `BACKEND_HOST`, `HARNESS_HOST` | `localhost:8002` |
| `WORKSPACE_HOST` | `localhost:8020` |
| `CHAT_HOST` | `localhost:8000` |
| `EXECUTOR_PATH` | 이 저장소의 `computer/executor/executor.py` 절대 경로 |

앱의 `APP_TOKEN`과 중계의 설정값을 맞춥니다. uv가 있는 터미널에서 앱 묶음의 실행 파일을 열고 승인 카드, 연결 상태, 워크스페이스의 화면과 터미널을 확인합니다. 붙여 보기를 마치면 `Local.xcconfig`를 이전 설정으로 돌립니다.

## 배포 인계

| 항목 | 설정 |
| --- | --- |
| 빌드 맥락 | `computer/`의 중계 `Dockerfile` |
| 이미지 대상 | `linux/amd64` |
| 포트와 상태 확인 | 8000, `GET /computer/health` |
| 공개 경로 | `/computer/v1/connect`, `/computer/v1/stream`, `/workspace/v1/tickets`, `/workspace/v1/screen`, `/workspace/v1/terminal` |
| 내부 경로 | `/computer/mcp`, `/computer/browse`, `/computer/health` |
| 환경변수 | `BACKEND_URL`(기본값 `http://account`), `APP_TOKEN`, `INTERNAL_TOKEN`(내부 경로에 필수, 비우면 내부 경로를 401로 거절). 배포 틀은 `deploy/deployment.yaml`이며 이미지 자리는 `COMPUTER_IMAGE`입니다 |
| DB 스키마 | 없음 |
| 웹소켓 유지 | 서버에서 20초 간격으로 ping을 보냅니다 |
| 프로세스와 Pod | 워커와 Pod를 각각 하나로 유지합니다. 교체 시 기존 Pod를 내린 뒤 새 Pod를 올립니다 |
| CloudFront | `/computer/*`과 `/workspace/*`에 `Managed-AllViewer`를 적용해 `Authorization`, `X-User-Id`, `X-App-Token`, `Sec-WebSocket-Key`, `Sec-WebSocket-Version`, `Sec-WebSocket-Protocol`, `Sec-WebSocket-Extensions`와 쿼리 `id`, `ticket`을 전달합니다 |
| 호출 방향 | 앱과 실행기는 공개 주소를 사용합니다. 하네스와 개인정보 볼트는 내부 주소를 사용합니다. 중계는 백엔드의 `GET /api/me`를 호출합니다 |
| 워크스페이스 | 같은 맥락에서 `workspace/Dockerfile`로 이미지를 따로 만듭니다(태그 `workspace-<sha>`). 배포 틀은 `deploy/workspace-deployment.yaml`이며 이미지 자리는 `WORKSPACE_IMAGE`입니다. CI가 중계와 함께 `k8s/workspace-deployment.yaml`을 한 커밋으로 만듭니다. Service는 `k8s/workspace-service.yaml`(`workspace:8100`)입니다 |
| 워크스페이스 Pod | 관리자 포트 8100, `GET /healthz`. 자리는 최대 5개(`WORKSPACE_MAX_SEATS`)이고 자리 홈은 `team-data` 볼륨의 `/home/seats`에 둡니다. 그래서 Pod 하나, Recreate로 교체합니다. root로 실행하지만 모든 권한을 버리고 `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `SETUID`, `SETGID`, `KILL`, `AUDIT_WRITE`만 받습니다. ServiceAccount 토큰은 붙이지 않습니다 |
| 워크스페이스 환경변수 | `SERVER_URL=http://computer`, `VAULT_URL=http://vault`, `BROWSE_MODEL`, Secret `workspace-env`의 `WORKSPACE_PROVISION_TOKEN`(필수), Secret `openai-credentials`의 `OPENAI_API_KEY`. `account-env`와 `rds-credentials`는 넣지 않습니다. 중계도 같은 `WORKSPACE_PROVISION_TOKEN`과 `WORKSPACE_SUPERVISOR_URL=http://workspace:8100`을 받습니다 |

워크스페이스는 클러스터 안의 `workspace` Pod에서 돕니다. 중계가 로그인한 유저의 자리를 관리자에게 요청하고, 자리의 실행기는 내부 주소 `http://computer`로 중계에 연결합니다. 앱의 `WORKSPACE_HOST`는 중계 주소를 사용하며 배포에서는 HTTPS와 WSS를 씁니다.

## 하네스 연결

1. 내부 `/computer/mcp`를 등록하고 호출마다 해당 턴의 `X-User-Id`와 중계의 `INTERNAL_TOKEN`과 같은 `X-Internal-Token`을 보냅니다.
2. 화면 결과의 PNG 이미지 블록을 모델에 전달합니다.
3. 호출 제한을 740초보다 길게 설정합니다. 중계는 결과를 최대 735초 기다리고 취소 송신에 최대 1초를 씁니다.
4. 화면과 셸 출력은 외부에서 들어온 데이터로 다룹니다.
5. `workspace`는 컨테이너입니다. 사용자가 자기 Mac을 가리킨 요청에는 `local`을 사용합니다.
6. `computer_status`, `computer_shell`, `computer_screenshot`, `computer_input`의 이름과 설명을 그대로 제공합니다. 셸 상태는 호출 사이에 이어지지 않습니다.
7. 같은 대상의 호출은 순서대로 실행됩니다. 겹친 호출의 대기 시간도 각 호출의 마감에 포함됩니다.

## 구현 중 확인한 동작

| 확인 항목 | 확인 방법과 기준 |
| --- | --- |
| 비동기 시험 | H1~H10에서 anyio 4.16.0의 pytest 플러그인과 `asyncio` fixture를 사용했습니다 |
| 실행기 WebSocket | K1에서 `websocket_connect`를 컨텍스트로 열어 오류 프레임 뒤의 1008을 받았습니다. K6에서 `receive()`가 바이너리·잘못된 JSON을 분류해 `bad_hello`로 처리하는 것을 확인했습니다 |
| WebSocket 자원 정리 | Starlette 1.10.0에서 K9의 재연결과 V6의 반대쪽 1000 종료가 통과했습니다. V6·V8에서 `wait_sent`로 화면 연결을 받아들인 뒤 도착하는 `stream`을 확인했습니다 |
| MCP 인자와 이미지 | T4는 문자열과 불리언 제한 시간을 `bad_argument`로 받았습니다. T8에서는 MCP 2.3.0의 `mime_type`이 `mimeType`으로 전송됐고 이미지, 글, 구조화 결과가 함께 왔습니다 |
| 설치형 중계 | Python 3.14.5 호스트와 3.14.10 기반 amd64 이미지에서 health 200을 받았습니다. amd64에서 실행기가 101로 연결되고 `ready`를 받았습니다 |
| 큰 프레임 | 호스트에 무압축 20,000,000바이트를 보냈을 때 해당 연결만 1009로 닫혔습니다. 새 연결, MCP 상태 조회, health가 이어서 통과했습니다 |
| uv 실행기 | 인증 환경변수를 빼고 `executor/executor.py`를 바로 실행할 때 형제 모듈을 읽고 설정 오류와 코드 2로 끝나는지 확인합니다 |
| 실행기 재연결 | L3에서 `websockets`의 `ConnectionClosed`와 `InvalidHandshake` 경로를 다룹니다. 오류 프레임과 HTTP 403 이후에도 다시 접속합니다 |
| 컨테이너의 유저 | R9에서 셸 호출에 `as_user=skala`가 전달되고, `SEAT_USER`가 있으면 그 계정이 쓰입니다. 셸과 화면 명령에는 `PATH`, `LANG`, `DISPLAY`, `XAUTHORITY`(`SEAT_XAUTHORITY` 우선), `TMPDIR`(`SEAT_TMPDIR` 우선)와 `HOME`, `USER`, `LOGNAME`만 넘어갑니다. 컨테이너에서 `id -un`과 `id -Gn`을 확인하고 실행기의 환경 파일에 접근할 수 없는지 검사합니다 |
| 이미지의 파이썬과 의존성 | Debian 13 이미지 빌드에서 설정값 없이 실행기가 코드 2로 끝나야 합니다. 네트워크를 끈 컨테이너에서도 캐시된 의존성으로 `started`가 나오는지 확인합니다 |
| 컨테이너 종료 | `--init`과 `--stop-timeout 10`을 준 뒤 중지합니다. 실행기에서 `sigterm`, `exit`을 확인하고 컨테이너 종료 코드 143을 확인합니다 |
| X11 실행 계정과 메뉴 | 화면 프로세스 소유자가 `xdisplay`, X 소켓 디렉터리가 root 소유 1777, 화면 캐시가 `xdisplay` 소유 0700인지 확인합니다. 우클릭 시 빈 `label`로 등록한 메뉴가 오류 없이 열려야 합니다 |
| VNC 주소와 화면 크기 | 5900번(`VNC_PORT`로 바꿈, `VNC_SOCKET`이 있으면 그 유닉스 소켓이 우선)이 루프백에서만 열리고 `screen-probe`가 `RFB 003.008`을 받는지 확인합니다. `xdotool getdisplaygeometry`의 출력은 `1280 800`이며 `scrot -o -p`의 PNG가 1280×800인지 봅니다 |
| 입력과 화면 | 앱에서 화면을 탭하거나 클릭해 워크스페이스에 입력이 도착하는지 확인합니다. 실행기가 XTEST로 넣은 클릭과 타이핑도 같은 화면에서 보입니다. ASCII 2,000자는 입력 칸에서 길이와 SHA-256으로 확인합니다. 혼합 한글은 입력 원문과 비교하고 붙여넣기 직후 클립보드가 비는지 봅니다 |
| VNC 연결 유지 | RFB 초기화 후 65초 동안 화면 요청을 멈췄다가 Pong과 1×1 Raw 갱신을 받는지 봅니다. VNC 클립보드 교환은 양쪽에서 막힙니다 |
| Chromium | `skala` 계정으로 `browser https://example.com`을 띄웁니다. 브라우저의 `--no-sandbox` 경고와 프로필 보존을 확인합니다 |
| 가짜 데스크톱 종료 | 가짜 데스크톱에 Ctrl-C를 보낸 뒤 실행기의 `stdin closed`, `exit`과 종료 코드 0을 봅니다 |
| Quartz 이벤트 | 휠의 두 축과 유니코드 이벤트의 UTF-16 코드 단위를 가짜 전송 API에서 확인합니다. 실제 한글 입력은 두 입력기 상태에서 각각 확인합니다 |
| Mac 권한과 비공개 창 선택기 | 실제 앱에서 화면 기록 및 손쉬운 사용 권한과 생성한 PNG의 크기를 확인합니다. macOS가 비공개 창 선택기 확인을 표시하면 사람이 처리합니다 |

### 현장 결과

- 가짜 데스크톱을 사용한 붙여 보기 1은 10개 항목을 모두 확인했습니다. 허용·거절·시간 초과·통로 종료와 중계 재연결을 재현했습니다.
- 워크스페이스 붙여 보기 2는 12개 항목을 모두 확인했습니다. `skala-workspace:local` 이미지는 이 Mac의 ARM64로 빌드하고 `skala-workspace` 컨테이너와 `skala-home` 볼륨으로 실행했습니다. 이때 백엔드는 iPhone 모듈의 8002번 가짜 서버였습니다.
- Mac 붙여 보기 3에서 두 권한, PNG, 두벌식과 ABC 입력, `cmd+a`, 상하좌우 스크롤을 확인했습니다. 주 화면 1512×982포인트를 모델과 PNG에서 1232×800으로 맞췄습니다. 모델 화면 밖의 보조 화면 좌표에는 `bad_argument`가 반환됩니다.
- Mac 입력 전에 대상 앱을 맨 앞에 둡니다. 실행기가 보낸 키로 입력 소스가 바뀌지 않아 확인 중에는 사람이 전환했습니다. 두 입력 소스 모두 Quartz 유니코드 이벤트로 입력했으며 클립보드 대비책은 사용하지 않았습니다. 권한을 부여하지 않은 별도 터미널의 캡처 실패 확인은 남아 있습니다.
- 실제 데스크톱 앱과의 붙여 보기 4는 앱 작업이 끝난 뒤 사람이 진행합니다.
- 실행기가 화면 크기를 못 읽었을 때는 `[executor] screen fallback screen=1280x800`을 남깁니다. 가짜 데스크톱이 자식의 종료를 확인하면 `[fake-desktop] exit code={n}`을 남깁니다.

### 범위에서 뺀 기능

없습니다.
