#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "websockets>=17.4",
#   "pillow>=13.0.0; sys_platform == 'darwin'",
#   "pyobjc-framework-Quartz>=13.1; sys_platform == 'darwin'",
# ]
# ///

import asyncio
import os
import signal
import sys
from contextlib import suppress
from urllib.parse import urlsplit

import bridge
import scale
import wire
from link import Link
from runner import Runner

DEFAULT_SCREEN = (1280, 800)


def _config():
    server_url = os.environ.get("SERVER_URL", "").rstrip("/")
    try:
        url = urlsplit(server_url)
        port = url.port
    except ValueError as exc:
        raise ValueError("SERVER_URL의 주소 또는 포트가 잘못되었습니다.") from exc
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or any(char.isspace() or ord(char) < 32 for char in server_url)
        or url.username is not None
        or "?" in server_url
        or "#" in server_url
        or port == 0
        or url.netloc.endswith(":")
    ):
        raise ValueError("SERVER_URL에 올바른 HTTP 또는 HTTPS 서버 주소가 필요합니다.")
    token = os.environ.get("ACCESS_TOKEN", "")
    if not token.strip() or "\r" in token or "\n" in token:
        raise ValueError("ACCESS_TOKEN에 유효한 값이 필요합니다.")
    target = "workspace" if os.environ.get("EXECUTOR_TARGET") == "workspace" else "local"
    if target == "workspace" and sys.platform != "linux":
        raise ValueError("워크스페이스 모드는 Linux에서만 실행할 수 있습니다.")
    return server_url, token, target


async def _run(server_url, token, target):
    sigterm = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, sigterm.set)
    platform = "macos" if sys.platform == "darwin" else sys.platform
    screen = None
    real_size = DEFAULT_SCREEN
    if target == "workspace":
        import screen_linux

        screen = screen_linux
    elif sys.platform == "darwin":
        import screen_mac

        screen = screen_mac
    if screen is not None:
        try:
            real_size = await screen.real_size()
        except (OSError, RuntimeError, ValueError):
            print("[executor] screen fallback screen=1280x800", file=sys.stderr)
    model = scale.model_size(*real_size)
    width, height = model
    print(f"[executor] started mode={target} platform={platform} screen={width}x{height}", file=sys.stderr)
    if platform == "macos":
        can_capture, can_input = screen.permissions()
        print(
            f"[executor] permissions screen={str(can_capture).lower()} input={str(can_input).lower()}",
            file=sys.stderr,
        )
    channel = None
    if target == "local":
        from channel import open_stdio

        channel = await open_stdio()
        channel.start()
        channel.set_connected(False)
    link = None

    async def send(result):
        await link.send(result)

    runner = Runner(target, screen, real_size, model, channel, send)
    hello = wire.hello(target, width, height)
    if target == "workspace" and os.environ.get("SEAT_USER"):
        hello["terminal_input"] = True
    link = Link(server_url, token, hello, runner, channel)
    link_task = asyncio.create_task(link.run())
    waiters = [asyncio.create_task(sigterm.wait())]
    if channel is not None:
        waiters.append(asyncio.create_task(channel.closed.wait()))
    try:
        await asyncio.wait([link_task, *waiters], return_when=asyncio.FIRST_COMPLETED)
        if sigterm.is_set():
            print("[executor] sigterm", file=sys.stderr)
        elif channel is not None and channel.closed.is_set():
            print("[executor] stdin closed", file=sys.stderr)
    finally:
        link.begin_shutdown()
        if channel is not None:
            channel.cancel_all("cancel")
        runner.drop_all()
        await runner.close()
        await bridge.close_all()
        await link.close()
        with suppress(asyncio.CancelledError):
            await link_task
        for waiter in waiters:
            waiter.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)
        if channel is not None:
            await channel.close()
        loop.remove_signal_handler(signal.SIGTERM)
        print("[executor] exit", file=sys.stderr)


def main():
    try:
        config = _config()
    except ValueError as exc:
        print(f"[executor] config error {exc}", file=sys.stderr)
        return 2
    asyncio.run(_run(*config))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
