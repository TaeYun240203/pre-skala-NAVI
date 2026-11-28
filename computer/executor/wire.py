import json
import sys

import keys

LINE_LIMIT = 65_536


class ArgProblem(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _invalid_constant(value):
    raise ValueError(value)


def _object(payload):
    try:
        value = json.loads(payload, parse_constant=_invalid_constant)
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, dict):
        return None
    # Python 3.14 may decode JSON deeper than the interpreter recursion limit.
    levels = [iter((value,))]
    limit = sys.getrecursionlimit()
    while levels:
        item = next(levels[-1], None)
        if item is None:
            levels.pop()
        elif isinstance(item, (dict, list)):
            if len(levels) > limit:
                return None
            children = item.values() if isinstance(item, dict) else item
            levels.append(iter(child for child in children if isinstance(child, (dict, list))))
    return value


def _nonempty(value):
    return isinstance(value, str) and bool(value)


def parse_server(frame):
    if not isinstance(frame, str):
        return None
    message = _object(frame)
    if message is None:
        return None
    match message.get("type"):
        case "ready":
            valid = _nonempty(message.get("user_id"))
        case "run":
            valid = (
                _nonempty(message.get("id"))
                and isinstance(message.get("tool"), str)
                and isinstance(message.get("args"), dict)
            )
        case "cancel":
            valid = _nonempty(message.get("id"))
        case "error":
            valid = _nonempty(message.get("code")) and isinstance(message.get("message"), str)
        case "stream":
            valid = _nonempty(message.get("id")) and isinstance(message.get("kind"), str)
        case _:
            valid = False
    return message if valid else None


def check_args(tool, args, target=None):
    if tool not in ("shell", "screenshot", "input") and not (tool == "browse" and target == "workspace"):
        raise ArgProblem("unsupported", "이 실행기에서는 요청한 도구를 쓸 수 없습니다.")
    if tool == "browse":
        if not (_nonempty(args.get("task")) and _nonempty(args.get("site"))):
            raise ArgProblem("bad_argument", "task와 site에 비어 있지 않은 문자열을 넣어 주세요.")
        placeholders = args.get("placeholders")
        if not isinstance(placeholders, list) or not all(isinstance(item, str) for item in placeholders):
            raise ArgProblem("bad_argument", "placeholders에는 문자열 목록을 넣어 주세요.")
    if tool == "input" and args.get("action") == "key":
        try:
            keys.parse_combo(args.get("text"))
        except keys.KeyNameError as exc:
            raise ArgProblem("bad_argument", str(exc)) from exc


class LineReader:
    def __init__(self, on_drop=None):
        self._on_drop = on_drop
        self._length = 0
        self._buffer = bytearray()

    def feed(self, chunk):
        lines = []
        start = 0
        while start < len(chunk):
            newline = chunk.find(b"\n", start)
            end = len(chunk) if newline == -1 else newline
            self._length += end - start
            if self._length <= LINE_LIMIT:
                self._buffer.extend(chunk[start:end])
            else:
                self._buffer.clear()
            if newline == -1:
                break
            if self._length > LINE_LIMIT:
                if self._on_drop is not None:
                    self._on_drop(self._length)
            else:
                line = bytes(self._buffer).removesuffix(b"\r")
                if line:
                    lines.append(line)
            self._length = 0
            self._buffer.clear()
            start = end + 1
        return lines


def parse_desktop(line):
    try:
        message = _object(line.decode("utf-8"))
    except UnicodeDecodeError:
        return None
    if (
        message is not None
        and message.get("type") == "approve_reply"
        and _nonempty(message.get("id"))
        and isinstance(message.get("allow"), bool)
    ):
        return message
    return None


def hello(target, width, height):
    return {"type": "hello", "target": target, "screen": {"width": width, "height": height}}


def result_ok(id, data, image=None):
    message = {"type": "result", "id": id, "ok": True, "data": data}
    if image is not None:
        message["image"] = image
    return message


def result_error(id, code, message):
    return {"type": "result", "id": id, "ok": False, "error": code, "message": message}


def state(connected):
    return {"type": "state", "connected": connected}


def approve_request(id, kind, summary):
    return {"type": "approve_request", "id": id, "kind": kind, "summary": summary}


def approve_cancel(id):
    return {"type": "approve_cancel", "id": id}


def encode_line(message):
    return (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")


def ws_url(server_url, path):
    scheme, address = server_url.split("://", 1)
    return {"http": "ws", "https": "wss"}[scheme.lower()] + "://" + address.rstrip("/") + path
