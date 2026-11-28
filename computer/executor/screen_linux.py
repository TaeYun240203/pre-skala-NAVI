import asyncio
import os
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from keys import parse_combo

_SCROLL_BUTTONS = {"up": "4", "down": "5", "left": "6", "right": "7"}


async def _command(*args, data=None, quiet=False):
    env = os.environ.copy()
    if not env.get("DISPLAY"):
        raise RuntimeError("워크스페이스의 DISPLAY가 설정되지 않았습니다.")
    env.pop("ACCESS_TOKEN", None)
    env.pop("SERVER_URL", None)
    output = asyncio.subprocess.DEVNULL if quiet else asyncio.subprocess.PIPE
    process = await asyncio.create_subprocess_exec(
        *args, env=env,
        stdin=asyncio.subprocess.DEVNULL if data is None else asyncio.subprocess.PIPE,
        stdout=output, stderr=output,
    )
    communicate = asyncio.create_task(process.communicate(data))
    try:
        stdout, stderr = await asyncio.wait_for(asyncio.shield(communicate), timeout=20)
    except (TimeoutError, asyncio.CancelledError) as exc:
        with suppress(ProcessLookupError):
            process.kill()
        await communicate
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise RuntimeError(f"{args[0]} 실행이 20초를 넘겼습니다.") from exc
    if process.returncode:
        detail = (stderr or b"").decode("utf-8", "replace")[:500]
        raise RuntimeError(f"{args[0]} 실행이 실패했습니다. {detail}".rstrip())
    return stdout


async def real_size():
    width, height = map(int, (await _command("xdotool", "getdisplaygeometry")).split())
    if min(width, height) < 1:
        raise ValueError("유효한 화면 크기를 받지 못했습니다.")
    return width, height


async def capture(model_size):
    with TemporaryDirectory() as directory:
        image = Path(directory) / "screen.png"
        await _command("scrot", "-o", "-p", str(image))
        return image.read_bytes()


async def _type_text(text):
    if text.isascii():
        for offset in range(0, len(text), 50):
            await _command("xdotool", "type", "--delay", "12", "--", text[offset:offset + 50])
        return
    try:
        await _command("xclip", "-selection", "clipboard", data=text.encode("utf-8"), quiet=True)
        await _command("xdotool", "key", "--", "ctrl+v")
        await asyncio.sleep(0.2)
    finally:
        await _command("xclip", "-selection", "clipboard", data=b"", quiet=True)


async def perform(args, to_real):
    action = args["action"]
    if action == "type":
        await _type_text(args["text"])
        return
    if action == "key":
        modifiers, key = parse_combo(args["text"])
        await _command("xdotool", "key", "--", "+".join((*modifiers, key)))
        return
    x, y = map(str, to_real(*args["coordinate"]))
    if action == "left_click_drag":
        start_x, start_y = map(str, to_real(*args["start_coordinate"]))
        await _command(
            "xdotool", "mousemove", start_x, start_y, "mousedown", "1", "mousemove", x, y, "mouseup", "1",
        )
        return
    await _command("xdotool", "mousemove", x, y)
    if action == "mouse_move":
        return
    if action == "scroll":
        await _command(
            "xdotool", "click", "--repeat", str(args["scroll_amount"]), _SCROLL_BUTTONS[args["scroll_direction"]],
        )
        return
    await asyncio.sleep(0.05)
    if action == "double_click":
        await _command("xdotool", "click", "--repeat", "2", "--delay", "10", "1")
    else:
        await _command("xdotool", "click", "1" if action == "left_click" else "3")
