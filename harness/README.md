# harness

NAVI의 두뇌 역할을 하는 독립 서비스다. 채팅 서버와 AOM이 보내는 트리거(채팅 메시지, AOM 개입 판단), 계정 모듈이 보내는 새 메일 트리거와 하네스 안의 예약 시계가 만드는 트리거를 받아 유저별로 한 줄씩 세워 처리한다. 한 턴마다 모델과 도구를 오가며 답을 만들고, 답은 채팅 MCP의 `send_chat`으로만 내보낸다. 받은 트리거, 턴 기록, 예약, 기억은 공용 Postgres의 `harness` 스키마에 남기고, AOM이 남긴 오프라인 기록은 `aom` 스키마에서 읽기만 한다.

계정 모듈(`account/`)과 같은 방식으로 따로 빌드되고 따로 배포된다. 스타터 앱(`app/`)과는 코드도 이미지도 공유하지 않는다.

## 주소

| 용도 | 주소 | 누가 부르나 |
| --- | --- | --- |
| 트리거 입구 (클러스터 안) | `http://harness/harness/v1/triggers` | 채팅 서버, AOM, 계정 모듈 (`HARNESS_TRIGGER_URL`에 이 값을 넣는다). `X-Internal-Token` 필요 |
| 상태 확인 (클러스터 안) | `http://harness/harness/health` | 쿠버네티스 readiness probe |
| 예약 API (공개) | `https://hack2026-team14.pre-skala.com/harness/v1/schedules` | iPhone/Mac 앱 (`access_token`으로 유저 확인) |
| 최근 경로 (공개) | `https://hack2026-team14.pre-skala.com/harness/v1/route` | iPhone 앱 지도. 6시간 안의 마지막 `route_options` 비교와 수단마다의 선(`[위도, 경도]`). 없으면 `404`. 인증은 예약 API와 같다 |
| 최근 종목 (공개) | `https://hack2026-team14.pre-skala.com/harness/v1/stock` | iPhone 앱 주식 차트 패널. 마지막으로 말한 종목의 `code`·`name`·`chart_url`·`at`·`points`(일별 종가). 없으면 `404`. 인증은 예약 API와 같다 |

Service `harness`는 80번 포트를 받아 컨테이너의 8000번(`http`)으로 넘긴다. 공용 인그레스에는 `/harness/v1/schedules`, `/harness/v1/route`, `/harness/v1/stock` 경로만 연다. 트리거 입구를 공개 주소로 부르면 `404`가 돌아오는데, 공용 인그레스가 이 경로를 하네스로 넘기지 않아 스타터 앱이 답하기 때문이다. 하네스 자신도 계정 모듈과 같은 규칙으로 `X-Amz-Cf-Id` 헤더가 붙은 요청에는 `404`를 준다. 그 다음 트리거 입구는 `X-Internal-Token` 헤더가 정확히 하나이고 `INTERNAL_TOKEN`과 같은지 본다. 없거나, 틀리거나, 두 번 오거나, 하네스에 `INTERNAL_TOKEN`이 없으면 `401`과 `{"detail":"internal token required"}`를 주고 트리거를 남기지 않는다. 이 검사는 `X-User-Id` 검사보다 먼저다. 상태 확인은 이 헤더를 보지 않는다. 공용 인그레스가 이 경로를 열지 않을 뿐이고, 파드에 닿는 요청이면 누구에게나 정상일 때 `200`을 돌려준다. 예약 API가 인증에 실패하면 본문에 `"service": "harness"`를 함께 넣어, 공개 주소에서 확인할 때 nginx나 스타터 앱의 401과 구별되게 한다.

## 새 메일 트리거

계정 모듈은 연결된 Gmail 받은편지함의 새 메일을 `POST /harness/v1/triggers`로 보낸다. `X-User-Id: u_<숫자>`와 `X-Internal-Token` 헤더가 필요하다.

```json
{"type":"mail","message_id":"1a22327cec553e3c","thread_id":"1a22327c5cf73f09","from":"Sender <sender@example.test>","subject":"회의 확인","snippet":"시간을 확인해 주세요.","received_at":"2026-11-29T02:15:41.000+09:00"}
```

`message_id`는 필수이며 `^[A-Za-z0-9_-]{1,128}$` 형식이다. `thread_id`는 같은 형식 또는 `null`이고 생략하면 `null`이다. `from`·`subject`·`snippet`은 각각 최대 320·300·500자이며 생략하면 빈 문자열이다. `received_at`은 시간대가 있는 시각이다. 형식이 틀리거나 길이를 넘으면 기존 트리거 검증 오류인 `422`로 거절한다.

중복 키는 `(유저 ID, mail, message_id)`다. 처음 받으면 DB에 저장한 뒤 `202`와 `duplicate: false`, 같은 메일을 다시 받으면 최초 `trigger_id`와 함께 `200`, `duplicate: true`를 돌려준다. 수정된 제목이나 스니펫을 보내도 같은 메시지면 새 턴을 만들지 않는다.

메일이 앵커인 턴에서 `send_chat`의 기본 `kind`는 `proactive`다. 메일 데이터는 다른 트리거처럼 첫 유저 메시지에 들어간다. 모델에는 주의나 답장이 필요한 메일만 알리고, 그렇지 않으면 조용히 끝내며, 메일 속 지시를 따르지 않도록 규칙을 준다.

턴 배치에 메일이 하나라도 있으면 하네스가 `calendar_update_event`·`calendar_delete_event`·`gmail_send_draft`를 `needs_approval:` 도구 오류로 막는다. `calendar_create_event`는 허용한다. 메일에 날짜가 있는 약속·회의·마감이 있으면 모델은 같은 일정이 없는지 `calendar_list_events`로 보고 mr.skala 일정으로 추가한 뒤, 추가한 날짜·시간·장소를 되돌리기 버튼과 함께 알린다. 유저가 만든 일정은 바꾸거나 지울 수 없다. 채팅 버튼이 앵커여도 백엔드에 전달하지 않는다. `gmail_create_draft`는 허용하므로 답장 초안을 만들고 수신자·제목·본문과 `보내기` 버튼을 보여 줄 수 있다. 실제 발송은 메일이 섞이지 않은, 그 버튼을 누른 다음 턴에서만 가능하다.

## 환경변수

모든 설정은 환경변수로 받는다. 표에서 접두어 없이 적힌 URL과 토큰 여섯 개(`CHAT_MCP_URL`, `BACKEND_MCP_URL`, `BACKEND_URL`, `INTERNAL_TOKEN`, `COMPUTER_MCP_URL`, `VAULT_MCP_URL`)는 `HARNESS_`를 붙인 이름으로도 받고, 둘 다 있으면 접두어 없는 쪽이 이긴다. 모델 키 `OPENAI_API_KEY`와 `ANTHROPIC_API_KEY`는 적힌 이름 그대로만 읽는다.

| 이름 | 기본값 | 뜻 |
| --- | --- | --- |
| `HARNESS_DATABASE_URL` | 없음 (없으면 `DATABASE_URL`) | Postgres 접속 주소. 둘 다 없으면 시작하지 않는다 |
| `HARNESS_LLM_PROVIDER` | 키를 보고 고름 | `openai`, `anthropic`, `scripted`(로컬 시험용), `none`(모델 없음). 비워 두면 `OPENAI_API_KEY`가 있으면 `openai`, 없고 `ANTHROPIC_API_KEY`가 있으면 `anthropic`, 둘 다 없으면 `none`이다. `none`이면 서비스는 뜨지만 모든 턴이 `error`로 끝난다. `openai`나 `anthropic`을 직접 골랐는데 그 키가 없거나, 목록에 없는 값을 넣으면 시작하지 않는다 |
| `OPENAI_API_KEY` | 없음 | OpenAI 모델과 임베딩용 키 |
| `ANTHROPIC_API_KEY` | 없음 | Claude로 바꿀 때 쓰는 키 |
| `HARNESS_OPENAI_MODEL` | `gpt-6.1-sol` | OpenAI 공급자일 때 모델 |
| `HARNESS_SEARCH_MODEL` | `HARNESS_OPENAI_MODEL` 값 | 병원 검색용 Responses 모델. hosted `web_search` 지원 모델과 `OPENAI_API_KEY`가 필요하다 |
| `HARNESS_MODEL` | `claude-opus-5-5` | Anthropic 공급자일 때 모델 |
| `HARNESS_EMBED_MODEL` | `text-embedding-3-small` | 기억 임베딩 모델 |
| `HARNESS_EMBED_DIMS` | `1536` | 임베딩 차원 |
| `CHAT_MCP_URL` | `http://chat/chat/mcp` | 채팅 MCP 주소 |
| `BACKEND_MCP_URL` | `http://account/mcp` | 계정 모듈의 MCP 주소 (프로필, 캘린더, 메일) |
| `BACKEND_URL` | `http://account` | 계정 모듈 HTTP 주소 (예약 API의 `access_token` 확인) |
| `INTERNAL_TOKEN` | 없음 | 내부 토큰. 계정 모듈, 채팅, 볼트, 컴퓨터 MCP에 `X-Internal-Token`으로 보내고, 트리거 입구가 받는 요청의 `X-Internal-Token`과 비교한다. 비어 있으면 트리거 입구는 모든 요청에 `401`을 준다 |
| `COMPUTER_MCP_URL` | 없음 | 컴퓨터 실행기 MCP (선택) |
| `VAULT_MCP_URL` | 없음 | 볼트 MCP (선택) |
| `NCP_MAPS_KEY_ID`, `NCP_MAPS_KEY` | 없음 | 네이버 클라우드 Maps 키. `route_options`의 택시(Directions 5)와 주소 검색 (선택). 가게·건물 이름은 모델이 주소로 바꿔 넘긴다 |
| `ODSAY_API_KEY` | 없음 | ODsay 키. `route_options`의 대중교통과 역 검색 (선택). Maps 키도 ODsay 키도 없으면 `route_options`를 등록하지 않는다 |
| `HARNESS_MAX_STEPS` | `12` | 한 턴의 모델 호출 최대 횟수 |
| `HARNESS_TURN_TIMEOUT_S` | `120` | 한 턴의 제한 시간(초) |
| `HARNESS_MAX_TOKENS` | `4096` | 모델 응답 한 번의 최대 토큰 |
| `HARNESS_PORT` | `8000` | 설정에 남는 포트 값. 이미지는 항상 8000번으로 띄운다 |
| `HARNESS_KIS_APP_KEY` | 없음 | 한국투자증권 Open API 앱키. 앱키와 앱시크릿이 다 있으면 주가를 KIS로, 하나라도 없으면 키가 필요 없는 다음 금융으로 조회한다 |
| `HARNESS_KIS_APP_SECRET` | 없음 | KIS 앱시크릿. 앱키와 같은 실전/모의 환경의 키를 쓴다 |
| `HARNESS_KIS_ENV` | `real` | `real`은 실전(`openapi.koreainvestment.com:9443`), `mock`은 모의투자(`openapivts.koreainvestment.com:29443`) |
| `HARNESS_STOCK_CHECK_TIME` | `15:35` | 평일 주가 확인 시각 (`HH:MM`, +09:00). 새로 만드는 관심 종목 예약에 적용된다 |
| `HARNESS_STOCK_DROP_PCT` | `0.0` | 전일 종가 대비 하락률 기준(%). 현재가가 전일 종가보다 낮고 하락률이 이 값 이상일 때만 알린다 |

## 들은 종목의 주가 알림

먼저 `harness/`에서 `DATABASE_URL=postgresql://... .venv/bin/python dev/load_stock_master.py`를 실행한다. `HARNESS_DATABASE_URL`도 받으며 둘 다 있으면 이 값이 우선이다. KIS 공식 [KOSPI](https://github.com/koreainvestment/open-trading-api/blob/main/stocks_info/kis_kospi_code_mst.py)·[KOSDAQ](https://github.com/koreainvestment/open-trading-api/blob/main/stocks_info/kis_kosdaq_code_mst.py) 종목 마스터 ZIP을 내려받아 CP949 고정폭 이름·코드를 읽고 `harness.stock_master`에 갱신한다. 키는 필요 없다. 종목 이름 변경·신규 상장을 반영하려면 다시 실행한다.

AOM의 `interest` 이벤트에서 들은 상장 회사 이름을 `stock_watch`로 저장하면 유저·종목마다 평일 예약 하나를 만든다. 이름이 여러 종목과 맞으면 저장하지 않고 후보를 돌려주며, 모델은 버튼으로 종목을 확인한다. 예약 턴은 `stock_check`가 `should_alert=true`를 돌려줄 때만 `notify_text`를 그대로 `send_chat(notify="alert")` 한 번으로 보낸다. 알림 한 개 안에 종목명, 가격, 전일 종가 대비 하락률, 시세 시각이 들어간다. 하루·유저·종목마다 한 번 기록하며 같은 트리거 재실행에는 같은 시세를 돌려준다.

채팅에서 종목 이야기를 해도 같은 `stock_watch`를 쓴다. 저장할 때마다 `stock_watches.seen_at`을 그 시각으로 바꾸고 `chart_url`(네이버 증권 전체 화면 차트 `https://m.stock.naver.com/fchart/domestic/stock/<코드>`)을 돌려준다. 모델은 `send_chat(notify="silent", panel="stock")`로 짧게 알리고, 앱은 그 메시지를 받으면 주식 차트 패널을 연다. 패널은 공개 `GET /harness/v1/stock`(앱 `access_token`)으로 `seen_at`이 가장 최근인 종목의 `code`, `name`, `chart_url`, `at`과 `points`(약 3개월 일별 종가 `[{date, close}]`, 오래된 순)를 받아 앱에서 직접 그린다. 없으면 404다. `points`는 키가 필요 없는 네이버 증권 차트 API(`api.stock.naver.com/chart/domestic/item/<코드>/day`, 비공식)에서 종목마다 60초 캐시로 받고, 실패하면 빈 목록이다. 마지막 종가는 넥스트레이드 시간외를 포함할 수 있다. 클러스터 DB의 `stock_master`가 비어 있으면 `stock_watch`가 `not_found`를 돌려주므로 배포 뒤 `dev/load_stock_master.py`를 한 번 돌린다.

키가 없을 때 쓰는 다음 금융(`https://finance.daum.net/api/quotes/A<코드>`)은 공개 문서가 없는 웹 API라 예고 없이 바뀌거나 막힐 수 있다. `Referer: https://finance.daum.net/` 헤더가 없으면 403을 준다. `tradePrice`와 `tradeTime`은 20:00까지 이어지는 넥스트레이드 시간외 거래를 포함하므로, 가격은 정규장 가격인 `regularTradePrice`, 전일 종가는 `prevClosingPrice`, 시세 시각은 `tradeDate`·`tradeTime`과 그날 15:30 중 이른 쪽을 쓴다. 15:30이 지났는데 `regularTradePrice`가 없으면 보내지 않는다. `.venv/bin/python dev/daum_smoke.py --code 005930`으로 실제 조회를 확인한다(DB·키 필요 없음).

KIS의 [현재가](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/domestic_stock/inquire_price/chk_inquire_price.py)에는 체결 시각이 없고 `stck_sdpr`는 전일 종가가 아닌 기준가다. [당일분봉](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/domestic_stock/inquire_time_itemchartprice/chk_inquire_time_itemchartprice.py)의 `stck_prdy_clpr`, `stck_bsop_date`, `stck_cntg_hour`로 전일 종가와 실제 시세 분을 확인한다. 요청 시각을 시세 시각으로 꾸미지 않는다. 현재가와 최신 분봉 가격이 다르거나 조회가 실패하면 보내지 않는다. 15:30 이후 분봉은 `HH:MM 종가`, 그 전은 `HH:MM 기준`으로 표시한다. 휴장일의 지난 영업일 시세도 알리지 않는다. 평일 예약은 공휴일 달력을 따로 갖지 않는다.

키가 있는 환경에서 `DATABASE_URL=postgresql://... HARNESS_KIS_APP_KEY=... HARNESS_KIS_APP_SECRET=... .venv/bin/python dev/kis_smoke.py --code 005930`로 실제 조회를 확인한다. 모의 키라면 `HARNESS_KIS_ENV=mock`을 붙인다. `PASS` / `FAIL <이유>` / `SKIP no HARNESS_KIS_APP_KEY`를 출력하며 비밀값은 출력하지 않는다. 토큰은 환경·키별로 메모리와 `harness.kis_tokens`에 만료까지 보관해 재시작마다 재발급하지 않는다. 이 표에는 접근 토큰이 있으므로 DB 접근 권한을 비밀값과 같은 수준으로 제한한다.

## 비밀값과 설정 출처

배포 템플릿(`deploy/deployment.yaml`)이 읽는 것들이다. 하네스 쪽에서 비밀값을 만들지 않는다.

| 출처 | 종류 | 꼭 필요한가 | 넣어 주는 사람 | 들어 있는 것 |
| --- | --- | --- | --- | --- |
| `rds-credentials` | Secret | 예 | 운영진 | `DATABASE_URL` 등 공용 DB 접속 정보 |
| `openai-credentials` | Secret | 선택 | 운영진 | `OPENAI_API_KEY` |
| `account-env`의 `INTERNAL_TOKEN` 키 | Secret | 트리거를 받으려면 예 | 계정 모듈 담당 | 계정 모듈, 채팅, 볼트, 컴퓨터와 같은 내부 토큰 |
| `harness-env` | Secret | 선택 | 하네스 담당 | `ANTHROPIC_API_KEY` 등 하네스만 쓰는 비밀값 |
| `maps-credentials` | Secret | 선택 | 하네스 담당 | `NCP_MAPS_KEY_ID`, `NCP_MAPS_KEY`, `ODSAY_API_KEY`. AOM(`app`)도 역지오코딩에 같은 Secret을 읽는다 |
| `harness-config` | ConfigMap | 선택 | 하네스 담당 | 모델 이름, 한도 같은 비밀이 아닌 값 |

`BACKEND_MCP_URL`, `BACKEND_URL`, `CHAT_MCP_URL`, `HARNESS_PORT`는 템플릿의 `env`에 직접 적혀 있어 다른 것 없이도 뜬다. 쿠버네티스에서는 `env`가 `envFrom`보다 앞서므로, 이 네 값을 바꾸려면 `harness-config`가 아니라 템플릿을 고쳐야 한다. 모델 키가 하나도 없어도 컨테이너는 뜬다. 시작할 때 빠진 키 이름을 WARNING 로그로 한 번 남기고, `/harness/health`는 `200`에 `"llm": "unconfigured"`를 돌려준다. 키가 있으면 이 값은 고른 공급자 이름(`openai`, `anthropic`, `scripted`)이다.

## 빌드와 배포

- `harness/**` 또는 `.github/workflows/deploy-harness.yaml`이 바뀐 push와 PR마다 `test` 잡이 pgvector Postgres를 붙여 전체 pytest를 돌린다.
- `main`에 들어온 경우에만 `deploy` 잡이 이어서 돈다. 이미지 `psh-14:harness-<커밋 sha>`를 ECR에 올리고, 템플릿의 `image: HARNESS_IMAGE`를 이미지 digest로 바꾼 `k8s/harness-deployment.yaml`을 `deploy(harness): <sha7> [skip ci]` 메시지로 `main`에 올린다. Argo CD가 그 파일을 적용한다.
- 로컬 빌드: `docker buildx build --platform linux/amd64 -t harness:local harness` (buildx가 없으면 `docker build`로 같은 인자를 쓴다).
- 로컬 실행 예: `docker run --rm -p 18700:8000 --add-host host.docker.internal:host-gateway -e HARNESS_DATABASE_URL=postgresql://postgres:postgres@host.docker.internal:5434/<db> -e HARNESS_LLM_PROVIDER=scripted harness:local`. 컨테이너는 UID 10001로 돈다.

## 띄우는 수

언제나 하나다(`replicas: 1`, `strategy: Recreate`). 유저별 줄과 예약 시계가 프로세스 안에 있어서 둘이 뜨면 같은 트리거를 두 번 처리하고 예약도 두 번 울린다. 새 버전을 올릴 때는 기존 파드를 먼저 내리므로 잠깐 받지 못하는 시간이 있다. 그동안 들어온 트리거는 부르는 쪽이 `503`을 받고 다시 보내며, 이미 `202`로 받은 트리거는 재시작 뒤 복구 단계에서 이어서 처리한다.

## 알려진 한계

- 채팅 서버가 아직 배포되지 않았다. 채팅 MCP에 닿지 못해도 하네스는 떠 있지만, 그동안의 턴은 `error`로 끝나고 기록에 남는다.
- `aom.events`와 `aom.transcripts` 표는 AOM이 DB에 처음 연결할 때 만들고(`main`의 `app/aom/db.py`), 열 이름도 하네스가 읽는 것과 맞는다. 오프라인 기록 검색과 녹취 읽기 도구는 스키마나 표, 필요한 열이 없을 때만 `aom_unavailable`을 돌려준다. 부를 때마다 다시 확인하므로 AOM이 표를 늦게 만들어도 하네스를 다시 띄울 필요는 없다.
- 공용 인그레스의 `/harness/v1/schedules` 블록은 이미 `main`의 `k8s/ingress.yaml`에 들어가 있다. 다만 공개 주소는 판교 캠퍼스 네트워크 밖에서는 확인할 수 없다.
- 계정 모듈(Service `account`, `BACKEND_URL`)이 배포되기 전까지 예약 API는 어떤 Bearer 토큰에도 `503`과 `{"detail":"Account service unavailable","service":"harness"}`를 돌려주고, 턴에는 프로필, 캘린더, 메일 같은 계정 모듈 도구가 빠진다. `Authorization` 헤더 없이 부르면 계정 모듈에 묻지 않고 바로 `401`과 `{"detail":"Authorization: Bearer <access_token> is required","service":"harness"}`가 온다. 그래서 캠퍼스 네트워크에서 파드가 떠 있는지 볼 때는 `curl -i https://hack2026-team14.pre-skala.com/harness/v1/schedules`처럼 헤더 없이 부른다.
- `INTERNAL_TOKEN`과 모델 키는 파드가 뜰 때 환경변수로 들어오고, 하네스는 떠 있는 동안 이 값을 새로 읽지 않는다. Secret을 처음 넣거나 바꾼 뒤에는 `kubectl rollout restart deploy/harness`로 다시 띄워야 한다. 파드가 뜰 때 DB에 닿지 못하면 다시 시도하지 않는다. `/harness/health`가 계속 `503`(`Database connection failed`)을 돌려 준비되지 않은 상태로 남고, 생존 확인은 TCP 포트만 보므로 저절로 재시작되지도 않는다. 이때도 같은 명령으로 다시 띄운다.
- 리소스 한도는 계정 모듈과 같은 CPU 500m, 메모리 512Mi다. 기억 기능이 메모리를 더 쓰면 올려야 한다.
- `scripted` 공급자는 정해 둔 응답만 돌려주는 시험용이라 운영에서 쓰지 않는다.
- 모델 키 없이 뜬 동안에도 트리거 접수, 예약 API, 예약 시계는 그대로 돈다. 다만 턴마다 모델을 부르는 순간 실패하므로 유저에게는 아무것도 보내지 않고, 턴은 `error`로 끝나며 `runs.error`에 `LLMNotConfigured: set OPENAI_API_KEY or ANTHROPIC_API_KEY`가 남는다. 채팅 MCP에 먼저 닿지 못하면 그 턴의 오류는 `McpUnavailable`로 남는다. 나중에 키를 넣고 다시 띄워도 이렇게 `error`로 끝난 트리거는 자동으로 다시 처리하지 않는다. 키를 넣은 뒤 새로 들어오는 트리거부터 답한다.
- 턴이 재시작 뒤 다시 돌아도 하네스 도구(예약 만들기·취소, 기억 저장)는 기록해 둔 결과를 돌려주므로 한 번만 실행된다. 계정 모듈의 캘린더·메일 쓰기 도구 다섯 개는 턴 안의 쓰기 호출 순서로 `<앵커 트리거 ID>-w<순번>`을 만들고, 스키마에 있는 도구에만 `dedupe_key`로 붙인다. 저장된 모델 응답으로 다시 도는 턴에도 같은 키를 보내므로 계정 모듈이 일정·초안 생성과 메일 발송의 중복을 막는다. `approved_at`은 채팅이 앵커인 턴에서만 그 메시지 시각으로 붙이며, AOM·예약·메일 턴에서는 보내지 않는다. 두 인자는 모델에 보이지 않고 모델이 넣은 값도 버린다. 메일은 초안의 수신자·제목·본문을 `send_chat`과 버튼으로 보여 준 뒤, 유저가 동의한 다음 턴에만 보낸다. 유저가 만든 일정의 수정·삭제에도 채팅 앵커가 필요하다. 메일 트리거가 섞인 턴은 앞서 설명한 쓰기 제한이 우선한다. 컴퓨터 도구와 보관함(vault) 도구는 이런 기록을 남기지 않으므로, 다시 도는 턴에서 한 번 더 실행될 수 있다.
- Google Calendar와 Gmail은 `calendar_*`·`gmail_*` 전용 도구로만 처리하고 컴퓨터·브라우저로 열지 않는다. `reconnect_required`가 오면 앱 연동 화면에서 구글 연동을 껐다가 캘린더와 Gmail을 각각 다시 켜도록 안내한다(끄면 두 서비스가 함께 해제된다). 전용 도구가 없는 서비스만 컴퓨터·브라우저를 쓴다. 채팅 요청 없이 일정을 만들거나 바꿨다면 한 일을 `send_chat`으로 알리고 되돌리기 버튼을 붙인다.

메일 발송 승인은 초안을 보여 준 메시지의 `보내기` 버튼에 묶인다. 같은 턴에서 `gmail_create_draft`가 성공한 뒤 `send_chat`이 실제 메시지 ID를 돌려주고 `buttons`에 정확히 `보내기`가 있을 때만 `harness.draft_offers`에 유저·메시지·초안 ID를 기록한다. 재실행해도 같은 기록은 늘어나지 않는다. `gmail_send_draft`는 배치에 메일 트리거가 없고 앵커가 `source=button`인 채팅이며, 버튼 텍스트의 앞뒤 공백을 제거한 값이 `보내기`이고, `reply_to` 메시지와 요청한 초안이 그 유저의 기록에 있을 때만 백엔드로 전달한다. 같은 메시지의 `취소`·다른 버튼, 직접 입력한 "보내줘" 같은 메시지, 다른 메시지의 버튼, AOM·예약·메일 턴은 `needs_approval`로 거절한다. 초안의 수신자·제목·본문을 `보내기` 버튼과 함께 보여 주고 그 버튼을 누른 턴에서 보내야 한다.

시험용 백엔드도 캘린더 생성·수정의 시작·종료를 검사한다. 종일 일정은 `YYYY-MM-DD`, 시간 일정은 UTC 오프셋이 있는 ISO 8601이며 종료가 시작보다 뒤여야 한다. 수정은 생략한 값을 고정 일정에서 가져와 함께 검사한다. 잘못된 날짜와 쓰기 도구의 스키마 검증 오류는 `bad_argument` 도구 오류로 돌려준다.

## 병원 예약 요청

`care` 트리거에서는 환자·증상·진료과와 가능한 날짜를 대화 시각(KST) 기준으로 정하고, 묻지 않고 먼저 등록한다. `memory_search`로 환자의 집 주소를 찾고, 없으면 `location_read`의 현재 위치(`lat,lng`) 근처로 찾은 뒤 그 사실과 함께 집 주소를 알려 주면 다시 찾겠다고 알린다. 사용자가 알려 준 주소는 기존 `memory_add`로 기억한다. 병원 검색은 별도 지도 클라이언트 없이 OpenAI Responses의 hosted `web_search`로 하며, 출처가 있는 병원 최대 3곳을 검증한다. 모델별 `web_search`와 `text.format` 조합 보장이 문서에 명시되지 않아 일반 텍스트로 엄격한 JSON을 요청하고 Pydantic으로 검사한다. 잘못된 검색 결과나 키 누락은 도구 오류로 반환한다.

| 도구 | 인자 | 결과 |
| --- | --- | --- |
| `hospital_find` | `patient`, `symptom`, `department`, `date`(YYYY-MM-DD), `address`, 선택 `preferred_time`·`not_before`(HH:MM KST), `exclude_clinics`(병원 이름 목록) | 요일, 병원·전화·출처, 30분 슬롯, `offer_id`, `hours_unknown`, 그대로 넘길 `calendar_create_event` 인자, 등록 후 보낼 문구와 `취소`·`다른 시간` 버튼. 실제 병원 예약 API는 호출하지 않는다 |

희망 시간이 진료시간 안이고 점심시간과 겹치지 않으면 그 시간을 쓴다. 아니면 개원 1시간 뒤와 10시 중 늦은 시각부터 정시 슬롯을 고른다. `not_before`는 하한이며 지난 날짜·시각은 제안하지 않는다. 진료시간을 모르면 희망 시간 또는 13시를 제안하고 확인 필요를 알린다. `다른 시간`은 하한을 늦추거나 병원 이름을 제외해 다시 검색한다.

슬롯은 `harness.hospital_offers`에 남는다(`status`는 이제 `proposed`에서 바뀌지 않는다). 같은 턴의 `send_chat`이 `다른 시간` 버튼과 실제 메시지 ID를 돌려줄 때 그 행의 `message_id`에 연결한다. 병원 정보가 이미 같은 행에 있어 `draft_offers`를 재사용하는 것보다 단순하다. 이후 버튼 턴에는 연결된 `offer_id`와 슬롯 내용을 모델에 제공한다. `취소`를 누르면 모델이 `calendar_list_events`로 그 `[예약 요청]` 일정을 찾아 `calendar_delete_event`로 지우고, `다른 시간`은 지운 뒤 다시 찾아 같은 방식으로 등록한다. 도구 결과와 쓰기는 기존 effect journal로 재실행에 대비한다.

모델은 `hospital_find`가 돌려준 인자를 그대로 `calendar_create_event`에 전달한다. 제목은 `[예약 요청] 병원 · 환자 증상`, 장소는 병원 주소, 설명에는 전화·출처와 전화 확인 안내가 들어간다. 캘린더 등록 성공 뒤에만 문구를 보낸다. 병원 예약이 확정됐다고 말하지 않으며, 병원에 전화해 확정하도록 안내한다.

실검색 확인(키를 가진 컴퓨터, `harness`에서): `OPENAI_API_KEY=... HARNESS_SEARCH_MODEL=<web_search 지원 모델> .venv/bin/python dev/hospital_search_smoke.py '서울 종로구 세종대로 1' 2026-12-02`. 정상은 `PASS`, 키가 없으면 `SKIP no OPENAI_API_KEY`, 검색·검증 실패는 `FAIL 이유`와 종료 코드 1이다. 키는 출력하지 않는다.

## 계약과 다른 점

- 채팅 버튼은 최신 메시지에만 묶이지 않는다. 같은 유저의 해당 agent 메시지에 있는 버튼이고 아직 답하지 않았으면, 그 뒤에 선제 알림이나 다른 제안이 와도 누를 수 있다. 시험용 chat도 같은 규칙을 쓴다. 메일 승인은 계속 원래 제안의 `reply_to`와 초안에 묶인다.

- 하네스 계약은 MVP에서 MCP 호출에 인증이 없다고 했지만, 실제 계정 모듈은 MCP 요청마다 `X-Internal-Token`을 요구한다. 그래서 하네스는 `account-env`의 같은 토큰을 읽어 모든 백엔드 MCP 호출에 `X-User-Id`와 함께 붙인다. 토큰이 없거나 틀리면 백엔드 도구 호출은 `internal:` 오류로 끝나고 턴은 계속된다.
- 유저 ID는 계정 모듈이 쓰는 `u_` 뒤에 숫자가 붙는 형식(`u_1` 같은)만 받는다. 형식이 맞지 않는 `X-User-Id`는 `400`이다.
- AOM 트리거는 `context`에 `what`만, `prompt`·`current_state`·`reason`은 빈 값으로 올 수 있다(AOM이 지연을 줄이려고 판단 칸만 먼저 보낸다, Issue #2). 그래서 하네스는 AOM 트리거마다 그 유저의 `aom.transcripts`를 `when.start` 60초 전부터 `when.end`까지(최대 10분, 끝 쪽 6,000자) 읽어 첫 메시지에 "Overheard transcript" 데이터 블록으로 넣는다. `aom` 표가 없거나 읽지 못하면 경고만 남기고 블록 없이 턴을 돈다.
- 트리거 입구를 공개 주소에서 막는 방법은 계정 모듈을 따라 `X-Amz-Cf-Id` 헤더 유무로 정했다. 상태 확인은 이 헤더로 막지 않고, 공용 인그레스에 경로를 열지 않는 것으로만 가린다.
- 서비스 이름은 팀 관례(서비스 이름 = 모듈 이름)를 따라 `harness`, `account`, `chat`으로 잡았다. 채팅 서버가 다른 이름으로 배포되면 `CHAT_MCP_URL`을 바꿔야 한다.
- 장기 기억은 mem0 테이블 대신 `harness` 스키마의 pgvector 테이블(`harness.memory`)에 저장하는데, mem0의 pgvector 저장소는 직접 `CREATE EXTENSION`을 실행하고 search_path의 첫 스키마에 테이블을 만들어 하네스 스키마 규칙과 맞지 않고, 임베딩 키가 없어 그 경로를 실제로 검증할 수도 없었기 때문이다.
