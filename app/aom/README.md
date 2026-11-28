# AOM (Always-On Memory 입력 모듈)

담당: 이수찬 (AOM 설계·구현·평가). 이 폴더와 아래 "AOM 파일"은 담당과 상의한 뒤 고친다.

앱 음성·위치를 웹소켓으로 받아 전사 → 변화 감지 → 개입 판단 → `aom.events` 저장 → 하네스 트리거까지 한다.
스타터 앱(`app/main.py`) 안에 `APIRouter` 하나로 들어가 있다(이미지·Deployment 하나).

## AOM 파일

| 위치 | 내용 |
| --- | --- |
| `app/aom/` | 모듈 코드. `routes.py`(입구·세션), `stt.py`·`vad.py`(Soniox, 무음 감지), `detect.py`(거르개·LLM 판단 호출·MVP 기준·부른 일 칸 채우기), `trigger.py`(하네스 트리거), `db.py`(`aom` 스키마), `session.py`(바이트 시계) |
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
- **트리거 본문은 판단 칸만**: 빨리 보내려고 `context`는 `what`만 채우고 `who`·`where`·`how`·`why`·`detail`과 `current_state`는 빈 값으로 보낸다. `reason`은 판정 사유 한 문장으로 채워 보낸다(`detect.VERDICTS`: 부르는 사유 4, 참는 사유 8. 모델이 출력 맨 앞에 고른 사유에서 부를지를 코드가 정한다). 한 말에 두 건(휴강 + 과제 마감)이 있으면 한 사건으로 묶어 `what`과 `prompt`에 모두 적는다. `prompt`는 한 줄 메모(100자 안)로 실어 보낸다(하네스가 "AOM memo"로 턴에 넣는다). 빈 칸은 약 2초 뒤 `aom.events` 같은 줄에 채워진다(부르지 않은 일도 채운다, 실패하면 빈 값). 다시 보낼 때도 처음과 같은 본문이고, `trigger_status`는 채우기를 기다리지 않고 먼저 적는다. 자세한 말은 `when` 구간의 `aom.transcripts`에 있다.
- **호명 ("나비야")**: 문장에 비서 이름을 부르는 말(`detect.WAKE`: 나비야·내비야·navi야 등)이 있으면 판단 LLM을 거치지 않고 바로 저장하고 트리거를 보낸다(`kind = event`, `category = other`, `what = "호명: <이름을 뺀 말>"`, `reason = "호명"`, `prompt`는 고정 메모). 이름만 부르고 끊기면 8초 안의 다음 문장을 시킨 말로 본다. 화자가 유저인지는 가리지 않는다. 메모에 그렇게 적어 보내므로, 남이 부른 명령을 따를지는 하네스가 정한다.
- **이동 (위치만으로)**: 말이 없어도 `location`만으로 상태 변화를 낸다. 코드가 위치 기록으로 이동 분류(머묾·걷는 속도·탈것 속도)를 가르고(`detect.Detector.moved`), 분류가 바뀔 때만 판단 LLM을 한 번 돌린다(머물던 자리를 떠남, 탈것을 탐, 내림, 한자리에 머물기 시작함). 위치 점마다 돌리지 않는다. 세션 첫 위치 보정 같은 먼 점프, 튄 점 하나, `accuracy_m`이 100m를 넘는 점은 이동으로 보지 않는다. LLM에는 `이동:` 한 줄(분류, 거리, 속도, 30초마다 간 거리, 머문 시간)을 주고 이름("탈것으로 이동 중")만 붙이게 한다. 결과는 `kind = state`이고 `what`·`current_state`에 지금의 이동, `prompt`에 거리·속도·머문 시간이 실린다. 집·약속을 아는 것은 하네스라 알릴지는 하네스가 정한다. 주입 입구의 `track`(위치 목록)으로 음성 없이 시험할 수 있다.
- **앱**: 웹소켓으로 `ready`·`transcript`·`state`·`error`를 보낸다.
- **앱 (선택) 미확정 전사**: `start`에 `"partial": true`를 넣은 세션에만 `{"type": "partial", "text": "..."}`를 보낸다(기본 꺼짐).
  `text`는 아직 `transcript`로 나가지 않은 말 전체이고 바뀔 때마다 다시 온다. 같은 말의 `transcript`가 오면 앱은 `partial` 표시를 지우고 그것으로 바꾼다. `text`가 빈 값이면(미확정 말이 문장 없이 사라짐) 표시를 지운다. 저장하지 않으며 시각·화자는 없다.

## 환경변수

`DATABASE_URL`(필수), `AOM_WS_TOKEN`(필수), `HARNESS_TRIGGER_URL`(선택), `INTERNAL_TOKEN`(하네스 트리거 헤더 `X-Internal-Token`, 클러스터에서는 Secret `account-env`), `SONIOX_API_KEY`·`OPENAI_API_KEY`(없으면 `aom.config`에서 읽음), `AOM_LOG_LEVEL`(기본 `WARNING`. 회차 지연 로그를 `tools/aom/bench.py`로 잴 때만 `INFO`).

## 시험

```
DATABASE_URL=postgresql://postgres:pg@localhost:55432/postgres pytest
python tools/aom/fake_harness.py --port 9000        # 가짜 하네스
python tools/aom/eval_call.py tools/aom/scenes_call.json --split dev --url http://localhost:8080
```

같은 일은 30분 안에 다시 부르지 않는다(유저별). 리허설을 같은 계정으로 되풀이하면 두 번째부터 조용하니 계정을 바꾸거나 30분 뒤에 한다.
`eval_call.py --split adlib`은 시연 애드립 15장면이다. 지시문을 고치면 dev·test·adlib을 한 번씩 돌려 본다(가짜 하네스를 띄우고, 두 평가를 동시에 돌리지 않는다).

알려진 문제와 남은 일은 `docs/aom/plan.md` 6단계 절 끝.
