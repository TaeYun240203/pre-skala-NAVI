#!/bin/bash
set -e

relay_url=${SERVER_URL-}
access_token=${ACCESS_TOKEN-}
export -n relay_url access_token
unset SERVER_URL ACCESS_TOKEN

child_pids=()
cleanup() {
    if [[ -n ${child_pids[0]:-} ]]; then
        kill -TERM "${child_pids[@]}" 2>/dev/null || true
        wait "${child_pids[@]}" 2>/dev/null || true
    fi
}
trap cleanup EXIT
trap 'exit 143' TERM

chown -hR skala:skala /home/skala
profile=/home/skala/.config/chromium
runuser -u skala -- rm -f -- "$profile/SingletonCookie" "$profile/SingletonLock" "$profile/SingletonSocket"
install -d -o root -g root -m 1777 /tmp/.X11-unix

XDG_CACHE_HOME=/var/cache/xdisplay runuser -u xdisplay -- Xvfb :1 -screen 0 1280x800x24 -ac -nolisten tcp &
child_pids+=("$!")

for ((attempt = 0; attempt < 100; attempt++)); do
    if xdpyinfo >/dev/null 2>&1; then
        break
    fi
    sleep 0.1
done
if ((attempt == 100)); then
    printf '%s\n' '가상 화면을 10초 안에 시작하지 못했습니다.' >&2
    exit 1
fi

XDG_CACHE_HOME=/var/cache/xdisplay runuser -u xdisplay -- openbox &
child_pids+=("$!")
XDG_CACHE_HOME=/var/cache/xdisplay runuser -u xdisplay -- x11vnc \
    -display :1 -viewonly -nosel -shared -forever -localhost -rfbport 5900 -nopw &
child_pids+=("$!")
SERVER_URL="$relay_url" ACCESS_TOKEN="$access_token" /opt/skala/executor/executor.py &
child_pids+=("$!")

wait -n
