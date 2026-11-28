#!/bin/sh
# mr.skala Mac 앱을 설치한다. team14 권한으로 gh에 로그인한 Mac에서 한 줄로:
#   gh release download desktop-app -R pre-skala-hack2026/team14 -p install.sh -O - | sh
# 묶음은 같은 Release에서 gh로 받는다. MRSKALA_ZIP_URL을 주면 그 주소에서 curl로 받는다.
# 설치 자리는 /Applications(쓸 수 없으면 ~/Applications).
set -eu

REPO="pre-skala-hack2026/team14"
TAG="desktop-app"
ZIP="mr.skala-macos.zip"
APP_ID="com.agentica.mrskala.desktop"

[ "$(uname)" = Darwin ] || { echo "macOS에서만 설치할 수 있습니다."; exit 1; }
version=$(sw_vers -productVersion)
[ "${version%%.*}" -ge 26 ] || { echo "macOS 26 이상이 필요합니다. 지금은 $version입니다."; exit 1; }

dest="${MRSKALA_DEST:-/Applications}"
[ -w "$dest" ] || dest="$HOME/Applications"
mkdir -p "$dest"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

echo "mr.skala를 내려받습니다..."
if [ -n "${MRSKALA_ZIP_URL:-}" ]; then
  curl -fL --progress-bar "$MRSKALA_ZIP_URL" -o "$tmp/app.zip"
else
  command -v gh >/dev/null 2>&1 || { echo "gh가 필요합니다: brew install gh && gh auth login"; exit 1; }
  gh release download "$TAG" -R "$REPO" -p "$ZIP" -O "$tmp/app.zip"
fi
ditto -x -k "$tmp/app.zip" "$tmp/unpacked"
[ -d "$tmp/unpacked/mr.skala.app" ] || { echo "내려받은 묶음에 mr.skala.app이 없습니다."; exit 1; }

osascript -e "quit app id \"$APP_ID\"" >/dev/null 2>&1 || true
for _ in 1 2 3 4 5 6 7 8 9 10; do  # 앞 앱이 다 꺼지기 전에 열면 LaunchServices가 -600으로 실패한다
  pgrep -x MrSkalaDesktop >/dev/null || break
  sleep 1
done
rm -rf "$dest/mr.skala.app"
ditto "$tmp/unpacked/mr.skala.app" "$dest/mr.skala.app"
xattr -dr com.apple.quarantine "$dest/mr.skala.app" 2>/dev/null || true

# '내 컴퓨터' 실행기는 uv로 돈다. 없으면 설치하고, 실행기가 쓰는 꾸러미를 미리 받아 둔다.
uv="$(command -v uv || true)"
[ -n "$uv" ] || uv="$HOME/.local/bin/uv"
if [ ! -x "$uv" ]; then
  echo "실행기에 쓰는 uv를 설치합니다..."
  curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null
fi
echo "실행기를 준비합니다..."
PYTHONDONTWRITEBYTECODE=1 "$uv" run --quiet --script "$dest/mr.skala.app/Contents/Resources/executor/executor.py" >/dev/null 2>&1 || true

echo "설치했습니다: $dest/mr.skala.app"
echo "처음 실행하면 '내 컴퓨터'에 쓸 화면 기록·손쉬운 사용 권한을 물을 수 있습니다. 시스템 설정에서 mr.skala를 허용해 주세요."
if pgrep -x MrSkalaDesktop >/dev/null; then
  # 열린 창(확인 창 등)이 있으면 앱이 종료를 거절한다. 그때는 예전 앱이 계속 돈다
  echo "떠 있던 mr.skala가 종료되지 않았습니다. 앱을 ⌘Q로 닫고 다시 열면 새 판이 뜹니다."
else
  open "$dest/mr.skala.app"
fi
