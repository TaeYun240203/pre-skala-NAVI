import asyncio
import ctypes
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from keys import MAC_KEYCODES, parse_combo

MAC_FLAGS = {"ctrl": 0x40000, "alt": 0x80000, "shift": 0x20000, "super": 0x100000}

_SCREEN_PERMISSION = "개인정보 보호 및 보안 설정에서 실행을 시작한 앱에 화면 기록을 허용해 주세요."
_INPUT_PERMISSION = "개인정보 보호 및 보안 설정에서 실행을 시작한 앱에 손쉬운 사용을 허용해 주세요."


def _preflight(framework, symbol):
    library = ctypes.CDLL(f"/System/Library/Frameworks/{framework}.framework/{framework}")
    check = getattr(library, symbol)
    check.argtypes = []
    check.restype = ctypes.c_bool
    return check()


def _screen_allowed():
    return _preflight("CoreGraphics", "CGPreflightScreenCaptureAccess")


def _input_allowed():
    trusted = _preflight("ApplicationServices", "AXIsProcessTrusted")
    can_post = _preflight("CoreGraphics", "CGPreflightPostEventAccess")
    return trusted and can_post


def permissions():
    return _screen_allowed(), _input_allowed()


async def real_size():
    import Quartz

    bounds = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    size = round(bounds.size.width), round(bounds.size.height)
    if min(size) < 1:
        raise ValueError("주 화면에서 유효한 크기를 읽지 못했습니다.")
    return size


def _resize(path, model_size):
    from PIL import Image

    with Image.open(path) as source, source.resize(model_size, Image.Resampling.LANCZOS) as scaled:
        output = io.BytesIO()
        scaled.save(output, format="PNG")
        return output.getvalue()


async def capture(model_size):
    if not _screen_allowed():
        raise RuntimeError(_SCREEN_PERMISSION)
    env = os.environ.copy()
    env.pop("ACCESS_TOKEN", None)
    env.pop("SERVER_URL", None)
    with TemporaryDirectory() as directory:
        image = Path(directory) / "screen.png"
        process = await asyncio.create_subprocess_exec(
            "/usr/sbin/screencapture", "-x", "-C", "-m", "-t", "png", str(image),
            env=env, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        if await process.wait() or not image.is_file() or image.stat().st_size < 1_024:
            raise RuntimeError("주 화면을 찍지 못했습니다. " + _SCREEN_PERMISSION)
        return await asyncio.to_thread(_resize, image, model_size)


def _keyboard(quartz, code, flags=0, text=None):
    for down in (True, False):
        event = quartz.CGEventCreateKeyboardEvent(None, code, down)
        quartz.CGEventSetFlags(event, flags)
        if text is not None:
            length = len(text.encode("utf-16-le")) // 2
            quartz.CGEventKeyboardSetUnicodeString(event, length, text)
        quartz.CGEventPost(quartz.kCGHIDEventTap, event)


async def _type_text(quartz, text):
    for char in text:
        if char in ("\n", "\t"):
            key = "Return" if char == "\n" else "Tab"
            _keyboard(quartz, MAC_KEYCODES[key])
        else:
            _keyboard(quartz, 0, text=char)
        await asyncio.sleep(0.01)


def _mouse(quartz, kind, point, button, click_count=None):
    event = quartz.CGEventCreateMouseEvent(None, kind, point, button)
    if click_count is not None:
        quartz.CGEventSetIntegerValueField(event, quartz.kCGMouseEventClickState, click_count)
    quartz.CGEventPost(quartz.kCGHIDEventTap, event)


async def perform(args, to_real):
    import Quartz

    if not _input_allowed():
        raise RuntimeError(_INPUT_PERMISSION)
    action = args["action"]
    if action == "type":
        await _type_text(Quartz, args["text"])
        return
    if action == "key":
        modifiers, key = parse_combo(args["text"])
        _keyboard(Quartz, MAC_KEYCODES[key], sum(MAC_FLAGS[name] for name in modifiers))
        return

    point = to_real(*args["coordinate"])
    left = Quartz.kCGMouseButtonLeft
    if action == "left_click_drag":
        start = to_real(*args["start_coordinate"])
        _mouse(Quartz, Quartz.kCGEventLeftMouseDown, start, left)
        _mouse(Quartz, Quartz.kCGEventLeftMouseDragged, point, left)
        _mouse(Quartz, Quartz.kCGEventLeftMouseUp, point, left)
        return

    _mouse(Quartz, Quartz.kCGEventMouseMoved, point, left)
    if action == "mouse_move":
        return
    if action == "scroll":
        amount = args["scroll_amount"]
        vertical, horizontal = {
            "up": (amount, 0), "down": (-amount, 0), "left": (0, amount), "right": (0, -amount),
        }[args["scroll_direction"]]
        event = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 2, vertical, horizontal)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        return

    if action == "right_click":
        button = Quartz.kCGMouseButtonRight
        down, up = Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp
    else:
        button = left
        down, up = Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp
    count = 2 if action == "double_click" else 1
    for click_count in range(1, count + 1):
        _mouse(Quartz, down, point, button, click_count)
        _mouse(Quartz, up, point, button, click_count)
