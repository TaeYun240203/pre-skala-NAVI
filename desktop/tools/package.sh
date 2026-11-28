#!/bin/sh
# 다른 Mac에 깔 mr.skala 앱을 만든다. Release, 유니버설(arm64·x86_64), 공개 기본값(Local.example.xcconfig).
# 결과: desktop/dist/mr.skala-macos.zip (설치는 desktop/install.sh)
set -eu
cd "$(dirname "$0")/.."
[ -f Local.xcconfig ] || cp Local.example.xcconfig Local.xcconfig   # CI에는 Local.xcconfig가 없다
xcodegen generate >/dev/null
xcodebuild -project MrSkalaDesktop.xcodeproj -scheme MrSkalaDesktop -configuration Release \
  -destination 'generic/platform=macOS' -xcconfig Local.example.xcconfig -derivedDataPath build/release \
  ONLY_ACTIVE_ARCH=NO -quiet build
rm -rf dist && mkdir -p dist/stage
ditto build/release/Build/Products/Release/MrSkalaDesktop.app dist/stage/mr.skala.app
find dist/stage -name __pycache__ -prune -exec rm -rf {} +
codesign --force --deep --sign - dist/stage/mr.skala.app
codesign --verify --deep --strict dist/stage/mr.skala.app
ditto -c -k --keepParent dist/stage/mr.skala.app dist/mr.skala-macos.zip
rm -rf dist/stage
ls -lh dist/mr.skala-macos.zip
