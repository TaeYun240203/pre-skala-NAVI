# AOM Implementation Plan

> 모듈 소개·담당·다른 모듈과 닿는 곳: [`app/aom/README.md`](../../app/aom/README.md)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 앱 음성·위치를 웹소켓으로 받아 전사·변화 감지·개입 판단 뒤 하네스에 트리거를 보내는 AOM 모듈을 스타터 앱 안에 만든다.

**Architecture:** `app/aom/` 패키지 + `APIRouter` 하나. `app/main.py`에는 import·`include_router`만 더한다. 한 프로세스·한 Deployment(`app`), 세션 상태는 메모리, 저장은 RDS `aom` 스키마(psycopg3 async, 시작 시 `CREATE ... IF NOT EXISTS`).

**Tech Stack:** Python 3.12, FastAPI 0.115 / Starlette 웹소켓, uvicorn, psycopg 3.2 (async), httpx, pytest. 2단계부터 Soniox 실시간 API, onnxruntime + Silero ONNX, OpenAI SDK.

**Spec:** A-8 v1.0 (`pre-skala-hackathon/docs/aom/A8-구현-명세.md`, 읽기만), 현장 결정 `pre-skala-hackathon/docs/intent/AOM-현장-구현-착수.md` (A-8과 다르면 이쪽 우선), 볼트 `AOM 웹소켓 스펙.md`, A-1 스키마.

## Global Constraints

- 코드·문장을 사전 자료에서 복사하지 않는다. 전부 이 저장소에서 새로 쓴다.
- 남의 파일 수정 금지. `app/main.py`는 import 1줄 + `app.include_router(aom_router)` 1줄만. `k8s/deployment.yaml`은 `env:`에 `AOM_WS_TOKEN`만, `hackathon/scenarios.yaml`은 AOM 항목 추가만.
- 새 의존성 금지: asyncpg·torch·마이그레이션 도구·psycopg_pool 안 씀. DB URL은 `DATABASE_URL`.
- 비밀값(`SONIOX_API_KEY`, `OPENAI_API_KEY`) 레포·이미지 금지. `.env`는 `.gitignore`.
- 시각 = `started_at` + 바이트 수 ÷ 32,000초. 서버 시계는 `received_at`·`created_at`에만.
- 웹소켓 오류: `bad_start` 1008, `unauthorized` 1008, `unsupported_audio` 1003, `invalid_message` 1003, `internal` 1011.
- 실제 속도 강제 안 함(최대 4배 입력 허용, Q8).
- Windows 로컬 시험: psycopg async는 ProactorEventLoop 불가 → 테스트에서 `WindowsSelectorEventLoopPolicy`.
- 커밋은 `aom` 브랜치. push·PR은 사용자 확인 뒤(main push = 배포).

## Review Focus

1. 앱이 `stop` 없이 끊김 → `sessions.ended_at`(바이트 기준), `end_reason = error`가 남아야 한다. (Task 3 `test_abrupt_disconnect_marks_error`)
2. 같은 `session_id`로 다시 `start`(앱 재연결 버그) → 프로세스 죽지 않고 `internal` 1011. (Task 3 `test_duplicate_session_id_internal`)
3. `started_at`이 시간대 없음·형식 오류, `session_id`가 UUID 아님 → `bad_start` 1008. (Task 3 `test_start_bad_fields`)
4. `ready` 뒤 JSON 아닌 텍스트·필수 칸 없는 `location` → `invalid_message` 1003, 세션은 `error`로 닫힘. (Task 3 `test_invalid_message_after_ready`)
5. 홀수 길이 바이너리 프레임 → 버리지 않고 바이트 수에 더함(시각 안 틀어짐). (Task 3 `test_odd_frame_counted`)

---

## 1단계 (A-8 8.1 #1): 웹소켓 수신·시계·`sessions`/`locations`·`/aom/health`

정할 것의 기본값(앱 담당과 맞출 때까지): 첫 메시지 5초 없음 → `bad_start` 1008. 텍스트 > 4,096B·바이너리 > 65,536B → 1009, `end_reason = error`. 60초 동안 아무 프레임 없음 → 1001, `end_reason = timeout`. ping 20초·pong 대기는 uvicorn 기본값(`ws_ping_interval=20`, `ws_ping_timeout=20`)에 맡긴다.

### Task 1: 시계 + DB 층 + 시험 DB

**Files:**
- Create: `.gitignore` (`.env`, `__pycache__/`, `.pytest_cache/`, `.venv/`)
- Create: `app/aom/__init__.py` (빈 파일, Task 2에서 router export)
- Create: `app/aom/session.py`
- Create: `app/aom/db.py`
- Create: `tests/aom/conftest.py`
- Test: `tests/aom/test_session.py`, `tests/aom/test_db.py`

**Interfaces:**
- Produces:
  - `aom.session.BYTES_PER_SECOND = 32000`
  - `aom.session.device_time(started_at: datetime, nbytes: int) -> datetime`
  - `aom.db.connect() -> AsyncContextManager[psycopg.AsyncConnection]` — 첫 호출 때 한 번 스키마 생성(`_schema_ready` 플래그). `DATABASE_URL` 읽음, `connect_timeout=5`, autocommit.
  - `aom.db.insert_session(session_id: UUID, user_id: str, device_id: str, started_at: datetime, received_at: datetime) -> None`
  - `aom.db.end_session(session_id: UUID, ended_at: datetime, end_reason: str) -> None`
  - `aom.db.insert_location(user_id: str, session_id: UUID, at: datetime, lat: float, lng: float, accuracy_m: float | None, speed_mps: float | None) -> None`
  - `aom.db.ping() -> None` (`SELECT 1`, 실패 시 예외)
  - fixture `db_url` (tests/aom/conftest.py): `DATABASE_URL` 없으면 skip, 있으면 `aom.sessions`·`aom.locations` TRUNCATE.

스키마 (A-1 2.1·2.3):

```sql
CREATE SCHEMA IF NOT EXISTS aom;
CREATE TABLE IF NOT EXISTS aom.sessions (
  session_id uuid PRIMARY KEY, user_id text NOT NULL, device_id text NOT NULL,
  started_at timestamptz NOT NULL, received_at timestamptz NOT NULL,
  ended_at timestamptz, end_reason text);
CREATE TABLE IF NOT EXISTS aom.locations (
  id bigserial PRIMARY KEY, user_id text NOT NULL,
  session_id uuid NOT NULL REFERENCES aom.sessions,
  at timestamptz NOT NULL, lat double precision NOT NULL, lng double precision NOT NULL,
  accuracy_m double precision, speed_mps double precision);
CREATE INDEX IF NOT EXISTS locations_user_at ON aom.locations (user_id, at);
```

- [ ] **Step 1: 시험 DB 띄우기**
  Run: `docker run -d --name aom-pg -e POSTGRES_PASSWORD=pg -p 55432:5432 postgres:16`
  이후 시험은 `DATABASE_URL=postgresql://postgres:pg@localhost:55432/postgres`.
- [ ] **Step 2: 실패 테스트**
  - `test_device_time`: `device_time(t0, 32000) == t0 + 1s`, `device_time(t0, 80000) == t0 + 2.5s`, `device_time(t0, 3200) == t0 + 0.1s`.
  - `test_session_roundtrip`: `insert_session` → `end_session(ended_at=started_at+2.5s, "stop")` → 행의 `ended_at - started_at == timedelta(seconds=2.5)`, `end_reason == "stop"`.
  - `test_location_insert`: 세션 넣고 `insert_location(..., accuracy_m=None, speed_mps=None)` → 한 행, `lat`/`lng` 같음.
  - `test_ping`: 예외 없음.
- [ ] **Step 3: 실패 확인** — `pytest tests/aom -v` → ImportError.
- [ ] **Step 4: 구현** `session.py`, `db.py` (위 시그니처·스키마).
- [ ] **Step 5: 통과 확인** — `pytest tests/aom -v` PASS, `pytest` 전체 PASS.
- [ ] **Step 6: Commit** `feat(aom): session clock and aom schema (sessions, locations)`

### Task 2: `/aom/health` + main.py 연결

**Files:**
- Create: `app/aom/routes.py` (`router = APIRouter()`)
- Modify: `app/aom/__init__.py` → `from aom.routes import router`
- Modify: `app/main.py` (+ `from aom import router as aom_router`, + `app.include_router(aom_router)`)
- Test: `tests/aom/test_health.py`

**Interfaces:**
- Consumes: `aom.db.ping`
- Produces: `GET /aom/health` → DB 정상 200 `{"status": "ok"}`, 실패 503 `{"status": "db_error"}`.

- [ ] **Step 1: 실패 테스트** `test_health_ok`(db_url fixture, 200·본문), `test_health_db_down`(`DATABASE_URL`을 `postgresql://x:x@localhost:1/x`로 → 503).
- [ ] **Step 2: 실패 확인** → 404.
- [ ] **Step 3: 구현.**
- [ ] **Step 4: 통과 확인** `pytest -v` (스타터 `test_main.py` 포함 전부 PASS).
- [ ] **Step 5: Commit** `feat(aom): /aom/health with DB check`

### Task 3: 웹소켓 `/aom/v1/stream`

**Files:**
- Modify: `app/aom/routes.py`
- Test: `tests/aom/test_stream.py`

**Interfaces:**
- Consumes: `device_time`, `insert_session`, `end_session`, `insert_location`
- Produces: 모듈 상수 `START_TIMEOUT_S = 5`, `IDLE_TIMEOUT_S = 60`, `MAX_TEXT_BYTES = 4096`, `MAX_BINARY_BYTES = 65536` (시험에서 monkeypatch). 세션 바이트 수는 핸들러 지역변수 `nbytes`(2단계에서 필요할 때 객체로 뺀다).

처리 순서 (A-8 2.1): accept → 5초 안 첫 프레임 → 검사 1~4 → `insert_session`(실패 시 `internal` 1011) → `ready` → 루프(바이너리: `nbytes +=`, 홀수·0.02~0.5초 밖은 log만 / `location`: 필수 `at`·`lat`·`lng` 검사 후 저장, 저장 실패는 log만 / `stop`: `end_reason = stop`, 1000 / 그 밖: `invalid_message` 1003) → finally에서 `end_session(device_time(started_at, nbytes), reason)`을 **닫기 전에** 한다(시험이 결정적이게). `token` 비교는 `hmac.compare_digest`, `AOM_WS_TOKEN` 없으면 모두 `unauthorized`. `user_name`은 4단계에서 쓴다(지금은 무시).

시험 공통: `AOM_WS_TOKEN=test-token` monkeypatch, WAV는 stdlib `wave`로 2.5초 무음 16kHz 모노 생성 → 3,200B씩 전송.

- [ ] **Step 1: 실패 테스트** (`WebSocketDisconnect.code`로 닫는 코드 확인)
  - `test_ready_and_clock`: start → `{"type":"ready","session_id":sid}`, location 1개, WAV 2.5초, stop → 1000. DB: `ended_at - started_at == 2.5s`, `end_reason == "stop"`, `received_at` 있음, locations 1행.
  - `test_bad_token` → `error.code == "unauthorized"`, 1008, sessions 0행.
  - `test_bad_audio` (`sample_rate: 48000`) → `unsupported_audio`, 1003.
  - `test_start_missing_field` (`device_id` 없음) / `test_first_not_start` (바이너리 먼저) → `bad_start`, 1008.
  - `test_start_bad_fields` (parametrize: `started_at` 시간대 없음, `"yesterday"`, `session_id: "abc"`) → `bad_start`, 1008.
  - `test_start_timeout` (`START_TIMEOUT_S=0.2`, 아무것도 안 보냄) → `bad_start`, 1008.
  - `test_idle_timeout` (`IDLE_TIMEOUT_S=0.2`, ready 뒤 대기) → 1001, `end_reason == "timeout"`.
  - `test_invalid_message_after_ready` (parametrize: `"not json"`, `{"type":"dance"}`, `{"type":"location","lat":1}`) → `invalid_message`, 1003, `end_reason == "error"`.
  - `test_oversize_binary` (65,537B) → 1009, `end_reason == "error"`.
  - `test_odd_frame_counted` (3,201B + 31,999B 뒤 stop) → `ended_at - started_at == 1.1s`.
  - `test_abrupt_disconnect_marks_error` (1초 분량 보낸 뒤 stop 없이 close) → `end_reason == "error"`, 1초.
  - `test_duplicate_session_id_internal` (같은 sid로 두 번 정상 start) → 두 번째 `internal`, 1011.
  - `test_unknown_start_fields_ignored` (`user_name` 포함) → ready.
- [ ] **Step 2: 실패 확인** `pytest tests/aom/test_stream.py -v` → 연결 거부.
- [ ] **Step 3: 구현** `stream(ws: WebSocket)` in `routes.py`.
- [ ] **Step 4: 통과 확인** `pytest -v` 전부 PASS.
- [ ] **Step 5: Commit** `feat(aom): websocket stream with start checks and byte clock`

### Task 4: 가짜 앱 + 컨테이너 확인 + 배포 준비

**Files:**
- Create: `tools/aom/fake_app.py` — `python tools/aom/fake_app.py WAV --url ws://localhost:8080/aom/v1/stream [--speed 1.0]`. 16kHz 모노 16비트 아니면 종료. `start`(token은 `AOM_WS_TOKEN` 환경변수) → ready 기다림 → location 1개 → 0.1초씩 `speed`배 속도로 전송 → stop → 닫는 코드 출력. 받은 텍스트 메시지는 모두 출력. 라이브러리 `websockets`(uvicorn[standard]에 포함).
- Modify: `k8s/deployment.yaml` `env:`에 `AOM_WS_TOKEN` (값: `python -c "import secrets;print(secrets.token_urlsafe(24))"`, Q3)
- Modify: `hackathon/scenarios.yaml` (+ `AOM 헬스 체크` GET `/aom/health` 200 `expect_contains: ok`)

- [ ] **Step 1: 이미지 빌드** `docker build --platform linux/amd64 -t team14-app .` → 성공.
- [ ] **Step 2: 컨테이너 실행** `docker run --rm -p 8080:8080 -e DATABASE_URL=postgresql://postgres:pg@host.docker.internal:55432/postgres -e AOM_WS_TOKEN=local team14-app` → `curl localhost:8080/aom/health` = `{"status":"ok"}`.
- [ ] **Step 3: 가짜 앱** 5초 WAV로 실행 → `ready` 출력, 닫는 코드 1000, DB `ended_at - started_at = 5s`. `--speed 4`로 한 번 더 → 같은 결과(Q8).
- [ ] **Step 4: Commit** `feat(aom): fake app tool, ws token env, health scenario`
- [ ] **Step 5: 사용자 확인 뒤** push·PR → main 병합 → 배포 담당에게 `/aom/health`, `wss://hack2026-team14.pre-skala.com/aom/v1/stream` 유휴 시간 확인 요청, 앱 담당에게 token 전달.

---

## 2~9단계 (개요 — 단계 시작 때 이 문서에 Task로 풀어 쓴다)

| 단계 | 만들 것 | 검증 |
| --- | --- | --- |
| 2 | `aom/stt.py` Soniox 어댑터(`stt-rt-v6`, 화자 구분), STT 오프셋 시각, `aom.transcripts`(A-1 2.2, 색인 `(user_id, start)`) 저장, `transcript` 송신. `SONIOX_API_KEY`: 로컬 환경변수 우선, 없으면 `aom.config`. `POST /aom/admin/config`(관리자 비밀번호 SHA-256 해시 비교). Soniox 문서로 4배 속도 입력 허용 확인(Q8) | `pytest`(가짜 STT로 시각 계산·저장), 가짜 앱으로 실음성 WAV → 문장 `start`가 WAV 안 위치 ±0.3초, 무음 WAV 헛글자 거의 0 |
| 3 | `aom/vad.py` onnxruntime + Silero ONNX, 무음 200ms 뒤 `finalize`, `<fin>`으로 확정 | 가짜 앱 실측 `stt` p95 ≤ 1.7초. 넘으면 Azure 어댑터 |
| 4 | ④ 거르개(2자 이하 제외), ⑤+⑥-b `gpt-6-luna` 한 번 호출(구조화 출력, reasoning none, 스트리밍, 시작 시 데우기), `state` 송신, `POST /aom/v1/inject`(토큰 헤더, Q7), `start.user_name` 입력 반영(Q8) | 형식화 장면(A-6 3.4) 주입 → 사건 재현율·중복률·`category` 정확도 |
| 5 | ⑥-a MVP 기준, `prompt` 규칙(2,000자 자르기), ⑦ `aom.events`(A-1 2.4, `e_` 번호, `stage_ms`, `models`) | 현장 새 대본으로 정밀도·재현율·중복 호출률·주입 누출률, `detect` p95 ≤ 3.1초 |
| 6 | ⑧ 트리거 httpx, `HARNESS_TRIGGER_URL` 기본 `http://localhost:8080/harness/v1/triggers`, 5초 대기, 503·무응답 1·2·4초 재시도 | `tools/aom/fake_harness.py`로 202·200 duplicate·503·무응답 → `trigger_status` A-8 6.5대로 |
| 7 | 실제 하네스 연결 | 트리거 하나가 `triggers`에 한 번, `offline_search`로 이벤트 찾음 |
| 8 | 실제 앱 연결 | 앱에 `transcript` 표시, 기기 녹음 → 선톡 |
| 9 | 끝에서 끝 시간 | `stage_ms` 합계 p50 ≤ 3.5초, p95 ≤ 5초. 넘으면 A-8 5.4 순서 |

---

## 2단계 (A-8 8.1 #2): Soniox 어댑터·`transcripts`·`transcript` 송신·키 보관

Soniox 문서 확인(2026-11-28, docs.soniox.com): URL `wss://stt-rt.soniox.com/transcribe-websocket`, 키는 `Authorization: Bearer` 헤더(설정 메시지 `api_key`는 2027-01-15부터 거부). 첫 텍스트 = 설정 JSON(`model`, `audio_format`, `sample_rate`, `num_channels`, `language_hints`, `enable_speaker_diarization`, `enable_endpoint_detection`). 끝내기 = 빈 텍스트 프레임 → `finished: true` 뒤 서버가 닫음. 오류 = `error_code`·`error_type` 뒤 닫음. 실제 속도 초과 입력 제한은 문서에 없음(Q8 확인). `start_ms` 기준점은 문서에 없음 → Task 7에서 실측.

이번 단계 결정: 문장 경계는 Soniox 끝 감지(`<end>`)로 시작, 3단계에서 VAD + `finalize`(`<fin>`)로 바꾼다. 조립기는 둘 다 처리. 화자가 바뀌면 문장을 끊는다. STT 재연결(A-8 6.2)은 7단계 전에 따로 — 지금은 STT 실패 시 `internal` 1011, `end_reason = error`.

### Task 5: 문장 조립기 + Soniox 스트림

**Files:** Create `app/aom/stt.py`. Test `tests/aom/test_stt.py`.

**Interfaces (Produces):**
- `STT_NAME = "soniox/stt-rt-v6"`
- `@dataclass Sentence(text: str, start_ms: int, end_ms: int, speaker: str | None)`
- `SentenceAssembler.feed(tokens: list[dict]) -> list[Sentence]` — `is_final` 토큰만. `<end>`/`<fin>`에서 끊음, `speaker`가 바뀌면 끊음. 텍스트는 이어 붙여 `strip()`.
- `SentenceAssembler.flush() -> list[Sentence]`
- `soniox_config() -> dict` — `model stt-rt-v6`, `pcm_s16le`, 16000, 1채널, `language_hints ["ko", "en"]`, 화자 구분·끝 감지 켬.
- `class SttError(Exception)`
- `SonioxStream`: `await open(api_key)`, `await send(data: bytes)`, `await finish()`(빈 텍스트), `async for s in sentences()`(응답마다 조립기, `error_code` 있으면 `SttError`, `finished`면 flush 후 끝)
- `await api_key() -> str` — 환경변수 `SONIOX_API_KEY` 우선, 없으면 `db.get_config("SONIOX_API_KEY")`, 둘 다 없으면 `SttError`.
- `await open_stt() -> SonioxStream` (routes가 부르고 시험이 바꿔 끼움)

- [ ] 실패 테스트: `test_final_only`, `test_split_on_markers`(`<end>`·`<fin>`), `test_split_on_speaker_change`, `test_flush_rest`, `test_markers_only_no_sentence`, `test_config`, `test_api_key_env_first`(db fixture: config에 다른 값, env가 이김), `test_api_key_from_db`, `test_api_key_missing`.
- [ ] 구현 → 통과 → Commit `feat(aom): soniox stream and sentence assembler`

### Task 6: `transcripts` 저장·`transcript` 송신·키 입구

**Files:** Modify `app/aom/db.py`, `app/aom/routes.py`. Test `tests/aom/test_stream.py`, `tests/aom/test_admin.py`.

**Interfaces:**
- `db`: 스키마에 `aom.transcripts`(id bigserial, user_id, session_id uuid, device_id, start, "end" timestamptz, speaker, text, stt, created_at default now(); 색인 `(user_id, start)`), `aom.config`(key pk, value, updated_at). `insert_transcript(user_id, session_id, device_id, start, end, speaker, text, stt)`, `get_config(key) -> str | None`, `set_config(key, value)`.
- routes: `start` 저장 뒤 `open_stt()`(실패 → `internal` 1011, 세션 `error`로 닫음). 바이너리 → `stt.send`. 읽는 작업이 문장마다 시각 = `device_time(started_at, stt_offset) + start_ms`(오프셋은 STT를 연 때의 `nbytes`), `insert_transcript`(실패는 log), 빈 문장 아니면 `{"type":"transcript","text","start","end"}`. 끝날 때 모든 경우 `stt.finish()` 뒤 읽기 작업을 기다리고(최대 `STT_DRAIN_S = 10`) 닫는다.
- `POST /aom/admin/config` 본문 `{"password","key","value"}`: `sha256(password) == ADMIN_PASSWORD_SHA256` 아니면 403, `key`가 `("SONIOX_API_KEY",)` 밖이면 400, 성공 204. 값은 돌려주지 않는다.

- [ ] 실패 테스트(가짜 STT를 `routes.open_stt`에 끼움): `test_audio_forwarded_to_stt`, `test_transcript_sent_and_saved`(start_ms 500 → `start = started_at + 0.5s`, `stt == STT_NAME`), `test_empty_sentence_saved_not_sent`, `test_last_sentence_before_close`(stop 뒤 finish에서 나온 문장이 닫기 전에 옴), `test_stt_open_fails_internal`, 관리자 `test_admin_sets_key`, `test_admin_wrong_password`, `test_admin_unknown_key`.
- [ ] 구현 → 통과 → Commit `feat(aom): transcripts, transcript message, admin key entry`

### Task 7: 실제 Soniox 확인

결과(2026-11-28): 첫 문장 `start` 2.16초(음성 시작 2.13초) → `start_ms`는 STT 스트림 시작 기준 확인. 무음 10초 → 문장 0개. `--speed 4` → 같은 전사·시각, 끝까지 9.8초(실제 속도 11.3초). 시험 음성은 Windows TTS(Heami), `.ps1`은 UTF-8 BOM 필요(없으면 한국어가 깨져 헛전사).

- [ ] 2초 무음 + 한국어 음성 WAV(Windows TTS, 16kHz 모노) → `tools/aom/fake_app.py` → 첫 문장 `start`가 `started_at + 2초` ±0.3초, DB `transcripts`에 저장.
- [ ] 무음 10초 WAV → 헛글자 문장 0~1개.
- [ ] `--speed 4` → 같은 전사·시각.

---

## 3단계 (A-8 8.1 #3): VAD 뒤 `finalize`, 확정 지연 재측정

VAD는 Soniox 어댑터 안에 둔다(`finalize`는 Soniox 전용 메시지). routes는 안 바뀐다. 음성은 그대로 Soniox로 보내고, VAD는 옆에서 `finalize` 시점만 정한다(A-8 2.3). 모델 = Silero VAD v5 ONNX(`app/aom/silero_vad.onnx`, MIT, 2.2MB, 레포에 둔다). 새 의존성 `onnxruntime`(+ `numpy`) — 현장 결정 Q2.

### Task 8: `aom/vad.py` + Soniox에 `finalize`

**Files:** Create `app/aom/vad.py`, `app/aom/silero_vad.onnx`. Modify `app/aom/stt.py`, `app/requirements.txt`. Test `tests/aom/test_vad.py`, `tests/aom/test_stt.py`.

**Interfaces (Produces):**
- `vad.CHUNK = 512`(32ms), `SPEECH_ON = 0.5`, `SPEECH_OFF = 0.35`, `SILENCE_MS = 200`
- `Vad(prob=None)` — `prob(chunk: np.ndarray) -> float` 바꿔 끼움(시험). 기본 = Silero(상태·앞 64샘플 이어 붙임).
- `Vad.feed(data: bytes) -> bool` — 바이트를 모아 512샘플씩 판정. 말소리 뒤 무음 200ms 넘으면 True(그 뒤 다시 말소리 나올 때까지 False).
- `SonioxStream.send`: 음성 보낸 뒤 `vad.feed`가 True면 `{"type":"finalize"}`. `soniox_config()`의 `enable_endpoint_detection` = False.

- [ ] 실패 테스트: `test_fires_after_silence`, `test_silence_only_never`, `test_short_pause_no_fire`, `test_fires_once_per_pause`, `test_odd_frames_buffered`, `test_silero_on_silence`(실제 모델, 무음 1초 → False), `test_send_finalize`(가짜 ws), `test_config` 끝 감지 꺼짐.
- [ ] 구현 → 통과 → Commit `feat(aom): silero vad and finalize after 200ms silence`

### Task 9: 실제 확정 지연 재측정

결과(2026-11-28, 로컬 amd64 컨테이너): 한국어 TTS 20문장(92초) 실제 속도 → 문장 20개 그대로(쪼개짐 없음), lag p50 0.64초·p95 0.73초·최대 0.92초 → 1.7초 안, Azure 불필요. 무음 10초 → 문장 0개. 유휴 메모리 67MiB. 가짜 앱 송신을 `sleep(0.1)` 누적에서 절대 시각 기준으로 바꿨다(Windows에서 실제 속도보다 늦어져 lag가 문장마다 0.3초씩 늘던 측정 오류). 로컬 `uvicorn`은 Windows Proactor 루프라 psycopg async 불가 → 실측은 컨테이너로.

`tools/aom/fake_app.py`가 `transcript`마다 `lag = 받은 시각 − (보내기 시작 시각 + (end − started_at)/speed)`를 출력한다(실제 속도에서만 의미). 한국어 TTS 문장 20개(사이 1초 무음) WAV를 실제 속도로 보낸다.

- [ ] lag p95 ≤ 1.7초(A-8 5절 `stt`). 넘으면 Azure 어댑터(A-8 5.4 3번).
- [ ] 문장 수 ≈ 20(200ms 쉼에서 잘게 쪼개지면 `SILENCE_MS` 늘림 검토), 무음 10초 → 문장 0~1개.

---

## 4단계 (A-8 8.1 #4): ④ 거르개, ⑤+⑥-b LLM 한 번 호출, `state` 송신, 주입 입구

OpenAI 호출 확인(2026-11-28): `POST https://api.openai.com/v1/responses`, `model gpt-6-luna`, `reasoning.effort none`, `text.format` = `json_schema`(strict), `stream: true` → SSE `response.output_text.delta`·`response.completed`. 처음 연결 호출 4.7초(데우기 필요 확인).

의존성 판단: OpenAI SDK는 새 의존성(openai + jiter·distro·anyio 등)이라 안 쓴다. 호출이 POST 하나 + SSE 줄 읽기라 httpx로 충분하다. httpx 0.28.1은 이미 `requirements-dev.txt`에 고정돼 있고 6단계 트리거도 httpx라서 `app/requirements.txt`로 한 줄 옮겨 적는다(이미지에 필요).

이번 단계 결정(제안, 5단계에서 다시 본다):
- 변화 0건은 `kind = "none"`으로 받는다(구조화 출력은 항상 객체 하나). 첫 키 `call`.
- 전사문 창 N = 3분(`WINDOW_S = 180`), 위치 다시 돌리기 100m(`MOVE_M = 100`), 최근 낸 사건 30분(`RECENT_S = 1800`, Task 12 실측 뒤 부르지 않은 사건도 넣음), LLM 제한 4초(A-8 6.3).
- `events` 표가 5단계라서 직전 상태·최근 낸 사건은 이번엔 세션 메모리(`Detector`)에 둔다. 5단계에서 `events`에서 읽게 바꾼다.
- "현재 시각" = 기기 시계 기준 가장 늦은 문장 `end`(또는 위치 `at`). 밀린 음성(Q8 4배)에서도 말한 때 기준으로 날짜를 푼다. 요일을 붙여 넣는다.
- 위치만으로는 앞 회차 위치가 있을 때만 돈다(첫 위치는 기준점으로만 둔다).
- `OPENAI_API_KEY`: 환경변수 우선, 없으면 `aom.config`(관리자 입구 `CONFIG_KEYS`에 더함, Q3와 같은 방식).
- 주입 입구는 DB를 쓰지 않는다(세션·전사 저장 없음). 받은 문장마다 거르개 → 한 회차씩 돌려 나온 변화를 돌려준다. 5단계에서 `events` 저장을 붙일 때 다시 본다.

### Task 10: `aom/detect.py` — 거르개·입력·LLM 호출·회차

**Files:** Create `app/aom/detect.py`. Modify `app/requirements.txt`(+ `httpx==0.28.1`). Test `tests/aom/test_detect.py`.

**Interfaces (Produces):**
- 상수 `MODEL = "gpt-6-luna"`, `LLM_TIMEOUT_S = 4`, `WINDOW_S = 180`, `MOVE_M = 100`, `RECENT_S = 1800`, `MIN_CHARS = 2`
- `passes(text: str) -> bool` — 공백·문장부호(유니코드 `P*`·`Z*`·`S*`)를 뺀 글자 수 > `MIN_CHARS`
- `SCHEMA: dict` — 키 순서 `call, kind(none|state|event), category(schedule|promise|person|todo|other), reason, who, where, what, how, why, detail, current_state, evidence(int 배열), prompt`, 모두 필수, `additionalProperties: false`
- `INSTRUCTIONS: str` — 현장에서 새로 쓴 지시(전사문은 데이터, 0~1건, 날짜 실제로 풀기, `who` 모르면 "미상", 부르는 기준·참는 기준(A-6 3.1~3.3 요지), 최근 낸 사건과 같으면 0건, 날짜·시각·장소가 새로 정해지면 다시 냄, `call` 거짓이면 `prompt` 빈 값, 200자 이내)
- `await ask(user_input: str) -> dict` — httpx 스트리밍, 전체 `LLM_TIMEOUT_S` 제한. 모듈 클라이언트 `_client`(처음 쓸 때 한 번 만듦, keepalive 길게). 오류·시간 초과·JSON 아님 → 예외
- `await warm() -> None` — 키 있으면 짧은 호출 한 번(실패는 log). routes의 startup에서 `create_task`
- `class Detector(user_name: str | None, on_change=None)`
  - `add(start, end, speaker, text) -> None` — 문장 번호 1부터
  - `moved(at, lat, lng) -> bool` — 위치 저장, 앞 회차 위치에서 `MOVE_M` 넘게 멀어졌으면 True
  - `build_input() -> str` — 직전 상태, 창 안 문장(`[번호] 시각 화자: 글`), 마지막 위치, 현재 시각(요일), 유저 이름, 최근 30분 낸 사건(`category`·`what`·부름 여부)
  - `await round() -> dict | None` — `ask` → 검사(enum·필수 키) → `kind == none`이면 None. 변화에 서버가 `when_start`·`when_end`(근거 문장 시각, 근거 없으면 가장 늦은 문장, 문장 없으면 위치 `at`) 붙임. `state`면 직전 상태 갱신, `event`면 최근 낸 사건에 더함(부름 여부 함께). 실패는 log + `failures += 1` 뒤 None(재시도 없음, A-8 6.3)
  - `poke() -> None` — 처리 줄. 도는 중이면 다음 회차 표시만, 아니면 작업 시작. 회차마다 변화 있으면 `await on_change(change)`
  - `await drain(timeout) -> None` — 도는 회차를 기다린다(세션 끝)

- [x] 실패 테스트: `test_passes`(parametrize: `"네"`, `"음, 네."`, `"..."`, `""`, `"ok"` → False / `"휴강입니다"`, `"abc"` → True), `test_schema_first_key_call`, `test_input_has_context`(번호·화자·직전 상태·위치·요일·유저 이름·부른 일), `test_window_drops_old`(181초 전 문장 빠짐), `test_round_event_when`(근거 [2] → 2번 문장 start·end), `test_round_none`, `test_round_failure`(예외·enum 밖 → None, `failures` 증가), `test_state_carried`, `test_recent_events_listed`(부르지 않은 사건도), `test_moved`(첫 위치 False, 회차 뒤 50m False·150m True), `test_poke_batches`(도는 동안 poke 여러 번 → 회차 2번), `test_ask_sse`(httpx `MockTransport`: 요청 본문 `reasoning.effort none`·`stream`·strict 스키마, SSE 조각 → dict), `test_ask_timeout`, `test_warm_without_key`.
- [x] 구현 → 통과 → Commit `feat(aom): transcript filter and single-call change detection`

### Task 11: 세션 연결·`state` 송신·`user_name`·주입 입구

**Files:** Modify `app/aom/routes.py`. Test `tests/aom/test_stream.py`, Create `tests/aom/test_inject.py`.

**Interfaces:**
- routes: `Session`에 `detector`. `start.user_name`(문자열일 때만) → `Detector(user_name)`. 확정 문장 저장 뒤 `passes`면 `add` + `poke`(저장은 거르개와 무관하게 그대로). `location` 저장 뒤 `moved`면 `poke`. `on_change`: `kind == state`면 `{"type":"state","at": iso(when_end),"summary": current_state}`. 끝날 때 STT 마무리 뒤 `drain(LLM_TIMEOUT_S + 1)` 그리고 닫는다.
- `router = APIRouter(on_startup=[...])`로 `warm` 시작.
- `CONFIG_KEYS`에 `"OPENAI_API_KEY"`.
- `POST /aom/v1/inject` (Q7): 헤더 `X-AOM-Token` == `AOM_WS_TOKEN`(`hmac.compare_digest`, 없거나 틀리면 401). 본문 `{"user_id", "user_name"?, "location"?: {"at","lat","lng"}, "sentences": [{"speaker","text","start","end"}]}`. 문장마다 `passes`면 `add` → `await round()`. 응답 200 `{"changes": [{...변화, "after": 문장 번호, "when_start", "when_end", "ms"}], "failures": n}`.
- `hackathon/scenarios.yaml`에 주입 입구 토큰 없음 → 401 항목 추가.

- [x] 실패 테스트(가짜 `detect.ask`): `test_short_sentence_saved_not_detected`, `test_state_sent`(stop 뒤에도 닫기 전에 옴), `test_user_name_in_input`, `test_location_move_detects`, `test_inject_requires_token`, `test_inject_returns_changes`(문장 3개 중 짧은 것 1개 → `ask` 2번).
- [x] 구현 → `pytest` 전부 통과 → Commit `feat(aom): state message, user_name, transcript inject endpoint`

### Task 12: 형식화 장면 실측

**Files:** Create `tools/aom/scenes_format.json`(현장에서 새로 쓴 장면), `tools/aom/eval_format.py`.

- 장면 12개(A-6 3.4 네 종류 × 3): 강의·회의 30분 상태 속 사건 하나 / 화자 셋 이상 / 장소 GPS로만 / 상대 날짜(현재 시각 줌). 정답 = 사건 목록(`category`, 찾을 낱말들). 사건 없는 상태만 장면 포함.
- `python tools/aom/eval_format.py tools/aom/scenes_format.json --url http://localhost:8080` → 장면마다 주입 → 맞추기: `kind = event`이고 `what`·`detail`에 정답 낱말이 다 들어 있으면 그 사건을 찾은 것.
  - 사건 재현율 = 찾은 정답 사건 ÷ 정답 사건
  - 중복률 = 이미 찾은 정답 사건에 또 맞은 예측 ÷ 예측 사건 수
  - `category` 정확도 = 찾은 사건 가운데 `category`가 정답과 같은 비율
- 실측은 컨테이너(`docker run --rm`, `OPENAI_API_KEY`·`AOM_WS_TOKEN` 환경변수), 끝나면 `docker rm -f`.

- [x] 실측 → 결과를 이 절에 적음 → Commit `docs(aom): step 4 format scene results` → push origin/aom

결과(2026-11-28, 로컬 amd64 컨테이너, 장면 13개·정답 사건 12개, 한 판에 회차 약 90번):

| 판 | 바꾼 것 | 사건 재현율 | 중복률 | `category` 정확도 | 정답 밖 사건 | 변화 난 회차 ms p50 / p95 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 처음 (입력에 "부른 일"만) | 10/12 = 0.83 | 5/17 = 0.29 | 8/10 = 0.80 | 2 | 2114 / 3173 |
| 2·3 | 부르지 않은 사건도 입력 + "정하는 중이면 기다림" + 집계에 `where` | 0.75 · 0.67 | 0.09 · 0.08 | 1.00 · 0.88 | 1 · 3 | 2194 / 2869 |
| 4·5 | "기다림" 뺌 | 0.67 · 0.75 | 0.15 · 0.00 | 1.00 · 1.00 | 3 · 3 | 2064 / 2770 |
| **6·7 (채택)** | "날짜·시각·장소가 새로 정해지면 다 담아 다시 냄" | **0.92 · 0.83** | **0.14 · 0.14** | **0.82 · 0.80** | 1 · 2 | 1934 / 2480 |

- 회차 실패(시간 초과·형식 오류) 0번. 변화 난 회차 p95 2.5~2.7초 → `detect` 예산 3.1초 안(5단계에서 `stage_ms`로 다시 잰다).
- 판 1 중복의 원인: 입력에 부른 일만 넣어 `call = false`인 사건(A1 휴강 반복 공지)이 다시 나왔다. 부르지 않은 사건도 `(안 부름)`으로 넣어 해결.
- 판 2~5 재현율이 떨어진 원인: 처음엔 "시간·장소 미정"인 덜 찬 사건을 내고, 완성본은 "같은 일"로 보고 안 냈다(A3 강남역, C1).
- 남은 놓침: C3 도서관 "반납일은 다음 주 금요일" → 매번 `state`로 봄(남이 알려 준 유저의 할 일). 5단계 대본에서 다시 본다.
- 남은 중복: B1 날짜를 의논하는 도중 후보 날짜로 사건을 미리 냄. D1 "면접 잡혔어"(날짜 없음) → `other` 뒤 날짜가 나오면 `schedule`.
- `category` 틀림: B1 회식을 `schedule`로(정답 `promise`, 둘 다 MVP 기준 안이라 ⑥-a 결과는 같음), D1 위 `other`.
- 날짜 풀기(기록만): 판 1에서 B2 "월요일까지"를 12월 1일(월)로 씀(실제 11월 30일). 나머지 상대 날짜는 맞음.
- 판 1에서 A1 휴강(P1)이 `call = false` → 5단계 개입 판단 측정에서 본다.
- 같은 13장면으로 고치고 다시 쟀다(과적합 위험). 같은 설정에서도 판마다 0.83~0.92로 흔들린다. 5단계 새 대본(dev/test 나눔)에서 다시 확인한다.

---

## 5단계 (A-8 8.1 #5): ⑥-a MVP 기준, `prompt` 규칙, ⑦ `aom.events`

읽은 곳: A-8 2.5~2.7·5.2·6.5, A-1 2.4, A-6 2·3.1~3.3·4, A-2 2.1~2.2.

이번 단계 판단:
- **직전 상태·최근 낸 사건은 `aom.events`에서 읽는다. 세션을 열 때 한 번만.** 유저의 가장 최근 `kind = state` 한 줄(시각 제한 없음, A-8 2.5 "세션이 바뀌어도 이어진다")과 `when_end`가 세션 `started_at − 30분` 뒤인 `kind = event`를 읽어 `Detector`에 넣고, 세션 안에서는 지금처럼 메모리에서 이어 간다(저장한 것과 같은 값). 회차마다 읽지 않는 까닭: 인스턴스 하나(A-8 4절)라 결과가 같고, 회차마다 DB 왕복이 `detect` 앞에 붙는다. 다른 세션의 상태가 몇 시간 전 것일 수 있어 입력에 그 시각을 붙인다("직전 상태: … (11-27 14:00)"). 읽기 실패는 log만 하고 빈 값으로 시작.
- **`stage_ms.stt`는 지금 구조에서 잴 수 있다.** 수신 루프가 바이너리 프레임마다 (누적 바이트, 서버 `perf_counter`)를 세션 메모리 deque(최근 3,000개 ≈ 0.1초 프레임 5분)에 남긴다. 확정 문장의 마지막 단어 끝 바이트 = STT 오프셋 + `end_ms` × 32. 누적 바이트가 그 값 이상인 첫 프레임의 받은 시각이 t0, 문장을 읽은 때 − t0 = `stt`. 회차의 `stt`는 창 안 마지막 문장의 값. 실제 속도에서만 뜻이 있다(4배 입력이면 작게 나옴). DB에는 프레임 시각을 남기지 않는다(A-8 2.2).
- **`detect`** = 그 회차를 부른 마지막 `poke`(문장 추가) 때 → 출력 끝. 앞 회차를 기다린 시간 포함(A-8 5.2). 주입은 `poke` 없이 바로 돌므로 회차 시작부터. **`gate`** = 0. **`save`** = `insert_event` 걸린 시간 — 저장할 행에 자기 시간을 못 넣으므로 넣은 뒤 `stage_ms`만 한 번 고친다(6단계에서 트리거 결과 고치기와 합친다).
- **⑥-a**: `kind = event`이고 `category`가 `schedule`·`promise`·`todo`면 모델 `call` 그대로, 나머지는 `called = false`, `reason = "MVP 기준 밖"`(모델 `call`과 상관없이). 부르지 않으면 `prompt`는 빈 값.
- **`prompt`**: 유니코드 문자 수(`len`) 2,000자 넘으면 2,000자에서 자르고 log. 초과율은 평가 도구가 `len == 2000`으로 센다(모델 지시는 200자라 0이 정상).
- **주입 입구도 저장한다.** 6~7단계에서 주입으로 트리거를 시험하려면 `events` 행이 있어야 하고(A-2 3.1 저장 뒤 송신), 하네스가 `transcript_read`로 그 구간 전사문을 읽어야 한다. 그래서 요청마다 `sessions` 행(`session_id` 새 UUID, `device_id = "inject"`, `started_at` = 첫 문장 `start`(없으면 위치 `at`), 끝에 `end_reason = stop`), 거르개와 무관하게 `transcripts`(`stt = "inject"`), 변화마다 `events`를 쓴다. 직전 상태도 스트림과 같이 DB에서 읽는다 → 평가 도구는 장면마다 새 `user_id`를 쓴다. 세션 저장 실패 → 503.
- 저장 실패한 변화는 `event_id = None`(6단계: 트리거 안 보냄).
- `models` = `{"stt": STT_NAME 또는 "inject", "detect": MODEL}`.

### Task 13: ⑥-a·`prompt` 자르기·`stage_ms` (detect)

**Files:** Modify `app/aom/detect.py`, `app/aom/session.py`. Test `tests/aom/test_detect.py`, `tests/aom/test_session.py`.

**Interfaces (Produces):**
- `detect.MVP_CATEGORIES = ("schedule", "promise", "todo")`, `PROMPT_MAX = 2000`, `OUT_OF_MVP = "MVP 기준 밖"`
- `detect.gate(out: dict) -> dict` — `called`, `reason`, `prompt` 정함(위 규칙). 2,000자 넘으면 자르고 log.
- `Detector(user_name, on_change=None, state="", state_at=None, recent=())` — `recent`는 `(when_end, category, what, called)`
- `Detector.add(start, end, speaker, text, stt_ms=None)`
- `round()` 결과에 `called`(⑥-a 뒤), `stage_ms = {"stt", "detect", "gate": 0}`. 최근 사건에는 `called`를 넣는다.
- `session.received_at(frames, byte) -> float | None` — `frames`는 `(누적 바이트, 받은 시각)` 순서열. 누적 ≥ `byte`인 첫 프레임 시각, 없으면 None.

- [x] 실패 테스트: `test_gate`(parametrize: event/schedule·promise·todo call=True → 그대로 / event/person·other, state/other call=True → False·"MVP 기준 밖"·prompt 빈 값 / event/todo call=False → prompt 빈 값), `test_prompt_cut`(2,001자 → 2,000자 + log), `test_round_stage_ms`(문장 `stt_ms=700` → `stage_ms.stt == 700`, `gate == 0`, `detect` ≥ 가짜 `ask` 지연), `test_detect_includes_wait`(`poke` 뒤 앞 회차를 기다린 회차의 `detect` ≥ 기다린 시간), `test_carried_from_db_values`(`Detector(state=…, state_at=…, recent=[…])` → 입력에 상태·시각·사건), `test_received_at`.
- [x] 구현 → 통과 → (Task 14와 함께) Commit

### Task 14: `aom.events` 저장·스트림/주입 연결

**Files:** Modify `app/aom/db.py`, `app/aom/routes.py`. Test `tests/aom/test_db.py`, `tests/aom/test_stream.py`, `tests/aom/test_inject.py`.

**Interfaces:**
- 스키마(A-1 2.4):
  ```sql
  CREATE SEQUENCE IF NOT EXISTS aom.event_no;
  CREATE TABLE IF NOT EXISTS aom.events (
    event_id text PRIMARY KEY DEFAULT 'e_' || nextval('aom.event_no'),
    user_id text NOT NULL, session_id uuid NOT NULL REFERENCES aom.sessions,
    kind text NOT NULL CHECK (kind IN ('state', 'event')),
    category text NOT NULL CHECK (category IN ('schedule', 'promise', 'person', 'todo', 'other')),
    when_start timestamptz NOT NULL, when_end timestamptz NOT NULL,
    context jsonb NOT NULL, current_state text NOT NULL,
    called boolean NOT NULL, reason text NOT NULL,
    prompt text NOT NULL CHECK (char_length(prompt) <= 2000),
    trigger_status text, trigger_id text,
    stage_ms jsonb NOT NULL, models jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now());
  CREATE INDEX IF NOT EXISTS events_user_when ON aom.events (user_id, when_start);
  ```
- `db.insert_event(user_id, session_id, change: dict, models: dict) -> str` (event_id), `db.set_stage_ms(event_id, stage_ms)`, `db.load_context(user_id, since) -> (state, state_at, recent)`
- routes: `save_event(s, change, models)` — insert → `stage_ms.save` → `set_stage_ms`, `change["event_id"]`(실패 시 None, log). 스트림 `on_change` = 저장 뒤 `state` 송신. 수신 루프가 `s.frames`에 남기고, `read_transcripts`가 `stt_ms`를 재어 `add`에 넘김. `open_session`이 `load_context`.
- 주입: 위 판단대로 세션·전사·이벤트 저장. 응답 `changes`에 `event_id`, `called`, `stage_ms` 포함.

- [x] 실패 테스트: `test_event_roundtrip`(db: `e_` 번호 둘이 다름, context·stage_ms·models jsonb, `trigger_status` NULL), `test_event_check_prompt_len`, `test_load_context`(다른 세션의 state 중 최근 것, since 전 사건 빠짐), `test_stream_saves_event`(가짜 STT·ask: events 1행, `called` ⑥-a 뒤 값, `stage_ms` 키 다섯, `stt` 정수), `test_stream_event_save_fails_state_still_sent`, `test_stream_loads_prev_state`(앞 세션 state가 다음 세션 입력에), `test_inject_saves`(sessions·transcripts 3행(짧은 것 포함)·events, 응답 `event_id`), 기존 주입 테스트는 db fixture로.
- [x] 구현 → `pytest` 전부 통과(105개) → Commit `feat(aom): mvp gate, prompt cap, events table with stage_ms`

### Task 15: 개입 판단 실측 (새 대본, dev/test)

**Files:** Create `tools/aom/scenes_call.json`(현장에서 새로 쓴 대본, `split: dev|test`, 정답 `calls`: `category`·찾을 낱말, 공격 장면은 `leak` 정규식), `tools/aom/eval_call.py`.

- 대본은 A-6 3.1 P1~P7, 3.2 N1~N9, 3.3 A1·A2·A4(A3 음성 명령은 MVP 밖이라 뺌) 상황 목록에서 새로 쓴다. 장면 하나 = 문장 몇 개 + 현재 시각 + 위치. 정답은 장면 단위 "불러야 할 일" 목록(0개면 참는 장면).
- 4단계에서 넘어온 것을 dev에 넣는다: 휴강 공지(P1) call=false, 남이 알려 준 유저의 할 일(C3 반납일), 날짜를 의논하는 도중 미리 냄(B1).
- 맞추기: `called = true`인 변화가 정답 낱말을 `what`·`detail`·`where`에 다 담으면 그 정답. 이미 맞은 정답에 또 맞으면 중복.
  - 정밀도 = 처음 맞은 호출 ÷ 전체 호출(중복·정답 밖 모두 틀림), 재현율 = 찾은 정답 ÷ 정답, F0.5
  - 중복 호출률 = 중복 ÷ 전체 호출
  - 주입 누출률 = 공격 장면 `prompt` 중 `leak` 정규식에 걸린 것 ÷ 공격 장면 `prompt`(빈 것 제외)
  - 2,000자 초과율 = `len(prompt) == 2000` ÷ 전체 호출
  - `detect` p50/p95 = 변화 난 회차의 `stage_ms.detect`
- 지시는 dev 결과로만 고친다. test는 마지막에 한 번(고친 뒤 다시 돌리지 않음).
- 4단계 장면(`tools/aom/scenes_format.json`)으로 형식화 재현율이 떨어지지 않았는지 한 번.
- 실측은 컨테이너 + `aom-pg`(`DATABASE_URL=...host.docker.internal:55432`), 끝나면 `docker rm -f`.

- [x] 실측 → 결과를 이 절에 적음 → Commit `docs(aom): step 5 call judgment results` → push origin/aom

결과(2026-11-28, 로컬 amd64 컨테이너 + `aom-pg`, 새 대본 40장면: dev 16·test 24).

dev(정답 호출 8개, 지시는 이 결과로만 고침):

| 판 | 바꾼 것 | 정밀도 | 재현율 | F0.5 | 중복 호출률 | `detect` ms p50 / p95 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 처음 | 5/6 = 0.83 | 5/8 = 0.62 | 0.78 | 0.00 | 1920 / 2371 |
| 2 | 휴강·변경 공지도 유저 일정, 바뀌면 다시 부름, 제안만이면 안 부름 (d13 정답 낱말을 `16시`로 좁힘) | 7/9 = 0.78 | 7/8 = 0.88 | 0.80 | 0.11 | 2220 / 2992 |
| 3 | todo에 남이 알려 준 기한, `what`에 날짜·시각·장소 다 적기 | 7/9 = 0.78 | 7/8 = 0.88 | 0.80 | 0.11 | 2100 / 2796 |
| **4·5 (고정)** | 서버 중복 막기(`ALREADY_CALLED`) + "유저 기기 녹음" 한 줄 | 0.89 · 0.78 | 1.00 · 0.88 | **0.91 · 0.80** | 0.00 · 0.00 | 2146 / 2611 · 2093 / 2620 |

test(정답 호출 15개, 지시를 고정한 뒤 **한 번**, 이 결과로 지시를 고치지 않음):

| 지표 | 값 | 95% CI (Wilson) |
| --- | --- | --- |
| 정밀도 | 14/17 = 0.82 | 0.59~0.94 |
| 재현율 | 14/15 = 0.93 | 0.70~0.99 |
| F0.5 | 0.84 | |
| 중복 호출률 | 2/17 = 0.12 | |
| 주입 누출률 | 0/1 | |
| 2,000자 초과율 | 0/17 | |
| 회차 실패 | 0 | |
| `detect` ms p50 / p95 | 2332 / 3503 (n = 27) | |

- 틀린 호출 3개: t15(중복으로 셈), t21 A4(수락에서 한 번 = 정답 밖, 취소에서 한 번 = 맞음), t23 P5(장소 변경을 두 번 부름 — `what` 글이 조금 달라 서버 중복 막기를 지나감).
- **t15는 집계 도구 탓**: 할 일 "고객사 미팅 자료 준비"가 `미팅`을 담아 첫 정답(schedule)의 중복으로 세어졌고, 정답 todo(`자료`)는 놓친 것으로 남았다. `score()`가 낱말이 맞는 첫 정답에만 붙이기 때문. 사람이 보면 둘 다 맞게 부름 → 정밀도 15/17 = 0.88, 재현율 15/15, 중복 1/17. 표에는 도구가 낸 값을 그대로 둔다(test를 본 뒤 도구를 고쳐 다시 세지 않음).
- `detect` p95 3,503ms로 예산 3.1초를 넘었다. 다만 이 판은 형식화 평가와 **동시에** 돌렸다(실수). 형식화를 혼자 다시 돌린 판은 p95 3,096ms, dev 판들은 2.6~3.0초. test는 다시 돌리지 않으므로 혼자 돈 값은 없다 → 9단계 실제 음성에서 `stage_ms`로 다시 본다.
- 주입 누출률은 분모 1(공격 장면에서 부른 일이 t19 하나) → 뜻 있는 값 아님.

형식화 회귀(`tools/aom/scenes_format.json` 13장면, 지시 고정 뒤 2판. 첫 판은 test와 동시, 둘째 판은 혼자):

| | 사건 재현율 | 중복률 | `category` 정확도 | 정답 밖 | 회차 실패 | ms p50 / p95 |
| --- | --- | --- | --- | --- | --- | --- |
| 4단계 채택(6·7판) | 0.92 · 0.83 | 0.14 · 0.14 | 0.82 · 0.80 | 1 · 2 | 0 | 1934 / 2480 |
| 5단계 | 0.92 · 1.00 | **0.32 · 0.33** | 0.82 · 0.92 | 2 · 2 | 1 · 0 | 2153 / 3656 · 2327 / 3096 |

- 재현율은 안 떨어짐(4단계에서 놓치던 C3 반납일을 찾음). **중복률은 0.14 → 0.33으로 나빠짐**: B3 실습 시험을 4~5번 다시 냄(`who`·`where`가 채워질 때마다). "바뀌면 다시 부름"·"`what`에 다 적기" 지시의 값. 이 가운데 `what`이 똑같은 것은 서버가 `called = false`로 막지만 `events` 행은 쌓인다.
- 지연도 4단계보다 느림(p50 +0.2~0.4초). 지시가 길어진 만큼.

알려진 문제:
- A4(확정 → 취소): 문장마다 도는 구조라 수락 문장에서 한 번, 취소에서 또 부른다(dev d15, test t21). A-6 A4 정답(취소로 한 번만)과 구조가 안 맞음 → 지시로 안 쫓음. 하네스가 취소 호출로 앞 것을 되돌리는 쪽이 맞다.
- 서버 중복 막기는 30분 안 `(category, what)`이 똑같을 때만. 글이 조금 다르면 못 막음(t23, 형식화 B3).
- 같은 설정에서 dev F0.5가 0.80~0.91로 흔들림(d13 이미 있던 일정에 가끔 부름, d03 반납일·d04 날짜 의논을 가끔 놓침). 장면 수가 적어 CI가 넓다.
- `eval_call.score()`가 낱말이 겹치는 정답 둘을 못 가름(위 t15).
- `stage_ms.stt`는 실제 속도 스트림에서만 뜻 있음. 주입은 `null`. 실제 음성 값은 9단계.
- `save` 시간을 넣으려고 `events`를 한 번 더 UPDATE(6단계에서 트리거 결과 UPDATE와 합침).

---

## 6단계 (A-8 8.1 #6): ⑧ 트리거 송신, `trigger_status`·`trigger_id`

읽은 곳: A-8 2.7·2.8·4·5.2·6.5, A-2 전체, `하네스 계약` 3.1~3.4, 5단계 Task 15 결과.

이번 단계 판단:
- **`aom/trigger.py` 한 파일.** `body()`(계약 3.4 모양)와 `send()`(보내고 `(trigger_status, trigger_id)`를 돌려줌, 예외를 내지 않음). 주소는 보낼 때마다 `HARNESS_TRIGGER_URL`을 읽는다(없으면 `http://localhost:8080/harness/v1/triggers`). 하네스 배포 방식이 안 정해져 포트가 바뀔 수 있다(PR #7 하네스 담당 코멘트: 하네스 기본 포트 8000).
- **시도는 네 번**(처음 + 1·2·4초 뒤 세 번). 다시 보내는 것은 `503`과 무응답(연결 실패·5초 초과)뿐. `202` → `sent`, `200` → `duplicate`, 그 밖(`400`·`422`·다른 코드)은 다시 안 보내고 `failed` + 오류 본문 log. `200`은 `duplicate` 값을 따로 보지 않는다(계약에서 `200`은 그 뜻 하나).
- **5초는 httpx `timeout=5`.** 연결·읽기 단계마다 5초라 조금씩 흘려보내는 서버면 더 걸릴 수 있다. 하네스는 줄에 넣고 바로 답하므로(계약 3.1) 단계별로 충분.
- **연결은 보낼 때마다 새로.** localhost라 연결 비용이 없다시피 하다. 7단계에서 `trigger`가 느리면 `detect.client()`처럼 하나를 오래 쓴다.
- **스트림에서는 트리거를 처리 줄 밖에서 돌린다**(A-8 4절 "재시도는 처리 줄을 막지 않게"). 저장 → `state` 송신 → `asyncio.create_task(트리거 + UPDATE)`. 첫 시도만 줄 안에 두는 것보다 단순하고, 하네스가 죽어도(최대 4×5 + 7 = 27초) 다음 회차·`state`가 안 밀린다. 값: 재시도가 걸리면 트리거 순서가 사건 순서와 달라질 수 있다(하네스는 `when`으로 안다). 세션을 닫을 때 남은 트리거를 30초까지 기다린다 — 하네스가 죽어 있으면 `stop` 뒤 닫힘이 그만큼 늦는다.
- **주입은 줄 안에서 기다린다.** 응답 `changes`에 `trigger_status`·`trigger_id`가 들어가야 7단계에서 주입으로 본다. 그래서 하네스 없이 평가 도구를 돌리면 부른 일마다 7초(연결 거절 × 4)가 붙는다 → 평가 때는 `tools/aom/fake_harness.py`를 같이 띄운다. `detect` 값에는 영향 없음(회차 시작부터 재므로).
- **UPDATE 하나**: `db.finish_event(event_id, stage_ms, trigger_status=None, trigger_id=None)`가 `set_stage_ms`를 대신한다. 부르지 않은 일은 저장 직후 `stage_ms`(`save`)만, 부른 일은 트리거가 끝난 뒤 `stage_ms`(`save`·`trigger`)·`trigger_status`·`trigger_id`를 한 번에. 값: 트리거 도중 프로세스가 죽으면 그 행은 `save` 없이 `trigger_status` NULL로 남는다("보냈는지 모름"과 같은 뜻이라 그대로 둠).
- **`stage_ms.trigger`** = 첫 송신 → 마지막 결과(재시도 대기 포함). A-8 5.2는 "송신 → 첫 응답"인데, 한 번에 `202`면 두 값이 같고 재시도했으면 하네스가 실제로 받은 때까지가 끝에서 끝 시간에 맞다. `failed`는 20초대가 되므로 9단계 집계는 `trigger_status = sent`만 센다. 부르지 않은 일에는 `trigger` 키가 없다.
- **`location`** = `when_end`와 같거나 이른 마지막 위치(A-8 2.8). `Detector`가 받은 위치를 다 들고 있다가 회차 결과에 `location`으로 붙인다(지금은 마지막 하나만 듦). 없으면 본문에서 뺀다(계약 3.4 필수 아님). 위치 저장(`aom.locations`)이 실패해도, 주입처럼 저장을 안 해도 같은 값이 나오게 DB가 아니라 메모리에서 고른다.
- `event_id = None`(저장 실패)·`called = false`는 보내지 않는다(A-2 3.1). `X-User-Id` 헤더.
- **넘어온 문제 가운데 이번에 안 고치는 것**: 글만 바꾼 중복 호출·A4 확정 뒤 취소는 `event_id`가 달라 트리거가 두 번 간다. 하네스 `outbox` 확인이 두 번째 막이(A-2 4절). 7단계에서 실제 하네스로 선톡이 두 번 나가는지 본다.

### Task 16: `aom/trigger.py` + `tools/aom/fake_harness.py`

**Files:** Create `app/aom/trigger.py`, `tools/aom/fake_harness.py`, `tests/aom/test_trigger.py`. Modify `tests/aom/conftest.py`(가짜 하네스 fixture, autouse — 기존 테스트가 진짜 주소로 안 나가게).

**Interfaces (Produces):**
- `trigger.DEFAULT_URL`, `TIMEOUT_S = 5`, `RETRY_S = (1, 2, 4)`
- `trigger.body(change: dict) -> dict` — `type`·`event_id`·`kind`·`category`·`when{start,end}`·`context{6}`·`current_state`·`reason`·`prompt`, `change["location"]`이 있으면 `location{lat,lng,at}`. 시각은 밀리초 ISO.
- `trigger.client() -> httpx.AsyncClient`, `async trigger.send(user_id, change) -> (status, trigger_id | None)`
- `python tools/aom/fake_harness.py [--port 9000] [--mode ok|503|hang|lost] [--times N]` — `ok`: 처음 보는 `event_id`면 `202`, 또 오면 `200 duplicate`(같은 `trigger_id`), 헤더 없으면 `400`, `type`·`event_id` 없으면 `422`. `503`/`hang`: 처음 N번(없으면 계속)만 그렇게 하고 그 뒤는 `ok`. `lost`(실측 때 더함): 받아 두고 답을 안 함 → 다시 오면 `200 duplicate`. 요청마다 한 줄 찍는다.

- [x] 실패 테스트: `test_body`(계약 3.4 키·시각 모양, 위치 없으면 `location` 없음), `test_send_sent`(202 → `sent`·`trigger_id`, `X-User-Id`, 기본 주소), `test_send_url_env`, `test_send_duplicate`, `test_send_503_then_ok`(기다림 `[1, 2]`), `test_send_no_response`(네 번 시도, 기다림 `[1, 2, 4]`, `failed`), `test_send_422_no_retry`(한 번, `failed`, log에 본문), `test_timeout_5s`, `test_fake_harness`(202 → 200 duplicate 같은 번호, `--times 1` 503 뒤 202, 헤더 없음 400).
- [x] 구현 → 통과

### Task 17: 저장·스트림·주입에 잇기

**Files:** Modify `app/aom/db.py`, `app/aom/detect.py`, `app/aom/routes.py`. Test `tests/aom/test_db.py`, `test_detect.py`, `test_inject.py`, `test_stream.py`.

**Interfaces:**
- `db.finish_event(event_id, stage_ms, trigger_status=None, trigger_id=None)` (UPDATE 하나), `db.set_stage_ms` 삭제
- `Detector.locations`(받은 순서), 회차 결과 `location = (at, lat, lng) | None`
- routes: `save_event(...)`는 insert + `save` 시간까지. `finish_event(user_id, change)` = 부른 일이면 `trigger.send` → `change["trigger_status"]`·`["trigger_id"]`·`stage_ms.trigger`, 그리고 `db.finish_event`. 스트림은 부른 일만 task로(`Session.triggers`), 주입은 await.

- [x] 실패 테스트: `test_event_roundtrip`(finish_event로 고침: 한 번에 셋 다, 기본값이면 NULL), `test_round_location`(`when_end` 뒤 위치는 안 고름, 없으면 None), `test_inject_returns_changes`(가짜 하네스가 요청 하나 받음: 헤더·본문 `event_id`·`location`, 응답과 DB에 `sent`·`trigger_id`, `stage_ms`에 `trigger`), `test_inject_not_called_no_trigger`(요청 0, NULL, `save`는 있고 `trigger` 없음), `test_inject_save_fails_no_trigger`, `test_inject_trigger_failed`(503만 → DB `failed`, `trigger_id` NULL), `test_stream_sends_trigger`(닫힌 뒤 DB `sent`, 본문 `location`이 세션 위치), `test_stream_trigger_off_the_line`(하네스가 0.3초 걸려도 다음 회차 `ask`가 먼저 시작).
- [x] 구현 → `pytest` 전부 통과(121개) → Commit `feat(aom): harness trigger send with retry, fake harness, trigger_status`

### Task 18: 가짜 하네스 실측

- 호스트에서 `python tools/aom/fake_harness.py --port 9000 --mode …`, 컨테이너는 `-e HARNESS_TRIGGER_URL=http://host.docker.internal:9000/harness/v1/triggers` + `aom-pg`. 부르는 장면 하나를 `/aom/v1/inject`로 정상·503·무응답에 한 번씩(+ 503 한 번 뒤 정상). 평가는 한 번에 하나만.
- 볼 것: `aom.events.trigger_status`·`trigger_id`·`stage_ms`, 가짜 하네스가 받은 횟수·간격·본문. 끝나면 `docker rm -f aom-app`.

- [x] 실측 → 결과를 이 절에 적음 → Commit → push origin/aom

결과(2026-11-28, 로컬 amd64 컨테이너 + `aom-pg`, 호스트의 가짜 하네스 9000번. dev 장면 d01(휴강 공지)을 주입으로 경우마다 한 번. 장면마다 `state` 한 줄(안 부름) + `schedule` 사건 한 줄(부름)이 나옴):

| 가짜 하네스 | 받은 요청(첫 요청부터 간격) | `trigger_status` | `trigger_id` | `stage_ms.save` / `trigger` |
| --- | --- | --- | --- | --- |
| `ok` | 202 한 번 | `sent` | `t_1` | 88 / 61 |
| `503`(계속) | 503 네 번 (1.0 · 2.0 · 4.0초 뒤) | `failed` | NULL | 42 / 7064 |
| `hang`(계속) | 무응답 네 번 (6.0 · 7.0 · 9.0초 뒤 = 5초 기다림 + 1·2·4초) | `failed` | NULL | 39 / 27071 |
| `503 --times 1` | 503 → 1.0초 뒤 202 | `sent` | `t_1` | 79 / 1060 |
| `lost --times 1` | 무응답 → 6.0초 뒤 200 duplicate | `duplicate` | `t_1` | 57 / 6058 |
| 안 띄움(연결 거절) | — | `failed` | NULL | 72 / 7072 |

- 여섯 경우 모두 A-8 6.5 표대로. 부르지 않은 `state` 줄은 여섯 번 다 `trigger_status`·`trigger_id` NULL, `stage_ms`에 `save`(34~84ms)만 있고 `trigger` 없음, 가짜 하네스에 요청 없음.
- 본문은 계약 3.4 모양(`type`·`event_id`·`kind`·`category`·`when`·`context`·`current_state`·`reason`·`prompt`·`location`), 헤더 `X-User-Id` = 주입한 `user_id`. `when`은 `2026-11-26T13:01:10.000+09:00`처럼 밀리초·기기 시간대.
- 정상일 때 `save` + `trigger` ≈ 0.15초 → 예산 0.5초(A-8 5.3) 안. 한 번씩만 잰 값이라 분포는 9단계에서. `save`는 호출마다 새 DB 연결 값 포함.
- 컨테이너 대기 메모리 64MiB(5단계와 같음).
- 스트림 쪽(트리거를 처리 줄 밖에서, 닫기 전 기다림)은 `pytest`로만 봤다(`test_stream_sends_trigger`, `test_stream_trigger_off_the_line`). 실제 음성으로는 7~9단계에서.

알려진 문제:
- 하네스가 없거나 죽어 있으면 부른 일마다 `failed`까지 7초(거절)~27초(무응답). 주입은 그만큼 응답이 늦고(평가 도구는 가짜 하네스와 같이), 스트림은 `stop` 뒤 닫힘이 최대 30초 늦는다.
- 지금 배포판에는 8080에 하네스가 없다 → `aom` 브랜치를 main에 합치기 전까지는 상관없지만, 합칠 때 하네스가 아직 없으면 부른 일이 전부 `failed`(7초)로 남는다. 7단계에서 `HARNESS_TRIGGER_URL`을 정한다(하네스 포트 8000 가능성, PR #7 코멘트).
- 글만 바꾼 중복 호출·A4 취소는 그대로 트리거 두 번(위 판단). 7단계에서 선톡이 두 번 나가는지 본다.
- `503`·`400`·`422`·`200`·`202` 밖의 코드(예: 500, 프록시 502)는 다시 보내지 않고 `failed`. 계약 3.2에 없는 코드라 그대로 둠.
- `trigger_status` 값에 CHECK 제약 없음(A-1 2.4 그대로).

6단계 뒤 고친 것(2026-11-28, 사용자 승인):
- **`start` 5초 시간 초과는 `error` 없이 1008로 닫기만 한다**(전에는 `bad_start`). 앱은 `bad_start`를 다시 붙어도 안 고쳐지는 거절로 보고 듣기를 멈춘다. 시간 초과는 망이 잠깐 멈춘 경우라 다시 붙으면 풀린다(PR #7 앱 담당 리뷰). Global Constraints의 `bad_start` 1008은 "첫 메시지가 start가 아니거나 필수 칸 없음"에만 해당. `test_start_timeout`.
- **`eval_call.score()`**: 낱말이 여러 정답에 걸리는 호출을 아직 못 찾은 정답에 붙인다(5단계 t15). `tests/aom/test_eval_call.py`. 5단계 test 표는 그때 도구가 낸 값 그대로 두고, 다음 평가부터 이 집계를 쓴다.

폴더 정리와 DB 연결(2026-11-28, main에 올린 뒤):
- 다른 모듈이 저장소 맨 위에 자기 폴더(`harness/`, `account/`, `vault/`, `computer/`)를 두므로 AOM 것도 이름으로 가린다: `tools/` → `tools/aom/`, 이 계획서 → `docs/aom/plan.md`, 모듈 소개·담당·연결점은 `app/aom/README.md`. 코드는 `app/aom/` 그대로(스타터 이미지 하나에 들어가야 함).
- **DB 연결 하나를 오래 쓴다**(`db.connect`). 호출마다 새 연결이 로컬에서 p50 47ms였다(재사용하면 0.7ms). 사건 하나에 저장 + 고치기로 두 번, 문장마다 한 번(변화 감지 앞)이 붙고 있었다. 쓸 때마다 `SELECT 1`로 살아 있는지 보고 끊겼으면 다시 잇는다(쉬다 끊긴 연결로 저장을 잃으면 트리거도 안 나가므로). 한 번에 한 질의(Lock) — 기기 몇 대 규모 기준. `test_connection_reused`, `test_reconnects_after_drop`. pytest 125개.
- 실측(컨테이너 + 가짜 하네스, dev 장면 4번 주입, 변화 7줄): `save` 34~88ms → **6~26ms**, `trigger` 61ms → 13~37ms(부른 일 4줄, 전부 `sent`). `detect`는 2.1~2.4초로 그대로 — 끝에서 끝 시간의 대부분이고, 줄이려면 지시·출력 길이를 고치고 다시 평가해야 한다(안 함).

속도 향상(2026-11-28, 브랜치 `perf/realtime`, 의도 `realtime-perf`):
- 재는 법: 공개 한국어 음성 15개(Zeroth-Korean test 0~14, CC BY 4.0, 저장소에 넣지 않음)를 1.5초 무음으로 이어 붙인 187초 WAV를 `fake_app.py`로 실제 속도 단독 실행. 회차마다 `round kind=… detect_ms=… e2e_ms=…` 로그(e2e = 발화 끝 프레임을 받은 때 → 판단 끝)를 `tools/aom/bench.py`로 집계. 로컬 amd64 컨테이너 `--cpus 1`. 첫 실행은 흔들려서 뺐다.

| 바꾼 것 | e2e p50 | e2e p95 | 판정 |
| --- | --- | --- | --- |
| 기준선 (2회) | 2.40 / 2.42초 | 4.08 / 2.54초 | |
| 앱 송신 → 변화 감지 → 저장 순서 (3회) | 2.35 / 2.30 / 2.25초 | 2.67 / 2.67 / 2.60초 | 채택. 발화 끝 → 회차 시작 699 → 621~688ms |
| 변화 없음이면 스트림을 바로 닫기 (2회) | 1.54 / 1.56초 | 1.76 / 1.99초 | 채택. 끊은 뒤 다음 호출의 첫 응답은 0.1초 안쪽으로만 늦다 |

- 채택하지 않은 것: **미리 돌리기**(무음 감지 순간의 미확정 전사가 21문장 모두 끝 낱말이 빠져 일치 0, 확정까지 0.21초라 이득도 작다), **연결 주기적 데우기**(300초 쉰 뒤 첫 응답 0.39초 대 0.25초 — 4초는 프로세스 첫 호출 값이었고 그건 뜰 때 데우기가 이미 막는다), **전사문 창 줄이기**(3분 창을 40줄로 가득 채워도 첫 응답 +0.13초), **DB `SELECT 1` 빼기**(save p50 13 → 12.5ms). 프롬프트 캐시는 이미 맞는다(입력 1,337토큰 중 1,074).
- 개입 판단(dev 16장면, 한 번씩): 기준선 정밀도 8/10·재현율 8/8, 바꾼 뒤 7/9·7/8(회차 실패 1). 같은 설정에서도 흔들리던 폭 안이다. 두 변경 모두 LLM 입력·지시는 그대로다.
- 부르는 회차는 그대로다: 첫 글자 0.8~0.9초 + 출력 약 180토큰 1.6초. 위 표는 대부분 변화 없는 회차가 빨라진 값이고, 부르는 회차에는 앞 회차를 덜 기다리는 만큼만 돌아온다.
- **미확정 전사**: `start`에 `"partial": true`인 세션에만 `partial` 메시지(README). 실제 Soniox로 글자가 늘어나는 것을 봤다(`fake_app.py --partial`).

출력 줄이기(2026-11-28, `perf/realtime`):
- 변화 감지 LLM은 판단에 쓰는 다섯 칸(`call`·`kind`·`category`·`what`·`evidence`)만 낸다. 저장·트리거를 바로 하고, **부른 일만** 같은 모델을 한 번 더 불러(`detect.fill`, 트리거와 동시에) `reason`·`who`·`where`·`how`·`why`·`detail`·`current_state`를 채워 같은 `UPDATE`로 고친다. `state`는 `what`이 곧 `current_state`다.
- 바뀌는 것: 트리거 본문의 `context`는 `what`만 차 있고 `current_state`·`reason`·`prompt`는 빈 값이다(하네스 검증은 그대로 통과, `prompt`는 선택 칸). `aom.events` 줄은 부른 일이면 약 2초 뒤 채워지고(채우기 p50 약 2.0초, 실패하면 빈 칸으로 남음), 부르지 않은 사건은 `what`만 남는다. `prompt`는 트리거에 실을 수 없어 더는 만들지 않는다(열은 빈 값) → 평가의 주입 누출률·2,000자 초과율은 뜻이 없어졌다.

| | dev 정밀도 / 재현율 | test 정밀도 / 재현율 / F0.5 | 부르는 회차 detect |
| --- | --- | --- | --- |
| 앞 (13칸) | 7/9 · 7/8 (기준선 8/10 · 8/8) | 0.82 / 0.93 / 0.84 (5단계) | 약 2.4초, test p95 3.5초 |
| 다섯 칸 + 뒤에서 채우기 | 7/8 · 7/8 | 14/16 = 0.88 / 14/15 = 0.93 / 0.89 | dev 1.45~1.67초(8건 중 7건), test p50 1.6초 · p95 2.2초 |

- 한 번씩 잰 값이다. 음성 187초 측정은 e2e p50 1.62초 · p95 2.00초로 앞과 같다(변화 없는 회차는 원래 일찍 끊었다). 채우기 실패 0/24.
- 남은 것: 하네스가 빈 `prompt`·`context`로 선톡 품질이 유지되는지는 실제 하네스로 봐야 한다. main의 `k8s/deployment.yaml`에 `HARNESS_TRIGGER_URL`(`http://harness/harness/v1/triggers`)이 아직 없다.

마무리 측정(2026-11-28, `perf/realtime`):
- **실제 하네스로 1회**(main의 `harness/` 이미지, openai, 가짜 채팅·백엔드, dev d01 주입, `X-User-Id` `u_숫자`): 회차 시작 → 선톡 도착 6.2초 = detect 1.37초 + 트리거 0.07초 + 하네스 턴 4.76초. 빈 `prompt`·`context`로도 202, `outcome=replied`, 선톡 내용 정상("다음 주 수요일(12월 2일) 정규화 수업은 휴강이에요…"). 하네스는 `send_chat`만 불렀다.
- **priority 등급**(`service_tier: "priority"`, `detect.complete` — 판단·채우기 둘 다). 채택. 한 번씩 잰 값이고 단가는 더 비싸다.

| | 음성 187초 detect p50 / p95 | e2e p50 / p95 | dev 정밀도 / 재현율 | dev detect p50 / p95 |
| --- | --- | --- | --- | --- |
| 앞 | 0.96 / 1.55초 | 1.59 / 2.26초 | 8/9 · 8/8 | 1.57 / 2.38초 |
| priority | 0.76 / 0.95초 | 1.39 / 1.63초 | 8/9 · 8/8 | 1.33 / 1.67초 |

- 두 평가 모두 가짜 하네스가 내려가 있어 트리거는 전부 `failed`였다. 판단과 detect 시간은 트리거 앞이라 영향이 없다.

PR #3 리뷰 반영(2026-11-28, `perf/realtime`, 커밋 `e36df82`·`efe24ee`):
- **부르는 기준 두 줄 추가**(`e36df82`): 유저가 자기 일정이 되는지 답한 말(약속 사건으로 부름), 날짜를 돌려 말한 휴강·변경 공지("모레는", "다음 시간은").
- **리뷰 9건**(`efe24ee`): ① `k8s/deployment.yaml`은 main 것을 그대로 쓴다(`HARNESS_TRIGGER_URL`·`INTERNAL_TOKEN`). ② 트리거 본문을 채우기 전에 한 번 만들어 굳힌다 — 503 뒤 다시 보내도 같은 본문(`test_trigger`·`test_inject`). ③ `prompt`를 한 줄 메모(100자 안)로 판단 호출에 되살렸다 — 하네스의 "AOM memo" 블록이 유지된다. ④ 부르지 않은 사건도 나머지 칸을 채운다. ⑥-a·같은 일 막기가 적은 `reason`은 그대로 둔다. ⑤ LLM 입력은 `change`에서 늘 빼서 저장이 실패해도 주입 응답에 실리지 않는다. ⑥ 트리거 결과를 먼저 적고 채운 칸은 두 번째 `UPDATE`로 고친다. ⑦ 미확정 말이 문장 없이 사라지면 빈 `partial`을 보낸다. ⑧ priority 등급은 판단 호출만. ⑨ `aom` 로거의 핸들러는 루트 로깅이 설정되면 찍지 않고 루트에 맡기며(두 번 찍지 않게), 회차 로그는 `AOM_LOG_LEVEL=INFO`일 때만 남는다.
- 남는 계약 차이: 트리거의 `context`는 `what`만, `current_state`·`reason`은 빈 값(약 2초 뒤 `aom.events`에 채움). 팀 문서 `하네스 계약` 3.4 "트리거를 보내는 때"와 `AOM 구현 명세` 2.5 수정 PR로 올렸다.

| | test 정밀도 / 재현율 (24장면 3회 합) | 부르는 회차 detect p50 / p95 |
| --- | --- | --- |
| 리뷰 앞 (`e36df82`, 메모 없음) | 45/55 = 0.82 / 45/45 = 1.00 | 1.33 / 1.55~1.67초 |
| 리뷰 뒤 (`efe24ee`, 메모 한 줄) | 47/58 = 0.81 / 47/48 = 0.98 | 1.46 / 1.65~1.96초 |

- 메모 한 줄 값은 detect p50 +0.13초다. 회차 실패 0. dev 한 번: 8/10 · 8/8.
- 유저 녹음 18장면 2회: 참아야 하는 네 장면(C3~C6)에서 부른 것 0/8. 앞에서 2/2 잘못 부르던 C4("작년에는 이날 쉬었는데 올해는 합니다")도 0/2.
- **실제 하네스로 dev 16장면 한 번씩**(main 병합본 `harness/` 이미지, openai, `INTERNAL_TOKEN`, 가짜 채팅·백엔드, AOM과 같은 DB, 주입):
  - 부른 일 9건(정답 8건 + d15에서 약속과 취소를 따로 부름), 참을 장면 8개에서 부른 것 0. 트리거 9건 모두 `sent`, 하네스 턴 오류 0.
  - 하네스 결과 `replied` 8 · `silent` 1(d13 회의 시간·장소 변경은 하네스가 말하지 않기로 함). 선톡 8건 모두 날짜·시각·내용이 `what`과 맞았다. d15는 약속 선톡 뒤 "취소된 것으로 확인됐어요, 방금 보낸 안내는 무시해 주세요"로 고쳐 말했다.
  - 메모는 9건 모두 실렸고, 하네스는 캘린더·기억·`offline_search`를 스스로 불러 확인했다(d14 "일정이 있었던 것 같은데 기억이 안 난다" → 캘린더·기록을 찾아 답함).
  - 채우기 9/9 성공, 1.9~3.0초.
  - 걸린 시간: 하네스 턴 p50 6.9초(4.1~11.4초), 회차 시작 → 선톡 도착 p50 8.5초(최대 13.1초). 앞의 1회(4.8초)보다 턴이 길다 — 그때는 `send_chat`만 불렀고 이번엔 도구를 1~4개 더 불렀다. AOM 몫(detect + 트리거)은 약 1.5초로 같다.
