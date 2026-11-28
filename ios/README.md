# NAVI iPhone

앱은 iPhone의 채팅을 서버와 동기화합니다. 사용자가 권한을 허용하면 마이크와 위치를 각각 켜거나 끌 수 있습니다.

## 준비와 설치

Xcode 26.6과 iOS 플랫폼 지원, XcodeGen 2.49.0, iOS 26 이상 iPhone이 필요합니다. 개발용 Apple 계정과 페어링은 Xcode에서 미리 준비합니다.

1. `ios/`에서 `cp Local.example.xcconfig Local.xcconfig`를 실행합니다. 이미 로컬 설정이 있으면 그 파일을 사용합니다.
2. `DEVELOPMENT_TEAM`에 개발 팀을 적습니다. 팀을 확인하려면 기기를 대상으로 한 번 빌드한 뒤 `defaults read com.apple.dt.xcodebuild IDEProvisioningTeamByIdentifier`에서 `teamID`를 확인합니다. 기본 번들 ID는 `com.agentica.mrskala`입니다.
3. `xcrun devicectl list devices`에서 설치 대상의 CoreDevice ID를 확인합니다. `xcodebuild -showdestinations`가 같은 기기에 다른 ID를 표시하면 빌드에는 Xcode에 표시된 ID를 사용합니다.
4. iCloud Drive 안의 작업 공간에서는 `build`, `build-sim`, `build-sim-chaos`, `results`를 iCloud 밖에 만든 전용 폴더에 연결합니다. iCloud 안에서 만들어진 번들에는 코드 서명을 막는 Finder 메타데이터가 붙을 수 있습니다.

```sh
xcodegen generate
xcodebuild -project MrSkala.xcodeproj -scheme MrSkala -configuration Debug \
  -destination "platform=iOS,id=${XCODE_DEVICE_ID}" -allowProvisioningUpdates \
  -allowProvisioningDeviceRegistration -derivedDataPath build
codesign --verify --deep --strict build/Build/Products/Debug-iphoneos/MrSkala.app
xcrun devicectl device install app --device "${CORE_DEVICE_ID}" build/Build/Products/Debug-iphoneos/MrSkala.app
xcrun devicectl device process launch --device "${CORE_DEVICE_ID}" com.agentica.mrskala
```

폰의 잠금을 푼 상태에서 설치합니다. 첫 실행에서 개발자 신뢰가 필요하면 iPhone의 설정 > 일반 > VPN 및 기기 관리에서 개발자를 신뢰한 뒤 다시 엽니다.

## 서버 설정

`Local.example.xcconfig`의 기본값은 팀 공개 주소 `hack2026-team14.pre-skala.com`(HTTPS·WSS)입니다. 이 한 주소 아래에서 계정은 `/api/*`, 예약은 `/harness/v1/schedules`, AOM은 `/aom/v1/stream`, 채팅은 `/chat/v1/*`로 갈립니다. `SKALA_HOST`가 비어도 앱은 같은 공개 주소를 씁니다. `APP_TOKEN`은 `main`의 `k8s/deployment.yaml`에 있는 `AOM_WS_TOKEN`과 같은 값이고, AOM `start.token`과 채팅의 `X-App-Token`에 쓰입니다. 볼트(`/vault/v1`)와 워크스페이스(`/workspace/v1`)도 같은 공개 주소에 있어 `VAULT_HOST`, `WORKSPACE_HOST`도 이 주소를 씁니다. 비우면 화면에 설정 없음이 표시됩니다.

아래 가짜 상대로 시험할 때만 `Local.xcconfig`의 값을 바꿉니다. 프로토콜 없이 호스트와 포트만 넣습니다. 로컬 개발에서 `SKALA_SECURE = NO`면 HTTP와 WS를 쓰고, 나머지 값에서는 HTTPS와 WSS를 씁니다. 실기기는 `ipconfig getifaddr en0`로 확인한 Mac LAN 주소를 사용합니다. 시뮬레이터는 `127.0.0.1`을 사용합니다.

| 포트 | 상대 | 로컬 설정 |
| --- | --- | --- |
| 8000 | 공유 채팅 서버 | `CHAT_HOST` |
| 8002 | 가짜 백엔드·하네스·AOM·채팅 | `SKALA_HOST` |
| 8003 | 가짜 개인정보 볼트 | `VAULT_HOST` |
| 8004 | 가짜 워크스페이스 | 9단계 |
| 7900 | 워크스페이스 시험용 VNC | 9단계 |
| 8010 | Mac 앱의 응답 시험 | 데스크톱 전용 |
| 8012 | iPhone 앱의 응답 시험 | 7단계 |

`BACKEND_HOST`, `AOM_HOST`, `HARNESS_HOST`는 상대를 따로 지정할 때만 적습니다. `VAULT_HOST`가 비면 볼트가 설정 없음으로 표시됩니다. 가짜 상대와 로컬 채팅은 `APP_TOKEN` 환경변수를 주지 않으면 토큰을 확인하지 않으므로 기본값을 그대로 둬도 됩니다. 평소에는 `CHAT_POLL_SECONDS`도 비웁니다. 초 값을 주면 채팅은 웹소켓 대신 그 간격으로 기록을 읽습니다.

공유 시험에서는 오케스트레이터가 공유 채팅을, 도구 담당이 가짜 상대를 띄웁니다. 별도 환경에서는 `ios/`에서 `uv run tools/fake_peers.py`를 시작하고, 이어서 `uv run tools/fake_vault.py`를 시작합니다. 로컬 채팅은 `chat/`에서 `docker compose up -d`로 DB를 띄운 뒤 그 DB의 `DATABASE_URL`을 설정하고 `uv run uvicorn app.main:app --host 0.0.0.0 --port 8000`으로 실행합니다.

```sh
cd ../chat
uv run python tools/say.py http://127.0.0.1:8000 u_1 "작업을 계속할까요?" --buttons 네 아니요 --kind proactive --notify alert
```

## 테스트와 화면

`ios/Core`에서 `swift test`를 실행합니다. 기기에서 실행하는 시험과 별개입니다.

화면을 촬영할 때는 iPhone 17 Pro(iOS 26.5)에 시뮬레이터용 앱을 설치합니다. 빌드 대상과 설정은 다음과 같습니다.

```sh
xcodebuild -project MrSkala.xcodeproj -scheme MrSkala -configuration Debug \
  -destination 'platform=iOS Simulator,name=iPhone 17,OS=26.5' -derivedDataPath build-sim \
  SKALA_HOST=127.0.0.1:8002 SKALA_SECURE=NO CHAT_HOST= AOM_HOST= BACKEND_HOST= \
  HARNESS_HOST= CHAT_POLL_SECONDS= VAULT_HOST=127.0.0.1:8003 build
xcrun simctl bootstatus "${SHOTS_DEVICE_ID}" -b
xcrun simctl install "${SHOTS_DEVICE_ID}" build-sim/Build/Products/Debug-iphonesimulator/MrSkala.app
xcrun simctl status_bar "${SHOTS_DEVICE_ID}" override --time 9:41 --dataNetwork wifi \
  --wifiMode active --wifiBars 3 --cellularMode active --cellularBars 4 --batteryState charging --batteryLevel 100
xcrun simctl ui "${SHOTS_DEVICE_ID}" appearance light
xcrun simctl ui "${SHOTS_DEVICE_ID}" content_size large
xcrun simctl ui "${SHOTS_DEVICE_ID}" increase_contrast disabled
xcrun simctl launch --terminate-running-process "${SHOTS_DEVICE_ID}" com.agentica.mrskala \
  -state chat-messages -AppleLanguages '(ko)' -AppleLocale ko_KR
sleep 3
mkdir -p shots
xcrun simctl io "${SHOTS_DEVICE_ID}" screenshot shots/ios-chat-messages-light.png
```

`ShotState.swift`에 모든 촬영 상태 이름이 있습니다. 예를 들어 `login`, `login-error`, `chat-firstrun`, `chat-empty`, `chat-messages`, `chat-replies`, `chat-sending`, `chat-error`, `drawer`, `listen-mic-off`, `listen-gps-off`, `listen-both-off`, `listen-nomic`, `listen-noloc`, `listen-rejected`, `listen-interrupted`, `listen-none`, `panel-workspace-notconfigured`, `panel-stock`이 있습니다. 서랍 화면은 `settings`·`settings-proactive`·`profile`·`profile-failed`·`vault-*`·`integrations`·`integrations-connected`·`schedules*`·`account`를 사용합니다.

`panel-location`은 내 위치 패널을 엽니다. 지도는 촬영 모드에서도 실제 MapKit을 사용하므로 `simctl privacy <기기 ID> grant location <번들 ID>`와 `simctl location <기기 ID> set 37.4979,127.0276`으로 권한과 위치를 지정한 뒤 `-state panel-location`으로 실행합니다.

`panel-location-route`는 서버 요청 없이 강남역에서 삼성역까지 테헤란로를 따라가는 추천 경로와 목적지 핀을 표시합니다. 위와 같은 위치 설정 후 `-state panel-location-route`로 실행합니다.

다크는 `appearance dark`, 글자 확대는 `content_size extra-extra-large`, 대비 높이기는 `increase_contrast enabled`로 지정합니다. 한국어 실행 인자와 3초 대기는 모든 변형에 같습니다. 촬영 모드는 서버에 연결하지 않으며 샘플 값만 표시합니다.

## 무작위 입력과 UI 조작 시험

`ios/Core`에서 검사합니다.

```sh
swift test
swift test --filter Fuzz
swift test --sanitize=address
swift test --sanitize=thread
FUZZ_SCALE=20 swift test --sanitize=thread --filter F8
```

`FUZZ_SEED`는 입력 순서를 고정하고 `FUZZ_SCALE`은 기본 반복 횟수의 배수입니다. 중간에 종료된 경우 `FUZZ_TRACE=1`로 재실행해 마지막 케이스 씨앗을 읽고 `FUZZ_ONE`에 전달합니다.

가짜 채팅의 잘못된 응답에 대한 복구 시험은 지정된 iPhone 17 시뮬레이터와 8012번의 전용 가짜 상대를 사용합니다. 앞 절의 시뮬레이터 빌드에서 `SKALA_HOST=127.0.0.1:8012`로 바꾸고 `-derivedDataPath build-sim-chaos`를 사용합니다. 각 씨앗에서 `FAKE_PEERS_PORT=8012 CHAOS_SEED=<씨앗> uv run tools/fake_peers.py`를 띄우고 225초에 앱 생존, 새 충돌 보고서 없음, 복구 메시지 전달을 확인합니다. 전용 상대의 PID로 종료한 뒤 다음 씨앗을 시작합니다.

UI 시험에서는 보통 설정인 8002번과 `-derivedDataPath build-sim`을 사용합니다. 앞 절의 시뮬레이터 빌드 명령에서 `build`를 `build-for-testing`으로 바꿉니다. 앱 설치 후 선택한 시험 기기에 `simctl privacy … grant location`, `simctl privacy … revoke microphone`을 적용합니다. 가짜 백엔드 로그인 응답에서 얻은 토큰을 `TEST_RUNNER_FAKE_BACKEND_TOKEN` 환경변수로 전달합니다.

```sh
TEST_RUNNER_FUZZ_SEED=1 xcodebuild test-without-building -project MrSkala.xcodeproj \
  -scheme MrSkala -configuration Debug -destination 'platform=iOS Simulator,name=iPhone 17,OS=26.5' \
  -derivedDataPath build-sim -parallel-testing-enabled NO -only-testing:MrSkalaUITests \
  -resultBundlePath results/monkey-1.xcresult
xcrun xcresulttool get test-results summary --path results/monkey-1.xcresult
```

씨앗 1, 2, 3에서 제목과 묶음 경로를 바꿔 실행합니다. 종료 코드 0과 결과 `Passed`, 해당 시뮬레이터의 새 `MrSkala-*.ips` 없음이 통과 조건입니다.

## 워크스페이스 패널

`WORKSPACE_HOST`에 워크스페이스 호스트와 포트를 넣습니다. 비어 있으면 워크스페이스 화면 패널에 설정 없음이 표시됩니다. 시뮬레이터에서는 빌드 명령에 `WORKSPACE_HOST=127.0.0.1:8004`를 추가합니다. 화면을 열 때마다 새 연결 표를 받습니다.

주식 차트 패널(서랍의 `주식 차트`)은 하네스 `GET /harness/v1/stock`에서 마지막으로 말한 종목과 약 3개월의 일별 종가(`points`)를 받아 Swift Charts로 카드 크기에 맞춰 그립니다. 머리에 종목명, 마지막 종가, 전일 대비 등락률(오르면 빨강, 내리면 파랑)을 둡니다. 열려 있는 동안 15초마다 다시 확인하고, `panel: "stock"`이 붙은 새 메시지가 오면 바로 엽니다. 터미널 패널은 없앴습니다.

로그인에 성공한 직후와, 저장된 로그인으로 앱이 시작되거나 다시 앞으로 올 때 앱은 `POST /workspace/v1/seat`로 워크스페이스 자리를 청합니다. 결과를 기다리지 않고, 실패하면 로그 한 줄만 남깁니다. 표를 청했을 때 `503 workspace_starting`이 오면 패널에 준비 중을 띄우고 2초마다 다시 청합니다. 열 번이 넘으면 보통의 다시 붙기 간격으로 돌아갑니다. `503 workspace_full`이면 "워크스페이스 자리가 모두 찼어요"를 띄우고 멈추며, `503 workspace_unavailable`은 붙지 못했을 때와 같은 안내로 다시 시도합니다. 가짜 워크스페이스는 `FAKE_WORKSPACE_FAIL`에 `starting`, `full`, `unavailable`을 넣으면 그 응답을 냅니다(`full`, `unavailable`은 자리 요청에도 같은 `503`).

공유 환경에서는 오케스트레이터가 7900번의 `skala-vnc`를, 도구 담당이 8004번의 가짜 워크스페이스를 유지합니다. 별도 시험 환경에서는 다음 순서로 시작합니다.

```sh
docker run -d --name skala-vnc --shm-size=2g -p 7900:7900 \
  -e SE_VNC_NO_PASSWORD=true selenium/standalone-firefox:4.54.0-20261124
uv run tools/fake_peers.py
uv run tools/fake_workspace.py
```

가짜 상대와 가짜 워크스페이스는 각각 다른 터미널에서 실행합니다. 시험을 마치면 시작한 두 프로세스를 종료하고, 전용 VNC 컨테이너는 `docker stop skala-vnc`로 정지합니다. 공유 환경의 중단 및 재개는 담당자끼리 시간을 맞춰 진행합니다.

`WebPanel/novnc/`의 `core/`, `vendor/`, `LICENSE.txt`는 2026-11-28에 noVNC v1.7.0의 공식 소스 릴리스에서 받아 그대로 넣었습니다. 코어는 MPL 2.0, `vendor/pako`는 MIT입니다. 원문은 함께 둔 라이선스 파일에 있습니다. [공식 릴리스](https://github.com/novnc/noVNC/releases/tag/v1.7.0)
