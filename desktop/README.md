# NAVI desktop

The macOS app brings the same chat to a Mac. It supports workspace screen interaction, terminal input, and approval requests from a local executor. In an input-capable terminal, press Return to submit a command or Ctrl+C to interrupt it. Older executors still provide terminal output.

## Install on another Mac

Needs macOS 26 or newer and `gh` signed in with access to this repository. Run:

```sh
gh release download desktop-app -R pre-skala-hack2026/team14 -p install.sh -O - | sh
```

The script installs `mr.skala.app` into `/Applications` (or `~/Applications`), installs uv when it is missing, prepares the executor, and opens the app. The app carries `computer/executor` in its resources and uses it when `EXECUTOR_PATH` is empty, so "내 컴퓨터" connects without a checkout. Grant Screen Recording and Accessibility to NAVI when macOS asks.

A push to `main` that touches `desktop/`, `ios/Core/`, or `computer/executor/` rebuilds the package on GitHub Actions (`.github/workflows/desktop-package.yaml`) and replaces the release assets. To publish by hand, run `tools/package.sh`, then `gh release upload desktop-app dist/mr.skala-macos.zip install.sh --clobber -R pre-skala-hack2026/team14`. The package uses the public defaults in `Local.example.xcconfig`. `tools/make_icon.swift` regenerates the app icon.

## Build and run

Use an Apple silicon Mac with macOS 26 or newer, Xcode 26, and XcodeGen. The app links to the Swift package in `../ios/Core`. The local test services use uv, Python 3.11 or newer, and Docker.

Copy `Local.example.xcconfig` to `Local.xcconfig`. The defaults point at the team's public host `hack2026-team14.pre-skala.com` over HTTPS and WSS: the account API under `/api/*`, schedules under `/harness/v1/schedules`, and chat under `/chat/v1/*`. An empty `SKALA_HOST` falls back to the same host. `APP_TOKEN` is the shared app token from `AOM_WS_TOKEN` in `main`'s `k8s/deployment.yaml`. The vault (`/vault/v1`) and workspace (`/workspace/v1`) are on the same public host, so `VAULT_HOST` and `WORKSPACE_HOST` use it too; leave them empty and the app shows them as not configured. For local development against the fakes, use `SKALA_SECURE = NO`, set `SKALA_HOST`, `BACKEND_HOST`, and `HARNESS_HOST` to `localhost:8002`, and set `CHAT_HOST` to `localhost:8000`. `VAULT_HOST` and `WORKSPACE_HOST` use `localhost:8003` and `localhost:8004`. Leave `CHAT_POLL_SECONDS` empty to use WebSockets. A positive value enables polling at that interval in seconds. Set `APP_TOKEN` if the servers expect a shared app token.

```sh
cp -n Local.example.xcconfig Local.xcconfig
xcodegen generate
xcodebuild -project MrSkalaDesktop.xcodeproj -scheme MrSkalaDesktop \
  -configuration Debug -destination 'platform=macOS,arch=arm64' \
  -derivedDataPath build build
app="$PWD/build/Build/Products/Debug/MrSkalaDesktop.app"
"$app/Contents/MacOS/MrSkalaDesktop" 2>build/run.log
```

You can also start the app with `open "$app"`. Use the direct executable when testing the executor so the fake script inherits the shell's `PATH` and environment.

## Local test services

Use the shared instances if they are already running. Run the following commands from the indicated directories in separate terminals.

```sh
# In ../chat
docker compose up -d
export DATABASE_URL='postgresql://postgres:postgres@127.0.0.1:5433/postgres'
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000

# In this directory, start each command in a separate terminal
uv run ../ios/tools/fake_peers.py
uv run ../ios/tools/fake_vault.py
docker run --name skala-vnc -d --shm-size=2g -p 7900:7900 \
  -e SE_VNC_NO_PASSWORD=true selenium/standalone-firefox:4.54.0-20261124
uv run ../ios/tools/fake_workspace.py
```

The workspace fake checks the session with the test backend, issues workspace tickets, and forwards the screen connection to the local VNC peer. The app connects to the workspace fake on port 8004. Right after a successful dev sign-in, and whenever the app becomes active with a stored sign-in (including launch), the app sends `POST /workspace/v1/seat` without waiting for the result; a failure only writes one `[workspace] seat request failed` log line. When a ticket request returns `503 workspace_starting`, the panel shows 준비 중 and asks again every 2 seconds, up to 10 times, before falling back to the normal retry delays. `503 workspace_full` stops the panel with 워크스페이스 자리가 모두 찼어요, and `503 workspace_unavailable` shows the usual connection failure and retries. Set `FAKE_WORKSPACE_FAIL` to `starting`, `full`, or `unavailable` to make the fake return those answers (`full` and `unavailable` also apply to the seat request). With the test user signed in, run `uv run python tools/say.py http://localhost:8000 u_1 "Desktop test reply"` from `../chat` to send an agent reply.

To connect the dummy executor, set `EXECUTOR_PATH` to the absolute path of `tools/fake_executor.py` and rebuild. Keep uv on `PATH` and start the app from a terminal. The dummy emits approval prompts and records the reply. Set `FAKE_EXECUTOR_CANCEL_AFTER=5` to see a prompt expire.

## Logic and recovery checks

```sh
cd DeskCore
swift test
swift test --filter Fuzz
swift test --sanitize=address --scratch-path ../build/deskcore-asan
swift test --sanitize=thread --scratch-path ../build/deskcore-tsan
```

The randomized tests use a repeatable default seed. `FUZZ_SEED` selects a seed and `FUZZ_SCALE` increases the number of inputs. `FUZZ_ONE` reruns a single case and `FUZZ_TRACE=1` records the case seed before each run.

The fake executor accepts `FAKE_EXECUTOR_CHAOS_SEED` values 1, 2, and 3 for repeatable runs. `FAKE_EXECUTOR_CHAOS_EXIT=1` also exercises the restart path. For the local chat peer, run `CHAOS_SEED=1 uv run tools/chaos_chat.py` and temporarily build with `CHAT_HOST=localhost:8010`. Restore the regular chat address after the check. The optional UI monkey test was skipped.

## Render and preview

```sh
app="$PWD/build/Build/Products/Debug/MrSkalaDesktop.app/Contents/MacOS/MrSkalaDesktop"
"$app" -render "$PWD/shots"
"$app" -render "$PWD/shots" -only approval-waiting
"$app" -state approval-waiting
```

The render run writes light and dark PNGs for 40 states under `shots/`. The images use flat replacements for glass effects and show sample content in place of the remote screen. The `-state` run shows the corresponding fixture through the standard app views. Preview data and preview settings changes are held in memory.

The startup symbol check reports missing SF Symbols. The live WebKit waiting view uses the system background. The appearance of glass surfaces and the Return key behavior in the multiline composer are covered by the manual checks.
