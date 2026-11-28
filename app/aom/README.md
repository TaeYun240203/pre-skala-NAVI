# AOM (Always-On Memory 입력 모듈)

담당: 이수찬 (AOM 설계·구현·평가). 이 폴더와 아래 "AOM 파일"은 담당과 상의한 뒤 고친다.

앱 음성·위치를 웹소켓으로 받아 전사 → 변화 감지 → 개입 판단 → `aom.events` 저장 → 하네스 트리거까지 한다.
스타터 앱(`app/main.py`) 안에 `APIRouter` 하나로 들어가 있다(이미지·Deployment 하나).

## AOM 파일

| 위치 | 내용 |
| --- | --- |
| `app/aom/` | 모듈 코드. `routes.py`(입구·세션), `stt.py`·`vad.py`(Soniox, 무음 감지), `detect.py`(거르개·LLM 한 번 호출·MVP 기준), `trigger.py`(하네스 트리거), `db.py`(`aom` 스키마), `session.py`(바이트 시계) |
| `tests/aom/` | pytest. `DATABASE_URL`이 없으면 DB 테스트는 건너뛴다 |
| `tools/aom/` | 시험 도구: `fake_app.py`(가짜 앱), `fake_harness.py`(가짜 하네스), `eval_format.py`·`eval_call.py`(평가)와 대본 |
| `docs/aom/plan.md` | 단계별 계획·판단 근거·실측 결과 |

AOM이 건드린 공용 파일(이것뿐): `app/main.py`(import 1줄 + `include_router` 1줄), `app/requirements.txt`,
`k8s/deployment.yaml`(`AOM_WS_TOKEN` env), `hackathon/scenarios.yaml`(AOM 2항목), `.gitignore`.

## 입구

| 경로 | 쓰는 쪽 | 비고 |
| --- | --- | --- |
| `WS /aom/v1/stream` | 앱 | `start.token` = `AOM_WS_TOKEN`. 형식은 팀 문서 `AOM 웹소켓 스펙` |
| `POST /aom/v1/inject` | 시험 | 헤더 `X-AOM-Token`. STT를 건너뛰고 전사문을 넣는다. 응답에 `event_id`·`trigger_status` |
| `GET /aom/health` | 배포 확인 | DB 접속 포함 |
| `POST /aom/admin/config` | 담당 | `SONIOX_API_KEY`·`OPENAI_API_KEY`를 `aom.config`에 넣는다 |

## 다른 모듈과 닿는 곳

- **하네스**: 부른 일(`called = true`)마다 `POST {HARNESS_TRIGGER_URL}`(기본 `http://localhost:8080/harness/v1/triggers`), 헤더 `X-User-Id`(`INTERNAL_TOKEN`이 있으면 `X-Internal-Token`도), 본문은 `하네스 계약` 3.4. 5초 대기, 503·무응답이면 1·2·4초 뒤 다시. 결과는 `aom.events.trigger_status`(`sent`·`duplicate`·`failed`)·`trigger_id`. 하네스가 다른 주소에 뜨면 `k8s/deployment.yaml` env에 `HARNESS_TRIGGER_URL`만 넣으면 된다.
- **하네스가 읽는 표**: `aom.events`, `aom.transcripts`, `aom.locations`, `aom.sessions`(스키마는 `db.py` `SCHEMA`). 저장 뒤에 트리거를 보내므로 받자마자 `event_id`로 찾을 수 있다.
- **앱**: 웹소켓으로 `ready`·`transcript`·`state`·`error`를 보낸다.

## 환경변수

`DATABASE_URL`(필수), `AOM_WS_TOKEN`(필수), `HARNESS_TRIGGER_URL`(선택), `INTERNAL_TOKEN`(하네스 트리거 헤더 `X-Internal-Token`, 클러스터에서는 Secret `account-env`), `SONIOX_API_KEY`·`OPENAI_API_KEY`(없으면 `aom.config`에서 읽음).
`NCP_MAPS_KEY_ID`·`NCP_MAPS_KEY`(역지오코딩, 없으면 `aom.config`에서 읽음; 관리자 입구로 설정 가능).

## 시험

사건 category는 `schedule`, `promise`, `person`, `todo`, `interest`, `care`, `other`다.
`interest`는 유저가 관심 있는 상장사·주식·금융 정보, `care`는 유저나 돌보는 가족의 현재 진료 필요다.
MVP 개입 대상은 `schedule`·`promise`·`todo`·`interest`·`care`이며 질문은 category와 무관하게 통과한다.
기존 DB도 첫 연결 때 `events_category_check`를 갱신한다. 별도 migration 파일은 없다.

```
DATABASE_URL=postgresql://postgres:pg@localhost:55432/postgres pytest
python tools/aom/fake_harness.py --port 9000        # 가짜 하네스
python tools/aom/eval_call.py tools/aom/scenes_call.json --split dev --url http://localhost:8080
```

알려진 문제와 남은 일은 `docs/aom/plan.md` 6단계 절 끝.

### 관심 종목·가족 진료 평가 (캠퍼스)

서버의 AOM 모델 키가 설정되어 있어야 한다. 클라이언트에는 `AOM_WS_TOKEN`을 환경변수로 넣는다.
새 대본은 dev/test 각각 interest 양성 6개·care 양성 6개·종류별 음성 3개다(전체 36개).

```sh
uv run --with httpx python tools/aom/eval_call.py tools/aom/scenes_interest_care.json --split dev --repeat 3 --min-recall 0.9 --max-false-call 0.1 --url https://hack2026-team14.pre-skala.com --out interest-care-dev.json
uv run --with httpx python tools/aom/eval_call.py tools/aom/scenes_interest_care.json --split test --repeat 3 --min-recall 0.9 --max-false-call 0.1 --url https://hack2026-team14.pre-skala.com --out interest-care-test.json
```

category가 있는 정답은 category까지 맞아야 TP다. 장면별 hit rate는 양성이면 모든 정답을 찾은 회차,
음성이면 호출이 없던 회차의 비율이다. 오호출률은 음성 장면 회차 중 한 번이라도 부른 회차의 비율이다.
기존 지표와 함께 마지막에 문턱 기준 PASS/FAIL을 출력하고 실패 시 종료 코드 1을 돌려준다.

### 배포판 실제 모델 왕복 확인

`tools/live_check.py`는 health의 `llm` 설정만 믿지 않는다. 채팅 WS의 `ready`를 먼저 받은 뒤
고유 확인번호를 묻는 전사문을 주입하고, 그 번호가 든 새 agent 메시지를 최대 90초 안에 받아야 PASS다.
토큰이나 메시지 본문은 출력하지 않는다. 환경변수가 없으면 SKIP, 통신·인증·응답 실패는 FAIL이다.

전용 시험 계정의 로그인 access_token을 `CHAT_ACCESS_TOKEN`, 같은 계정의 `u_<번호>`를
`LIVE_CHECK_USER_ID`, AOM 시험 토큰을 `AOM_WS_TOKEN`에 넣는다. chat에 `APP_TOKEN`을 설정했다면
같은 값도 환경변수에 넣는다. 웹소켓은 `Authorization: Bearer ...`와 선택적 `X-App-Token`으로 인증한다.
`X-User-Id`만 보내는 방식은 계정 backend를 끈 로컬의 `--local-auth`에서만 쓴다.

```sh
uv run tools/live_check.py --base https://hack2026-team14.pre-skala.com --timeout 90
```

캠퍼스 밖에서는 접근이 막힌다. `/harness/health`가 공개 인그레스에서 열리지 않은 배포라면
세 서비스 경로가 모두 닿는 시험용 base URL을 쓴다. health 200이 아니면 검사는 우회하지 않고 FAIL이다.
