from app.hub import CallError

POINTER_ACTIONS = ("left_click", "right_click", "double_click", "mouse_move", "left_click_drag", "scroll")


class ArgError(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def check_target(value):
    if value not in ("local", "workspace"):
        raise ArgError("target에는 local 또는 workspace를 지정해 주세요.")
    return value


def check_shell(target, command, timeout_s):
    limit = 2000 if target == "local" else 10_000
    if not isinstance(command, str) or not command.strip() or len(command) > limit:
        raise ArgError(f"command에 공백만으로 이루어지지 않은 {limit:,}자 이하의 명령을 넣어 주세요.")
    if timeout_s is None:
        timeout_s = 60
    if type(timeout_s) is not int or not 1 <= timeout_s <= 600:
        raise ArgError("timeout_s에는 1초부터 600초까지 정수로 지정해 주세요.")
    return {"command": command, "timeout_s": timeout_s}


def _coordinate(value, field):
    if not isinstance(value, list) or len(value) != 2 or any(type(axis) is not int for axis in value):
        raise ArgError(f"{field}에 정수 두 개로 이루어진 좌표를 넣어 주세요.")
    return value


def check_input(args):
    if not isinstance(args, dict):
        raise ArgError("입력 인자는 JSON 객체여야 합니다.")
    action = args.get("action")
    if action not in (*POINTER_ACTIONS, "type", "key"):
        raise ArgError("action에 지원하는 마우스 또는 키보드 동작을 지정해 주세요.")

    checked = {"action": action}
    if action in POINTER_ACTIONS:
        checked["coordinate"] = _coordinate(args.get("coordinate"), "coordinate")
    if action == "left_click_drag":
        checked["start_coordinate"] = _coordinate(args.get("start_coordinate"), "start_coordinate")
    if action in ("type", "key"):
        limit = 2000 if action == "type" else 100
        text = args.get("text")
        if not isinstance(text, str) or not 1 <= len(text) <= limit:
            raise ArgError(f"text에는 1자부터 {limit:,}자까지 입력할 수 있습니다.")
        if action == "type" and "{{vault:" in text:
            raise CallError("unsupported", "볼트 자리표시자를 일반 텍스트 입력에 사용할 수 없습니다.")
        checked["text"] = text
    if action == "scroll":
        direction = args.get("scroll_direction")
        if direction not in ("up", "down", "left", "right"):
            raise ArgError("scroll_direction에는 up, down, left, right 중 하나를 지정해 주세요.")
        amount = args.get("scroll_amount")
        if amount is None:
            amount = 3
        if type(amount) is not int or not 1 <= amount <= 20:
            raise ArgError("scroll_amount에는 1부터 20까지 정수를 지정해 주세요.")
        checked.update(scroll_direction=direction, scroll_amount=amount)
    return checked


def check_coordinates(args, width, height):
    if not isinstance(args, dict):
        raise ArgError("좌표를 확인하려면 입력 인자가 JSON 객체여야 합니다.")
    for field in ("coordinate", "start_coordinate"):
        if field in args:
            x, y = _coordinate(args[field], field)
            if not (0 <= x < width and 0 <= y < height):
                raise ArgError(f"{field}가 모델 화면의 범위를 벗어났습니다.")


def check_browse(body):
    if not isinstance(body, dict):
        raise ArgError("둘러보기 요청은 JSON 객체여야 합니다.")
    for field in ("task", "site"):
        if not isinstance(body.get(field), str) or not body[field]:
            raise ArgError(f"{field}에 비어 있지 않은 문자열을 넣어 주세요.")
    placeholders = body.get("placeholders")
    if not isinstance(placeholders, list) or not all(isinstance(item, str) for item in placeholders):
        raise ArgError("placeholders에는 문자열 목록을 넣어 주세요.")
    return body
